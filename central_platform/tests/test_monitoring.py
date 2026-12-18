import os
import signal
import time

import pytest

from apps.instance_manager import runner
from apps.monitoring import services as mon
from apps.monitoring.models import InstanceHealth
from apps.monitoring.tasks import check_all_instances

from .helpers import provision

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("e2e_cleanup")]


def test_system_metrics_are_sane():
    m = mon.system_metrics()
    for k in ("cpu_percent", "ram_percent", "disk_percent"):
        assert 0 <= m[k] <= 100
    assert m["cpu_count"] >= 1 and m["ram_total_gb"] > 0 and m["disk_total_gb"] > 0


def test_healthy_instance_is_reported_healthy():
    uni, _ = provision()
    h = mon.check_instance(uni.instance)
    assert h.healthy and h.http_ok and h.db_ok and h.response_ms is not None
    assert h.db_size_bytes and h.db_size_bytes > 1_000_000  # real size of the university's own database


def test_stopped_instance_is_reported_unhealthy_with_reason():
    uni, _ = provision()
    runner.stop(uni.instance)
    h = mon.check_instance(uni.instance)
    assert not h.healthy and "stopped" in h.detail and h.db_size_bytes  # DB size is still readable


def test_crashed_process_is_detected_and_registry_corrected():
    uni, _ = provision()
    inst = uni.instance
    os.killpg(os.getpgid(inst.pid), signal.SIGKILL)
    for _ in range(40):  # reap zombie + wait until the process is really gone
        try:
            os.waitpid(inst.pid, os.WNOHANG)
        except ChildProcessError:
            pass
        if not runner.is_alive(inst.pid):
            break
        time.sleep(0.1)
    h = mon.check_instance(inst)
    inst.refresh_from_db()
    assert not h.healthy and inst.state == "stopped" and inst.pid is None


def test_dashboard_and_actions(admin_client):
    uni, _ = provision()
    assert admin_client.post("/health/check-all/", follow=True).status_code == 200
    assert InstanceHealth.objects.filter(instance=uni.instance, http_ok=True).count() == 1
    body = admin_client.get("/").content.decode()
    assert uni.short_name in body and uni.instance.subdomain in body and "ok" in body
    r = admin_client.post(f"/universities/{uni.slug}/health/", follow=True)
    assert b"Healthy." in r.content
    assert InstanceHealth.objects.filter(instance=uni.instance).count() == 2
    assert b"healthy" in admin_client.get(f"/universities/{uni.slug}/").content


def test_celery_beat_task_checks_every_instance():
    provision()
    provision()
    assert check_all_instances() == 2
    assert InstanceHealth.objects.count() == 2
