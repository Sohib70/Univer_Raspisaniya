"""REAL end-to-end provisioning: real PostgreSQL, real instance processes (see helpers.py)."""
import os
import subprocess
import time
from collections import Counter

import psycopg2
import pytest
from django.conf import settings
from django.core import mail

from apps.audit.models import PlatformAuditLog
from apps.instance_manager import runner
from apps.instance_manager import services as instance_services
from apps.provisioning import db, services
from apps.provisioning.models import ProvisioningJob
from apps.provisioning.tasks import run_provisioning

from .helpers import InstanceHTTP, provision, reveal_admin_password

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("e2e_cleanup")]


def wait_healthy(inst, seconds=20):
    end = time.time() + seconds
    while time.time() < end:
        if services._health_ok(inst):
            return True
        time.sleep(0.3)
    return False


def test_full_pipeline_creates_a_working_independent_instance(client):
    uni, job = provision()
    assert (uni.status, job.status) == ("active", "succeeded")
    assert job.completed_steps == [name for name, _ in services.STEPS]
    inst = uni.instance
    assert inst.state == "running" and inst.pid and runner.is_alive(inst.pid)

    with db.admin_cursor() as cur:  # a separate database, owned by a separate role
        cur.execute("SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname=%s", (inst.db_name,))
        assert cur.fetchone()[0] == inst.db_user
        cur.execute("SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname=%s", (inst.db_user,))
        assert cur.fetchone() == (False, False, False)

    assert len(mail.outbox) == 1 and mail.outbox[0].to == [uni.admin_email]
    pw, _ = reveal_admin_password(client)
    assert pw not in mail.outbox[0].body  # the e-mail carries a one-time link, never the password

    http = InstanceHTTP(inst.port, inst.subdomain)
    assert not InstanceHTTP(inst.port, inst.subdomain).login(uni.admin_email, "wrong-password")
    assert http.login(uni.admin_email, pw)
    status, _, html = http.request("GET", "/")
    assert status == 200 and uni.full_name in html
    status, _, body = http.request("GET", "/health/")
    assert status == 200 and f'"university": "{uni.slug}"' in body


def test_instance_tables_live_only_in_instance_db(client):
    uni, _ = provision()
    inst = uni.instance
    cfg = settings.PROVISIONING_DB_ADMIN                      # the cluster the platform provisions into (host AND port), not "whatever is on 5432"
    conn = psycopg2.connect(dbname=inst.db_name, user=inst.db_user, password=inst.db_password, host=cfg["host"], port=cfg["port"])
    cur = conn.cursor()
    cur.execute("select to_regclass('public.accounts_user'), to_regclass('public.universities_universityregistry')")
    assert cur.fetchone() == ("accounts_user", None)
    cur.execute("select count(*) from accounts_user")
    assert cur.fetchone()[0] == 1
    conn.close()


def test_no_secret_is_ever_logged(client):
    uni, job = provision()
    pw, _ = reveal_admin_password(client)
    inst = uni.instance
    job.refresh_from_db()
    log_file = open(os.path.join(inst.instance_dir, "instance.log")).read()
    audit = str(list(PlatformAuditLog.objects.values_list("meta", flat=True)))
    for secret in (pw, inst.db_password):
        for blob in (job.log, job.last_error, audit, log_file):
            assert secret not in blob


def test_secrets_in_subprocess_output_are_scrubbed(monkeypatch):
    real = runner.run_manage

    def leaky(instance, *args, **kw):
        if args and args[0] == "bootstrap_instance":
            pw = kw["extra_env"]["INSTANCE_ADMIN_PASSWORD"]
            return subprocess.CompletedProcess(args, 1, "", f"Traceback...\nValueError: bad value {pw} at line 3")
        return real(instance, *args, **kw)

    monkeypatch.setattr(runner, "run_manage", leaky)
    uni, job = provision()
    assert job.status == "failed" and job.current_step == "bootstrap"
    from config.crypto import decrypt

    pw = decrypt(job.initial_admin_password_enc)
    assert "***" in job.last_error and pw not in job.last_error and pw not in job.log
    assert pw not in str(list(PlatformAuditLog.objects.values_list("meta", flat=True)))


def test_failure_is_recorded_and_retry_resumes_from_failed_step(admin_client, monkeypatch):
    calls, fail = Counter(), {"on": True}
    originals = dict(services.STEPS)

    def wrap(name, fn):
        def inner(job, uni):
            calls[name] += 1
            if name == "migrate" and fail["on"]:
                raise RuntimeError("simulated migrate failure")
            return fn(job, uni)
        return inner

    monkeypatch.setattr(services, "STEPS", [(n, wrap(n, f)) for n, f in originals.items()])
    uni, job = provision()
    assert (job.status, uni.status) == ("failed", "failed")
    assert job.completed_steps == ["allocate", "create_db_role", "create_database", "write_env"]
    assert "simulated migrate failure" in job.last_error and job.current_step == "migrate"
    assert PlatformAuditLog.objects.filter(action="provisioning.failed", target=uni.slug).exists()
    assert b"Retry from failed step" in admin_client.get(f"/universities/{uni.slug}/").content

    fail["on"] = False
    admin_client.post(f"/provisioning/{job.pk}/retry/")
    job.refresh_from_db()
    uni.refresh_from_db()
    assert (job.status, uni.status, job.attempts) == ("succeeded", "active", 2)
    assert calls["allocate"] == calls["create_database"] == calls["write_env"] == 1  # not repeated
    assert calls["migrate"] == 2
    assert wait_healthy(uni.instance)


