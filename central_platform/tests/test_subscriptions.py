"""Subscriptions: state computation, renewal, the nightly enforcement job, and that every periodic task actually exists."""
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.audit.models import PlatformAuditLog
from apps.instance_manager import runner
from apps.instance_manager.models import InstanceRegistry
from apps.subscriptions import services
from apps.subscriptions.models import Subscription
from apps.universities.models import UniversityRegistry
from apps.universities.forms import UniversityRegistrationForm
from config import celery_app

from . import helpers

pytestmark = pytest.mark.django_db
TODAY = timezone.localdate


@pytest.fixture(autouse=True)
def _limits(settings):
    settings.SUBSCRIPTION_WARN_DAYS, settings.SUBSCRIPTION_GRACE_DAYS, settings.SUBSCRIPTION_TRIAL_DAYS = 14, 7, 30
    settings.SUBSCRIPTION_ENFORCE = True


@pytest.fixture
def calls(monkeypatch):
    log = []
    monkeypatch.setattr(runner, "stop", lambda inst: log.append(("stop", inst.university.slug)))
    monkeypatch.setattr(runner, "start", lambda inst: log.append(("start", inst.university.slug)))
    return log


_n = [0]


def make_uni(ends_in=None, *, status="active", plan="standard", by="", instance=True):
    """A university row (+ instance row, no real process / database) with a subscription ending ``ends_in`` days from today."""
    _n[0] += 1
    n = _n[0]
    uni = UniversityRegistry.objects.create(
        full_name=f"Sub University {n}", short_name=f"Sub{n}", code=f"sub-{n}", slug=f"sub-{n}", university_type="state", region="r", city="c",
        address="a", phone="1", email="a@b.uz", admin_full_name="A B", admin_email="a@b.uz", admin_phone="1", status=status, suspended_by=by)
    if instance:
        InstanceRegistry.objects.create(university=uni, subdomain=f"sub-{n}.test", db_name=f"uni_sub_{n}", db_user=f"u_sub_{n}",
                                        db_password_enc="x", port=18000 + n, instance_dir=f"/nonexistent/{n}", code_version="0.1.0",
                                        state="running" if status == "active" else "stopped")
    if ends_in is not None or plan:
        Subscription.objects.create(university=uni, plan=plan, starts_on=TODAY() - timedelta(days=400),
                                    ends_on=None if ends_in is None else TODAY() + timedelta(days=ends_in))
    return uni


# ---------------------------------------------------------------------------------------------------------- state
@pytest.mark.parametrize("ends_in, state", [(None, "active"), (400, "active"), (15, "active"), (14, "expiring"), (0, "expiring"), (-1, "grace"),
                                            (-7, "grace"), (-8, "expired"), (-300, "expired")])
def test_state_boundaries(ends_in, state):
    uni = make_uni(ends_in)
    assert services.describe(uni)["state"] == state


def test_no_subscription_is_its_own_state():
    uni = make_uni(plan=None, ends_in=None)
    assert services.describe(uni)["state"] == "none"


def test_days_left_is_negative_after_the_end():
    assert services.describe(make_uni(-3))["days_left"] == -3
    assert services.describe(make_uni(9))["days_left"] == 9
    assert services.describe(make_uni(None))["days_left"] is None


# ---------------------------------------------------------------------------------------------------------- registration trial
def _register(monkeypatch, code):
    from apps.provisioning.tasks import run_provisioning
    from apps.universities import services as uni_services

    monkeypatch.setattr(run_provisioning, "delay", lambda *a, **k: None)      # no real provisioning in this test
    form = UniversityRegistrationForm(helpers.form_data(code))
    assert form.is_valid(), form.errors
    return uni_services.register_university(form)[0]


def test_a_new_university_gets_a_trial_with_an_end_date(monkeypatch):
    uni = _register(monkeypatch, helpers.new_code("trial"))
    sub = services.current(uni)
    assert sub.plan == "trial" and sub.ends_on == TODAY() + timedelta(days=30)


def test_trial_days_zero_means_no_end_date(monkeypatch, settings):
    settings.SUBSCRIPTION_TRIAL_DAYS = 0
    assert services.current(_register(monkeypatch, helpers.new_code("notrial"))).ends_on is None


