"""DockerRunner against a fake docker CLI: argv hygiene (unit) and the full provisioning pipeline (simulated containers)."""
import os
import time

import pytest
from django.conf import settings

from apps.instance_manager import docker_runner, runner
from apps.instance_manager import services as instance_services
from apps.instance_manager.docker_runner import DockerError, DockerRunner
from apps.instance_manager.models import CodeRelease, InstanceRegistry
from apps.provisioning import services as prov
from apps.universities.models import UniversityRegistry

from .fake_docker import FakeDocker, parse_run
from .helpers import InstanceHTTP, provision


class Obj:  # a minimal stand-in so the argv builders can be unit tested without a database
    def __init__(self, **kw):
        self.__dict__.update(kw)


def fake_instance(slug="tdiu", port=9101, release=None, version="0.1.0"):
    uni = Obj(slug=slug)
    inst = Obj(university=uni, port=port, instance_dir=f"/srv/unischedule/instances/{slug}", code_version=version,
               release_id=release.pk if release else None, release=release, pid=None, worker_pid=None, state="stopped",
               saved=[])
    inst.State = InstanceRegistry.State
    inst.save = lambda update_fields=None: inst.saved.append(update_fields)
    return inst


@pytest.fixture
def docker_settings(settings):
    settings.INSTANCE_RUNNER = "docker"
    settings.DOCKER_NETWORK = "uni-net"
    settings.DOCKER_PUBLISH_PORTS = True
    settings.DOCKER_MEMORY = "512m"
    settings.DOCKER_CPUS = "0.5"
    settings.DOCKER_USER = "10001:10001"
    settings.INSTANCE_URL_TEMPLATE = ""
    return settings


@pytest.fixture
def fake(docker_settings, monkeypatch):
    cli = FakeDocker()
    monkeypatch.setattr(docker_runner, "_runner", DockerRunner(cli))
    yield cli
    cli.cleanup()


# ---- unit: what we ask docker to do ------------------------------------------------------------------
def test_web_container_spec(fake):
    inst = fake_instance()
    runner.start(inst)
    web = parse_run(fake.argvs("run")[0])
    assert web["name"] == "unischedule-tdiu-web" and web["image"] == "unischedule/instance:0.1.0"
    assert web["opts"]["--network"] == "uni-net" and web["opts"]["--restart"] == "unless-stopped"
    assert web["opts"]["--user"] == "10001:10001" and web["opts"]["--cap-drop"] == "ALL"
    assert web["opts"]["--security-opt"] == "no-new-privileges" and web["opts"]["--memory"] == "512m"
    assert web["publish"] == "127.0.0.1:9101:8000"            # never published on 0.0.0.0
    assert web["mounts"]["/data/instance.env"] == ("/srv/unischedule/instances/tdiu/.env", "ro")
    assert web["mounts"]["/data/media"] == ("/srv/unischedule/instances/tdiu/media", "rw")
    assert web["env"] == {"INSTANCE_ENV_FILE": "/data/instance.env"}
    assert web["command"][:3] == ["gunicorn", "config.wsgi:application", "--bind"]
    assert web["labels"]["unischedule.slug"] == "tdiu"


def test_worker_container_spec_uses_the_universitys_own_queue(fake):
    inst = fake_instance(slug="samdu", port=9102)
    runner.start(inst)
    worker = parse_run(fake.argvs("run")[1])
    assert worker["name"] == "unischedule-samdu-worker" and worker["publish"] is None
    assert worker["command"] == ["celery", "-A", "config.celery", "worker", "-Q", "samdu", "-n", "samdu@%h", "--concurrency=1",
                                 "-l", "info"]
    assert worker["mounts"]["/data/instance.env"][1] == "ro"


def test_no_secret_ever_appears_in_a_docker_argv(fake):
    inst = fake_instance()
    runner.start(inst)
    runner.run_manage(inst, "bootstrap_instance", "--admin-email", "a@b.uz", extra_env={"INSTANCE_ADMIN_PASSWORD": "S3cret-Admin-Pw!"})
    flat = " ".join(" ".join(c) for c in fake.calls)
    assert "S3cret-Admin-Pw!" not in flat
    manage = parse_run(fake.argvs("run")[-1])
    assert manage["env"]["INSTANCE_ADMIN_PASSWORD"] is None   # "-e NAME": the value travels in the CLI's environment only
    assert manage["command"][:2] == ["python", "manage.py"] and "--rm" in manage["flags"]


def test_image_follows_the_release_of_the_instance(fake, db):
    rel = CodeRelease.objects.create(version="0.3.0", image="registry.local/unischedule/instance:0.3.0-rc1")
    assert fake_instance(release=rel).release.image_ref == "registry.local/unischedule/instance:0.3.0-rc1"
    runner.start(fake_instance(release=rel))
    assert parse_run(fake.argvs("run")[0])["image"] == "registry.local/unischedule/instance:0.3.0-rc1"
    assert CodeRelease(version="0.4.0").image_ref == "unischedule/instance:0.4.0"


