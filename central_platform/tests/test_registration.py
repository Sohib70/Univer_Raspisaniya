import pytest
from django.urls import reverse

from apps.audit.models import PlatformAuditLog
from apps.provisioning.models import ProvisioningJob
from apps.subscriptions.models import Subscription
from apps.universities import services
from apps.universities.forms import UniversityRegistrationForm
from apps.universities.models import UniversityRegistry
from config.crypto import decrypt

from .helpers import form_data

pytestmark = pytest.mark.django_db


def make_form(code="TDIU", **over):
    return UniversityRegistrationForm(form_data(code, **over))


# ---- form validation ---------------------------------------------------------------------------
def test_valid_form():
    assert make_form().is_valid()


@pytest.mark.parametrize("code", ["x", "bad code", "-lead", "a" * 31, "ünï"])
def test_invalid_codes_rejected(code):
    f = make_form(code)
    assert not f.is_valid() and "code" in f.errors


@pytest.mark.parametrize("field", ["phone", "admin_phone"])
@pytest.mark.parametrize("value", ["abc", "12", "+998 (90) 12; DROP"])
def test_invalid_phones_rejected(field, value):
    f = make_form(**{field: value})
    assert not f.is_valid() and field in f.errors


def test_duplicate_code_is_case_insensitive():
    services.register_university(make_form("TDIU"))
    f = make_form("tdiu")
    assert not f.is_valid() and "already exists" in f.errors["code"][0]


def test_invalid_email_rejected():
    assert "admin_email" in make_form(admin_email="not-an-email").errors


# ---- registration service ----------------------------------------------------------------------
def test_register_creates_everything_and_queues_exactly_one_task(django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=False) as callbacks:
        uni, job = services.register_university(make_form("SAMDU"))
    assert len(callbacks) == 1  # Celery task is only queued after the transaction commits
    assert uni.slug == "samdu" and uni.status == UniversityRegistry.Status.PENDING
    assert job.status == ProvisioningJob.Status.PENDING and job.completed_steps == []
    assert Subscription.objects.filter(university=uni, plan="trial").exists()
    assert PlatformAuditLog.objects.filter(action="university.register", target="samdu").exists()


def test_initial_password_is_encrypted_and_strong():
    _, job = services.register_university(make_form("TATU"))
    raw = job.initial_admin_password_enc
    pw = decrypt(raw)
    assert pw not in raw and len(pw) >= 20
    assert any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw)


def test_generated_passwords_are_unique():
    assert len({services.generate_password() for _ in range(50)}) == 50


def test_slug_collisions_get_suffix():
    a, _ = services.register_university(make_form("A_B"))
    b, _ = services.register_university(make_form("A-B"))
    assert (a.slug, b.slug) == ("a-b", "a-b-2")


def test_failed_registration_rolls_back(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(Subscription.objects, "create", boom)
    with pytest.raises(RuntimeError):
        services.register_university(make_form("ROLLBACK"))
    assert not UniversityRegistry.objects.filter(code="ROLLBACK").exists()
    assert not ProvisioningJob.objects.exists()


def test_audit_never_stores_secrets():
    from apps.audit.services import record

    row = record("x", password="p", db_password="q", token="t", note="ok")
    assert row.meta == {"password": "***", "db_password": "***", "token": "***", "note": "ok"}


# ---- views / access control --------------------------------------------------------------------
PROTECTED_GET = ["/", "/universities/", "/universities/new/", "/universities/whatever/"]
PROTECTED_POST = ["/provisioning/1/retry/", "/universities/whatever/status/", "/health/check-all/",
                  "/universities/whatever/health/"]


@pytest.mark.parametrize("url", PROTECTED_GET)
def test_anonymous_get_redirected_to_login(client, url):
    r = client.get(url)
    assert r.status_code == 302 and r["Location"].startswith("/login/")


@pytest.mark.parametrize("url", PROTECTED_POST)
def test_anonymous_post_redirected_to_login(client, url):
    r = client.post(url)
    assert r.status_code == 302 and r["Location"].startswith("/login/")


@pytest.mark.parametrize("url", ["/provisioning/1/retry/", "/universities/x/status/", "/health/check-all/"])
def test_mutating_views_reject_get(admin_client, url):
    assert admin_client.get(url).status_code == 405


def test_csrf_is_enforced(platform_admin):
    from django.test import Client

    c = Client(enforce_csrf_checks=True)
    c.force_login(platform_admin)
    assert c.post("/universities/new/", form_data("CSRF")).status_code == 403


def test_login_logout(client, platform_admin):
    assert client.post("/login/", {"username": "root", "password": "wrong"}).status_code == 200
    r = client.post("/login/", {"username": "root", "password": "Str0ng-Platform-Pass!"})
    assert r.status_code == 302
    assert client.get("/").status_code == 200
    client.post("/logout/")
    assert client.get("/").status_code == 302


def test_register_through_ui(admin_client, django_capture_on_commit_callbacks):
    with django_capture_on_commit_callbacks(execute=False) as cbs:
        r = admin_client.post("/universities/new/", form_data("UI-UNI"))
    assert r.status_code == 302 and r["Location"] == "/universities/ui-uni/"
    assert len(cbs) == 1
    page = admin_client.get(r["Location"])
    assert page.status_code == 200 and b"UI-UNI University" in page.content
    assert b"allocate" in page.content  # provisioning steps rendered


def test_register_form_shows_errors(admin_client):
    r = admin_client.post("/universities/new/", form_data("UI2", admin_email="nope"))
    assert r.status_code == 200 and b"Enter a valid email" in r.content
    assert not UniversityRegistry.objects.exists()


def test_list_search(admin_client):
    services.register_university(make_form("ALPHA", full_name="Alpha State University"))
    services.register_university(make_form("BETA", full_name="Beta Institute"))
    body = admin_client.get("/universities/", {"q": "alpha"}).content.decode()
    assert "Alpha State University" in body and "Beta Institute" not in body
    body = admin_client.get("/universities/", {"q": "BETA"}).content.decode()  # matches code, any case
    assert "Beta Institute" in body and "Alpha State University" not in body


def test_unknown_university_404(admin_client):
    assert admin_client.get("/universities/nope/").status_code == 404


def test_retry_only_failed_jobs(admin_client):
    _, job = services.register_university(make_form("RETRY"))
    admin_client.post(f"/provisioning/{job.pk}/retry/", follow=True)
    job.refresh_from_db()
    assert job.status == "pending"  # untouched: only failed jobs can be retried


def test_dashboard_renders_empty_and_with_data(admin_client):
    assert b"No instances yet" in admin_client.get("/").content
    services.register_university(make_form("DASH"))
    body = admin_client.get("/").content.decode()
    assert "DASH University" in body and "CPU" in body