# ---------------------------------------------------------------------------------------------------------- change / extend
def test_change_keeps_history_and_one_current_subscription(platform_admin):
    uni = make_uni(5, plan="trial")
    new = services.change(uni, plan="premium", ends_on=TODAY() + timedelta(days=365), user=platform_admin)
    assert uni.subscriptions.count() == 2 and list(uni.subscriptions.filter(is_active=True)) == [new]
    log = PlatformAuditLog.objects.get(action="subscription.change")
    assert log.actor == platform_admin and log.target == uni.slug and log.meta["plan"] == "premium"


def test_change_validation():
    uni = make_uni(5)
    with pytest.raises(services.SubscriptionError, match="end date"):
        services.change(uni, plan="trial", ends_on=None)
    with pytest.raises(services.SubscriptionError, match="Unknown plan"):
        services.change(uni, plan="enterprise", ends_on=None)
    with pytest.raises(services.SubscriptionError, match="too far"):
        services.change(uni, plan="standard", ends_on=TODAY() - timedelta(days=4000))
    assert uni.subscriptions.count() == 1                     # nothing half-done


def test_extend_counts_from_the_current_end_or_from_today():
    soon = make_uni(10)
    assert services.extend(soon, 30).ends_on == TODAY() + timedelta(days=40)
    over = make_uni(-50)
    assert services.extend(over, 30).ends_on == TODAY() + timedelta(days=30)
    unlimited = make_uni(None)
    assert services.extend(unlimited, 30).ends_on == TODAY() + timedelta(days=30)
    for bad in (0, -5, 4000):
        with pytest.raises(services.SubscriptionError):
            services.extend(soon, bad)


def test_expiring_lists_only_those_who_need_attention_soonest_first():
    a, b, c, ok, gone = make_uni(10), make_uni(-2), make_uni(3), make_uni(200), make_uni(None)
    assert [r["university"] for r in services.expiring()] == [b, c, a]
    assert [r["university"] for r in services.expiring(days=5)] == [b, c]


# ---------------------------------------------------------------------------------------------------------- enforcement
def test_enforce_suspends_only_what_expired_beyond_the_grace_period(calls):
    expired, grace, fine, unlimited = make_uni(-30), make_uni(-3), make_uni(100), make_uni(None)
    r = services.enforce()
    assert r["suspended"] == [expired.slug] and r["applied"] is True
    expired.refresh_from_db()
    assert expired.status == "suspended" and expired.suspended_by == "subscription"
    assert calls == [("stop", expired.slug)]
    for u in (grace, fine, unlimited):
        u.refresh_from_db()
        assert u.status == "active"
    assert grace.slug in r["warnings"]
    assert PlatformAuditLog.objects.filter(action="subscription.enforce").exists()


def test_enforce_is_a_dry_run_unless_switched_on(calls, settings):
    settings.SUBSCRIPTION_ENFORCE = False
    expired = make_uni(-30)
    r = services.enforce()
    assert r["suspended"] == [expired.slug] and r["applied"] is False
    expired.refresh_from_db()
    assert expired.status == "active" and calls == []


def test_a_university_without_any_subscription_is_suspended_too(calls):
    uni = make_uni(plan=None, ends_in=None)
    assert services.enforce()["suspended"] == [uni.slug]


def test_renewal_reactivates_only_what_the_job_suspended(calls):
    auto, manual = make_uni(-30), make_uni(-30)
    services.enforce()
    manual.refresh_from_db()
    # a person suspends this one by hand (and its subscription is in order)
    manual.status, manual.suspended_by = "suspended", "admin"
    manual.save()
    services.extend(auto, 60)
    services.extend(manual, 60)
    calls.clear()
    r = services.enforce()
    assert r["activated"] == [auto.slug]
    auto.refresh_from_db(), manual.refresh_from_db()
    assert auto.status == "active" and auto.suspended_by == "" and manual.status == "suspended"
    assert calls == [("start", auto.slug)]


def test_enforce_twice_does_nothing_the_second_time(calls):
    make_uni(-30)
    services.enforce()
    calls.clear()
    r = services.enforce()
    assert r["suspended"] == [] and r["activated"] == [] and calls == []