def test_start_is_idempotent_and_state_is_tracked(fake):
    inst = fake_instance()
    runner.start(inst)
    runner.start(inst)
    assert len(fake.argvs("run")) == 2                  # web + worker, not duplicated
    assert runner.web_alive(inst) and runner.worker_alive(inst) and inst.state == "running"
    runner.stop(inst)
    assert not runner.web_alive(inst) and not runner.worker_alive(inst) and inst.state == "stopped"
    assert fake.containers == {}


def test_a_dead_worker_is_recreated_without_touching_the_web_container(fake):
    inst = fake_instance()
    runner.start(inst)
    fake.containers["unischedule-tdiu-worker"]["running"] = False
    assert runner.web_alive(inst) and not runner.worker_alive(inst)
    runner.start_worker(inst)
    assert runner.worker_alive(inst) and len([c for c in fake.argvs("run")]) == 3
    assert ("rm", "-f", "unischedule-tdiu-worker") in fake.calls


def test_base_url_modes(fake, docker_settings):
    inst = fake_instance()
    assert runner.base_url(inst) == "http://127.0.0.1:9101"
    docker_settings.DOCKER_PUBLISH_PORTS = False
    assert runner.base_url(inst) == "http://unischedule-tdiu-web:8000"
    docker_settings.INSTANCE_URL_TEMPLATE = "http://web-{slug}:8000"
    assert runner.base_url(inst) == "http://web-tdiu:8000"
    docker_settings.DOCKER_PUBLISH_PORTS = False
    assert "-p" not in parse_run(DockerRunner(FakeDocker()).web_args(inst))["flags"]


def test_docker_failure_is_reported_with_the_reason(docker_settings, monkeypatch):
    class Broken(FakeDocker):
        def run(self, *a, **k):
            if a[0] == "run" and "-d" in a:
                raise DockerError("docker run failed: no such image: unischedule/instance:9.9.9")
            return super().run(*a, **k)

    monkeypatch.setattr(docker_runner, "_runner", DockerRunner(Broken()))
    with pytest.raises(DockerError, match="no such image"):
        runner.start(fake_instance(version="9.9.9"))


def test_cli_wrapper_raises_on_failure_and_hides_environment(monkeypatch, tmp_path):
    script = tmp_path / "docker"
    script.write_text("#!/bin/sh\necho oops >&2\nexit 3\n")
    script.chmod(0o755)
    cli = docker_runner.DockerCLI(str(script))
    with pytest.raises(DockerError, match="oops"):
        cli.run("run", "x")
    assert cli.run("run", "x", check=False).returncode == 3


def test_cli_wrapper_passes_only_a_whitelisted_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "leak")
    script = tmp_path / "docker"
    script.write_text("#!/bin/sh\nenv | sort\n")
    script.chmod(0o755)
    out = docker_runner.DockerCLI(str(script)).run("x", env={"INSTANCE_ADMIN_PASSWORD": "pw"}).stdout
    assert "INSTANCE_ADMIN_PASSWORD=pw" in out and "FIELD_ENCRYPTION_KEY" not in out


# ---- integration: the complete pipeline, containers simulated by local processes -------------------------
@pytest.fixture
def simulated(docker_settings, monkeypatch):
    docker_settings.DOCKER_USER = "auto"
    cli = FakeDocker(simulate=True, template_dir=settings.INSTANCE_TEMPLATE_DIR)
    monkeypatch.setattr(docker_runner, "_runner", DockerRunner(cli))
    yield cli
    cli.cleanup()


@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("e2e_cleanup")
def test_provisioning_pipeline_with_the_docker_runner(simulated, admin_client):
    uni, job = provision()
    assert (uni.status, job.status) == ("active", "succeeded"), job.last_error
    inst = uni.instance
    assert inst.pid is None and inst.worker_pid is None and inst.state == "running"   # no OS pids in docker mode
    assert {"unischedule-%s-web" % uni.slug, "unischedule-%s-worker" % uni.slug} == set(simulated.containers)
    env = open(os.path.join(inst.instance_dir, ".env")).read()
    assert "MEDIA_ROOT=/data/media" in env and f"UNIVERSITY_SLUG={uni.slug}" in env       # container paths, not host paths
    assert InstanceHTTP(inst.port, inst.subdomain).request("GET", "/health/")[0] == 200
    flat = " ".join(" ".join(c) for c in simulated.calls)
    assert inst.db_password not in flat and inst.support_key not in flat
    oneoffs = [c for c in simulated.argvs("run") if "--rm" in c]
    assert any(c[-3:-1] == ("manage.py", "migrate") for c in oneoffs) and any("bootstrap_instance" in c for c in oneoffs)

    admin_client.post(f"/universities/{uni.slug}/status/", {"action": "suspend"})
    inst.refresh_from_db()
    assert inst.state == "stopped" and simulated.containers == {}
    admin_client.post(f"/universities/{uni.slug}/status/", {"action": "activate"})
    inst.refresh_from_db()
    assert inst.state == "running" and len(simulated.containers) == 2
    end = time.time() + 25
    while not prov._health_ok(inst) and time.time() < end:
        time.sleep(0.3)
    assert InstanceHTTP(inst.port, inst.subdomain).request("GET", "/health/")[0] == 200
