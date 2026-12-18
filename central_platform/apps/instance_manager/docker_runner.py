"""Docker backend: one web container + one worker container per university.

Per university:

* image   ``release.image_ref`` (default ``unischedule/instance:<code_version>``)
* web     ``unischedule-<slug>-web``     gunicorn on :8000 (published to 127.0.0.1:<port> for a host nginx)
* worker  ``unischedule-<slug>-worker``  ``celery -A config.celery worker -Q <slug>``
* env     the instance's own ``.env`` is bind-mounted read-only and read by the application through
          ``INSTANCE_ENV_FILE`` - so secrets never appear on a command line or in ``docker inspect`` environment output
* media   ``<instance_dir>/media`` is mounted at ``/data/media`` (the .env written for docker says ``MEDIA_ROOT=/data/media``)

The docker CLI is wrapped in ``DockerCLI`` so tests can substitute a fake; the daemon is never needed by unit tests.
"""
import os
import subprocess
from pathlib import Path

from django.conf import settings

CLI_ENV_PASSTHROUGH = ("PATH", "HOME", "LANG", "LC_ALL", "TZ", "DOCKER_HOST", "DOCKER_CONFIG", "DOCKER_CERT_PATH",
                       "DOCKER_TLS_VERIFY", "XDG_RUNTIME_DIR")
CONTAINER_ENV_FILE = "/data/instance.env"
CONTAINER_MEDIA = "/data/media"


class DockerError(RuntimeError):
    pass


class DockerCLI:
    """Thin wrapper around the ``docker`` binary. ``run`` never uses a shell and never logs the arguments' values of ``env``."""

    def __init__(self, binary=None):
        self.binary = binary or settings.DOCKER_BIN

    def run(self, *args, env=None, timeout=120, check=True):
        full_env = {k: os.environ[k] for k in CLI_ENV_PASSTHROUGH if k in os.environ}
        full_env.update(env or {})
        proc = subprocess.run([self.binary, *args], env=full_env, capture_output=True, text=True, timeout=timeout)
        if check and proc.returncode != 0:
            raise DockerError(f"docker {args[0]} failed: {proc.stderr.strip()[-500:]}")
        return proc