def test_run_job_is_reentrancy_safe():
    uni, job = provision()
    assert services.run_job(job.pk).attempts == 1  # succeeded job is not re-run
    ProvisioningJob.objects.filter(pk=job.pk).update(status="running")
    assert services.run_job(job.pk).attempts == 1  # a running job is not entered twice
    ProvisioningJob.objects.filter(pk=job.pk).update(status="succeeded")
    assert run_provisioning.apply(args=[job.pk]).get() == "succeeded"  # Celery re-delivery (acks_late) is harmless


def test_retry_rejected_unless_failed():
    _, job = provision()
    with pytest.raises(ValueError):
        services.retry_job(job)


def test_two_universities_get_distinct_resources():
    a, _ = provision()
    b, _ = provision()
    ia, ib = a.instance, b.instance
    assert len({ia.port, ib.port}) == 2 and len({ia.db_name, ib.db_name}) == 2
    assert len({ia.db_user, ib.db_user}) == 2 and len({ia.db_password, ib.db_password}) == 2
    assert ia.instance_dir != ib.instance_dir and ia.subdomain != ib.subdomain


def test_suspend_stops_the_instance_and_activate_restarts_it(admin_client):
    uni, _ = provision()
    inst = uni.instance
    http = InstanceHTTP(inst.port, inst.subdomain)
    assert http.request("GET", "/health/")[0] == 200

    admin_client.post(f"/universities/{uni.slug}/status/", {"action": "suspend"})
    uni.refresh_from_db()
    inst.refresh_from_db()
    assert (uni.status, inst.state, inst.pid) == ("suspended", "stopped", None)
    with pytest.raises(OSError):
        http.request("GET", "/health/")
    assert PlatformAuditLog.objects.filter(action="university.suspend", target=uni.slug).exists()

    with pytest.raises(instance_services.InstanceError):  # cannot suspend twice
        instance_services.suspend(uni)
    admin_client.post(f"/universities/{uni.slug}/status/", {"action": "activate"})
    uni.refresh_from_db()
    inst.refresh_from_db()
    assert (uni.status, inst.state) == ("active", "running")
    assert wait_healthy(inst)
    with pytest.raises(instance_services.InstanceError):  # cannot activate an active one
        instance_services.activate(uni)


@pytest.mark.parametrize("payload", [{}, {"action": ""}, {"action": "delete"}])
def test_status_endpoint_ignores_missing_or_unknown_action(admin_client, payload):
    """Regression: a request without a valid ``action`` used to fall through to *activate*."""
    uni, _ = provision()
    instance_services.suspend(uni)
    admin_client.post(f"/universities/{uni.slug}/status/", payload)
    uni.refresh_from_db()
    uni.instance.refresh_from_db()
    assert (uni.status, uni.instance.state) == ("suspended", "stopped")
    assert not PlatformAuditLog.objects.filter(action="university.activate", target=uni.slug).exists()


def test_data_survives_suspend_and_activate(client):
    uni, _ = provision()
    pw, _ = reveal_admin_password(client)
    inst = uni.instance
    instance_services.suspend(uni)
    instance_services.activate(uni)
    assert wait_healthy(inst)
    assert InstanceHTTP(inst.port, inst.subdomain).login(uni.admin_email, pw)


def test_db_role_helpers_are_idempotent_and_rotate_password():
    name = "uni_pt_helper"
    db.ensure_role(name, "first-password")
    db.ensure_database(name, name)
    db.ensure_role(name, "second-password")  # second call = password rotation, no error
    db.ensure_database(name, name)
    cfg = settings.PROVISIONING_DB_ADMIN
    kw = dict(dbname=name, user=name, host=cfg["host"], port=cfg["port"])
    psycopg2.connect(password="second-password", **kw).close()
    with pytest.raises(psycopg2.OperationalError):
        psycopg2.connect(password="first-password", **kw)


def test_instance_env_is_a_whitelist(monkeypatch):
    for k, v in {"FIELD_ENCRYPTION_KEY": "k", "CENTRAL_DB_PASSWORD": "c", "PROVISION_DB_PASSWORD": "p",
                 "DJANGO_SECRET_KEY": "s", "DB_PASSWORD": "leak", "SECRET_KEY": "leak", "DB_NAME": "leak"}.items():
        monkeypatch.setenv(k, v)

    class Fake:
        instance_dir = "/x"

    env = runner.instance_env(Fake(), {"INSTANCE_ADMIN_PASSWORD": "pw"})
    assert set(env) <= set(runner.ENV_PASSTHROUGH) | {"INSTANCE_ENV_FILE", "INSTANCE_ADMIN_PASSWORD"}
    assert env["INSTANCE_ENV_FILE"] == "/x/.env"
