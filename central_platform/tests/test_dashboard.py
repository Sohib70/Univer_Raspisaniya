"""Central dashboard (spec 4.1): totals, usage statistics reported by the instances, and the "needs attention" panel."""
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.backups.models import BackupRecord
from apps.instance_manager.models import CodeRelease, UpgradeRecord
from apps.monitoring import selectors, services
from apps.monitoring.models import InstanceHealth
from apps.provisioning.models import ProvisioningJob

from .helpers import provision
from .test_subscriptions import make_uni

pytestmark = pytest.mark.django_db


def health(uni, **kw):
    base = dict(http_ok=True, db_ok=True, worker_ok=True, response_ms=12)
    base.update(kw)
    return InstanceHealth.objects.create(instance=uni.instance, **base)


def ok_backup(uni, days_ago=0):
    b = BackupRecord.objects.create(university=uni, status="succeeded")
    BackupRecord.objects.filter(pk=b.pk).update(created_at=timezone.now() - timedelta(days=days_ago))
    return b


def texts():
    return [a["text"] for a in selectors.attention()]


def test_usage_totals_use_the_latest_report_of_every_instance():
    a, b, silent = make_uni(300), make_uni(300), make_uni(300)
    health(a, users_total=5, users_signed_in_30d=3, teachers=2, students=10, groups=1)
    health(a, users_total=7, users_signed_in_30d=4, teachers=3, students=20, groups=2)        # newer report replaces the older one
    health(b, users_total=1, users_signed_in_30d=1, teachers=0, students=0, groups=0)
    health(silent)                                                                           # an instance that reports no counts
    t = selectors.usage_totals()
    assert t == {"users_total": 8, "users_signed_in_30d": 5, "teachers": 3, "students": 20, "groups": 2, "reporting": 2}


def test_dashboard_shows_the_numbers_the_specification_asks_for(admin_client):
    a = make_uni(300)
    ok_backup(a.__class__.objects.get(pk=a.pk))
    health(a, users_total=42, users_signed_in_30d=30, teachers=7, students=99, groups=5)
    body = admin_client.get("/").content.decode()
    for needle in ("Universities", "Active", "Not active", "Instances", "CPU", "RAM", "Disk", "Users (all universities)", "42", "99", "Worker", "Recently registered"):
        assert needle in body, needle
    assert "Needs attention" not in body                                                       # a healthy platform shows no alarm


def test_a_healthy_platform_needs_no_attention():
    uni = make_uni(300)
    health(uni)
    ok_backup(uni)
    assert selectors.attention() == []


def test_unhealthy_instances_are_reported_by_what_is_down():
    uni = make_uni(300)
    ok_backup(uni)
    health(uni, worker_ok=False)
    health(uni, worker_ok=False)
    assert any("unhealthy: worker down" in t for t in texts())
    health(uni, http_ok=False, db_ok=False)
    assert any("web, database down" in t for t in texts())
    health(uni)                                                                                # recovered: the latest check wins
    assert texts() == []


def test_stopped_suspended_and_never_checked_instances_raise_no_health_alarm():
    stopped = make_uni(300, status="suspended")
    never = make_uni(300)
    ok_backup(stopped), ok_backup(never)
    health(stopped, http_ok=False, db_ok=False, worker_ok=False)
    assert texts() == []


def test_backup_warnings():
    uni = make_uni(300)
    assert any("no successful backup" in t for t in texts())                                   # never backed up
    ok_backup(uni, days_ago=5)
    assert any("no successful backup in the last 2 days" in t for t in texts())
    ok_backup(uni, days_ago=0)
    assert texts() == []
    BackupRecord.objects.create(university=uni, status="failed", kind="scheduled")
    assert any("scheduled backup failed" in t for t in texts())


def test_failed_provisioning_and_upgrades_come_first():
    uni = make_uni(300)
    ok_backup(uni)
    ProvisioningJob.objects.create(university=make_uni(300, status="failed", instance=False), status="failed", current_step="migrate")
    UpgradeRecord.objects.create(instance=uni.instance, from_version="1", to_version="2", status="rolled_back")
    UpgradeRecord.objects.create(instance=uni.instance, from_version="1", to_version="3", status="failed")
    items = selectors.attention()
    assert [i["tone"] for i in items] == sorted((i["tone"] for i in items), key=lambda t: {"danger": 0, "warning": 1}.get(t, 2))
    joined = " | ".join(i["text"] for i in items)
    assert "provisioning failed at migrate" in joined and "to 3 failed" in joined and "to 2 was rolled back" in joined
    assert all(i["url"].startswith("/universities/") for i in items)


def test_subscriptions_about_to_expire_are_reported():
    uni = make_uni(5)
    ok_backup(uni)
    health(uni)
    t = texts()
    assert len(t) == 1 and "expiring soon" in t[0] and "5 days left" in t[0]


def test_attention_panel_is_on_the_dashboard(admin_client):
    uni = make_uni(-30)
    health(uni, worker_ok=False)
    body = admin_client.get("/").content.decode()
    assert "Needs attention" in body and "worker down" in body and "subscription - expired" in body


# ---------------------------------------------------------------------------------------------------------- health history retention
def test_old_health_rows_are_pruned_but_each_instance_keeps_its_latest():
    a, b = make_uni(300), make_uni(300)
    old = timezone.now() - timedelta(days=60)
    for uni in (a, b):
        for _ in range(3):
            h = health(uni)
            InstanceHealth.objects.filter(pk=h.pk).update(checked_at=old)
    fresh = health(a)
    assert services.prune_health() == 5                       # 6 old rows, but the newest old row of ``b`` stays: it is b's only latest
    assert InstanceHealth.objects.filter(instance=a.instance).count() == 1 and InstanceHealth.objects.get(instance=a.instance) == fresh
    assert InstanceHealth.objects.filter(instance=b.instance).count() == 1
    assert services.prune_health() == 0


def test_the_prune_task_exists_and_is_scheduled(settings):
    from config import celery_app

    celery_app.loader.import_default_modules()
    assert "monitoring.prune" in celery_app.tasks
    assert settings.CELERY_BEAT_SCHEDULE["health-retention"]["task"] == "monitoring.prune"


# ---------------------------------------------------------------------------------------------------------- statistics from a real instance
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("e2e_cleanup")
def test_a_real_instance_reports_its_counts_and_only_to_central():
    uni, job = provision()
    assert job.status == "succeeded", job.last_error
    inst = uni.instance
    h = services.check_instance(inst)
    assert h.healthy and h.users_total == 1 and h.users_signed_in_30d == 0 and (h.teachers, h.students, h.groups) == (0, 0, 0)
    assert h.published_timetable is False
    assert selectors.usage_totals()["users_total"] >= 1
    # a different key (another university's, or a guess) gets nothing: the endpoint pretends not to exist
    inst.set_support_key("not-the-key-" + "q" * 30)
    inst.save()
    assert services.fetch_stats(inst) is None
    assert services.check_instance(inst).users_total is None                 # health still works; only the counts are missing
