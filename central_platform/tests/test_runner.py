"""Per-instance Celery worker (process runner) - REAL processes, REAL Redis broker."""
import os
import signal
import time

import pytest
from celery import Celery
from django.conf import settings

from apps.audit.models import PlatformAuditLog
from apps.instance_manager import runner
from apps.instance_manager import services as instance_services
from apps.monitoring import services as mon

from .helpers import InstanceHTTP, provision

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("e2e_cleanup")]


def probe(inst):
    """A control-plane client that speaks to workers using the SAME key prefix as the instance."""
    app = Celery("probe", broker=settings.INSTANCE_BROKER_URL, set_as_current=False)
    app.conf.broker_transport_options = {"global_keyprefix": f"{inst.university.slug}:"}
    app.conf.broker_connection_retry_on_startup = True
    return app


def wait_for(fn, seconds=25, step=0.4):
    end = time.time() + seconds
    while time.time() < end:
        result = fn()
        if result:
            return result
        time.sleep(step)
    return None


def ping_worker(inst):
    ins = probe(inst).control.inspect(timeout=2)
    reply = ins.ping() or {}
    return {n: r for n, r in reply.items() if n.startswith(f"{inst.university.slug}@")}


def test_provisioning_starts_a_worker_that_listens_on_its_own_queue():
    uni, job = provision()
    assert job.status == "succeeded", job.last_error
    inst = uni.instance
    assert inst.worker_pid and runner.worker_alive(inst) and inst.worker_pid != inst.pid
    assert wait_for(lambda: ping_worker(inst)), "the worker never answered on the broker"
    queues = probe(inst).control.inspect(timeout=2).active_queues() or {}
    mine = [q["name"] for node, qs in queues.items() if node.startswith(f"{uni.slug}@") for q in qs]
    assert mine == [uni.slug]
    assert (os.path.exists(os.path.join(inst.instance_dir, "worker.log")))


def test_worker_gets_the_same_sanitised_environment_as_the_web_process(monkeypatch):
    monkeypatch.setenv("FIELD_ENCRYPTION_KEY", "leak-fek")
    monkeypatch.setenv("CENTRAL_DB_PASSWORD", "leak-central")
    uni, job = provision()
    assert job.status == "succeeded", job.last_error
    inst = uni.instance
    env = open(f"/proc/{inst.worker_pid}/environ", "rb").read().split(b"\0")
    names = {e.split(b"=", 1)[0].decode() for e in env if e}
    assert "FIELD_ENCRYPTION_KEY" not in names and "CENTRAL_DB_PASSWORD" not in names
    assert "INSTANCE_ENV_FILE" in names and "INSTANCE_ADMIN_PASSWORD" not in names


def test_two_universities_have_two_independent_workers():
    a, _ = provision()
    b, _ = provision()
    ia, ib = a.instance, b.instance
    assert wait_for(lambda: ping_worker(ia)) and wait_for(lambda: ping_worker(ib))
    assert set(ping_worker(ia)) != set(ping_worker(ib))
    runner.stop(ia)                      # one university down: the other one's worker keeps answering
    assert not ping_worker(ia) or not runner.worker_alive(ia)
    assert runner.worker_alive(ib) and ping_worker(ib)


def test_suspend_stops_web_and_worker_and_activate_restores_both(admin_client):
    uni, _ = provision()
    inst = uni.instance
    old_worker = inst.worker_pid
    instance_services.suspend(uni)
    inst.refresh_from_db()
    assert (inst.pid, inst.worker_pid, inst.state) == (None, None, "stopped")
    assert not runner.is_alive(old_worker)
    instance_services.activate(uni)
    inst.refresh_from_db()
    assert inst.state == "running" and runner.web_alive(inst) and runner.worker_alive(inst)
    assert inst.worker_pid != old_worker
    assert wait_for(lambda: ping_worker(inst))


def test_health_check_reports_and_repairs_a_dead_worker():
    uni, _ = provision()
    inst = uni.instance
    dead = inst.worker_pid
    os.killpg(os.getpgid(dead), signal.SIGKILL)
    assert wait_for(lambda: not runner.is_alive(dead), seconds=10, step=0.1)
    try:
        os.waitpid(dead, os.WNOHANG)
    except ChildProcessError:
        pass
    h = mon.check_instance(inst)
    inst.refresh_from_db()
    assert "restarted" in h.detail and inst.worker_pid != dead and runner.worker_alive(inst)
    assert PlatformAuditLog.objects.filter(action="instance.worker_restarted", target=uni.slug).exists()
    assert wait_for(lambda: ping_worker(inst))
    assert mon.check_instance(inst).healthy                # everything is up again


def test_unhealthy_when_worker_is_down_and_auto_restart_is_off(settings):
    settings.AUTO_RESTART_WORKER = False
    uni, _ = provision()
    inst = uni.instance
    dead = inst.worker_pid
    os.killpg(os.getpgid(dead), signal.SIGKILL)
    wait_for(lambda: not runner.is_alive(dead), seconds=10, step=0.1)
    try:
        os.waitpid(dead, os.WNOHANG)
    except ChildProcessError:
        pass
    h = mon.check_instance(inst)
    assert h.http_ok and h.db_ok and not h.worker_ok and not h.healthy and "worker is down" in h.detail


def test_web_crash_also_cleans_up_the_orphaned_worker():
    uni, _ = provision()
    inst = uni.instance
    worker = inst.worker_pid
    os.killpg(os.getpgid(inst.pid), signal.SIGKILL)
    wait_for(lambda: not runner.is_alive(inst.pid), seconds=10, step=0.1)
    mon.check_instance(inst)
    inst.refresh_from_db()
    assert (inst.state, inst.pid, inst.worker_pid) == ("stopped", None, None)
    assert wait_for(lambda: not runner.is_alive(worker), seconds=20)


def test_gunicorn_web_server_mode(settings):
    settings.PROCESS_WEB_SERVER = "gunicorn"
    settings.PROCESS_WEB_WORKERS = 1
    uni, job = provision()
    assert job.status == "succeeded", job.last_error
    inst = uni.instance
    cmdline = open(f"/proc/{inst.pid}/cmdline").read()
    assert "gunicorn" in cmdline and f"127.0.0.1:{inst.port}" in cmdline
    assert InstanceHTTP(inst.port, inst.subdomain).request("GET", "/health/")[0] == 200
    assert runner.worker_alive(inst)