class DockerRunner:
    name = "docker"

    def __init__(self, cli=None):
        self.cli = cli or DockerCLI()

    # ---- naming ------------------------------------------------------------------------------------
    @staticmethod
    def web_name(instance):
        return f"unischedule-{instance.university.slug}-web"

    @staticmethod
    def worker_name(instance):
        return f"unischedule-{instance.university.slug}-worker"

    def image(self, instance):
        rel = instance.release if instance.release_id else None
        return rel.image_ref if rel is not None else f"{settings.DOCKER_IMAGE_REPO}:{instance.code_version}"

    def code_dir(self, instance):  # the code lives in the image
        return None

    def media_root_for_env(self, instance):
        return CONTAINER_MEDIA

    def base_url(self, instance):
        if settings.INSTANCE_URL_TEMPLATE:
            return settings.INSTANCE_URL_TEMPLATE.format(port=instance.port, slug=instance.university.slug)
        if settings.DOCKER_PUBLISH_PORTS:
            return f"http://127.0.0.1:{instance.port}"
        return f"http://{self.web_name(instance)}:8000"

    # ---- docker run argument builders ----------------------------------------------------------------
    def _mounts(self, instance):
        d = Path(instance.instance_dir)
        return ["-v", f"{d / 'media'}:{CONTAINER_MEDIA}", "-v", f"{d / '.env'}:{CONTAINER_ENV_FILE}:ro",
                "-e", f"INSTANCE_ENV_FILE={CONTAINER_ENV_FILE}"]

    @staticmethod
    def container_user():
        """Containers run as the same uid:gid that owns the instance directory (so media files never need chmod 777)."""
        configured = getattr(settings, "DOCKER_USER", "")
        return configured if configured and configured != "auto" else f"{os.getuid()}:{os.getgid()}"

    def _hardening(self):
        return ["--user", self.container_user(), "--security-opt", "no-new-privileges", "--cap-drop", "ALL",
                "--memory", settings.DOCKER_MEMORY, "--cpus", settings.DOCKER_CPUS]

    def web_args(self, instance):
        slug = instance.university.slug
        args = ["run", "-d", "--name", self.web_name(instance), "--label", f"unischedule.slug={slug}",
                "--label", "unischedule.role=web", "--network", settings.DOCKER_NETWORK, "--restart", "unless-stopped",
                *self._hardening(), *self._mounts(instance)]
        if settings.DOCKER_PUBLISH_PORTS:
            args += ["-p", f"127.0.0.1:{instance.port}:8000"]
        args += [self.image(instance), "gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000",
                 "--workers", str(settings.DOCKER_WEB_WORKERS), "--access-logfile", "-", "--error-logfile", "-"]
        return args

    def worker_args(self, instance):
        slug = instance.university.slug
        return ["run", "-d", "--name", self.worker_name(instance), "--label", f"unischedule.slug={slug}",
                "--label", "unischedule.role=worker", "--network", settings.DOCKER_NETWORK, "--restart", "unless-stopped",
                *self._hardening(), *self._mounts(instance), self.image(instance),
                "celery", "-A", "config.celery", "worker", "-Q", slug, "-n", f"{slug}@%h", "--concurrency=1", "-l", "info"]

    def manage_args(self, instance, args, extra_env):
        names = sorted(extra_env or {})
        cmd = ["run", "--rm", "--network", settings.DOCKER_NETWORK, *self._hardening(), *self._mounts(instance)]
        for n in names:                      # "-e NAME" without a value: docker copies it from the CLI's own environment
            cmd += ["-e", n]
        return cmd + [self.image(instance), "python", "manage.py", *args]

    # ---- operations ------------------------------------------------------------------------------------
    def run_manage(self, instance, *args, extra_env=None, timeout=300):
        return self.cli.run(*self.manage_args(instance, args, extra_env), env=extra_env, timeout=timeout, check=False)

    def _is_running(self, name):
        proc = self.cli.run("inspect", "-f", "{{.State.Running}}", name, check=False, timeout=20)
        return proc.returncode == 0 and proc.stdout.strip() == "true"

    def web_alive(self, instance):
        return self._is_running(self.web_name(instance))

    def worker_alive(self, instance):
        return self._is_running(self.worker_name(instance))

    def _recreate(self, name, args):
        self.cli.run("rm", "-f", name, check=False, timeout=60)   # a stale / exited container of the same name
        self.cli.run(*args, timeout=120)

    def start_worker(self, instance):
        if not self.worker_alive(instance):
            self._recreate(self.worker_name(instance), self.worker_args(instance))
        return None

    def start(self, instance):
        if not self.web_alive(instance):
            self._recreate(self.web_name(instance), self.web_args(instance))
        self.start_worker(instance)
        instance.state = instance.State.RUNNING
        instance.pid = None
        instance.worker_pid = None
        instance.save(update_fields=["pid", "worker_pid", "state"])
        return None

    def stop(self, instance):
        for name in (self.worker_name(instance), self.web_name(instance)):
            self.cli.run("stop", "-t", "15", name, check=False, timeout=60)
            self.cli.run("rm", "-f", name, check=False, timeout=60)
        instance.pid = None
        instance.worker_pid = None
        instance.state = instance.State.STOPPED
        instance.save(update_fields=["pid", "worker_pid", "state"])

    def logs(self, instance, which="web", tail=200):
        name = self.web_name(instance) if which == "web" else self.worker_name(instance)
        return self.cli.run("logs", "--tail", str(tail), name, check=False, timeout=30).stdout


_runner = None


def get_docker_runner():
    global _runner
    if _runner is None:
        _runner = DockerRunner()
    return _runner