def test_one_failing_university_does_not_stop_the_others(monkeypatch):
    bad, good = make_uni(-30), make_uni(-30)
    stopped = []

    def stop(inst):
        if inst.university.slug == bad.slug:
            raise RuntimeError("docker is down")
        stopped.append(inst.university.slug)

    monkeypatch.setattr(runner, "stop", stop)
    r = services.enforce()
    assert stopped == [good.slug] and r["suspended"] == [good.slug] and len(r["errors"]) == 1 and bad.slug in r["errors"][0]
    bad.refresh_from_db()
    assert bad.status == "active"                              # untouched, retried by the next run


def test_universities_that_are_not_active_are_left_alone(calls):
    for status in ("pending", "provisioning", "failed"):
        make_uni(-30, status=status, instance=False)
    assert services.enforce()["suspended"] == []


# ---------------------------------------------------------------------------------------------------------- periodic tasks
def test_every_beat_entry_points_to_a_registered_task(settings):
    celery_app.loader.import_default_modules()
    missing = [f"{name}: {e['task']}" for name, e in settings.CELERY_BEAT_SCHEDULE.items() if e["task"] not in celery_app.tasks]
    assert not missing, f"beat would send tasks no worker knows: {missing}"


def test_the_enforce_task_runs(calls):
    from apps.subscriptions.tasks import enforce

    make_uni(-30)
    assert enforce.delay().get() == {"applied": True, "suspended": 1, "activated": 0, "errors": 0}


# ---------------------------------------------------------------------------------------------------------- views
def test_views_require_a_platform_admin(client):
    uni = make_uni(10)
    for url in ("/subscriptions/",):
        r = client.get(url)
        assert r.status_code == 302 and "/login/" in r["Location"]
    for url in (f"/universities/{uni.slug}/subscription/", f"/universities/{uni.slug}/subscription/extend/"):
        r = client.post(url, {"days": 10, "plan": "premium"})
        assert r.status_code == 302 and "/login/" in r["Location"]
    assert uni.subscriptions.count() == 1


def test_change_and_extend_through_the_pages(admin_client):
    uni = make_uni(5, plan="trial")
    end = (TODAY() + timedelta(days=200)).isoformat()
    r = admin_client.post(f"/universities/{uni.slug}/subscription/", {"plan": "premium", "ends_on": end}, follow=True)
    assert r.status_code == 200 and "updated" in r.content.decode()
    assert services.current(uni).plan == "premium" and services.current(uni).ends_on.isoformat() == end
    r = admin_client.post(f"/universities/{uni.slug}/subscription/extend/", {"days": 30}, follow=True)
    assert "renewed until" in r.content.decode()
    assert services.current(uni).ends_on.isoformat() == (TODAY() + timedelta(days=230)).isoformat()
    # GET is not allowed, junk is refused with a message
    assert admin_client.get(f"/universities/{uni.slug}/subscription/").status_code == 405
    r = admin_client.post(f"/universities/{uni.slug}/subscription/extend/", {"days": "abc"}, follow=True)
    assert "between 1 and 3660" in r.content.decode()
    r = admin_client.post(f"/universities/{uni.slug}/subscription/", {"plan": "trial", "ends_on": ""}, follow=True)
    assert "needs an end date" in r.content.decode()
    assert admin_client.post("/universities/nope/subscription/extend/", {"days": 5}).status_code == 404


def test_list_page_filters_by_state(admin_client):
    a, b = make_uni(-30), make_uni(100)
    body = admin_client.get("/subscriptions/").content.decode()
    assert a.short_name in body and b.short_name in body
    body = admin_client.get("/subscriptions/?state=expired").content.decode()
    assert a.short_name in body and b.short_name not in body and "Expired" in body


def test_detail_page_shows_the_subscription_and_the_automatic_suspension(admin_client, calls):
    uni = make_uni(-30)
    services.enforce()
    body = admin_client.get(f"/universities/{uni.slug}/").content.decode()
    assert "Subscription" in body and "Suspended automatically" in body and 'name="days"' in body
