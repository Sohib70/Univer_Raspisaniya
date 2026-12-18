"""Platform sign-in security (lockout, audit, no user enumeration), the audit-log screen, and the proxy / cookie settings."""
from datetime import timedelta

import pytest
from django.test import Client
from django.utils import timezone

from apps.accounts import services
from apps.accounts.models import LoginAttempt, PlatformAdmin
from apps.audit.models import PlatformAuditLog
from apps.audit.services import record

pytestmark = pytest.mark.django_db
PASSWORD = "Str0ng-Platform-Pass!"


def attempt(client, username="root", password="wrong-password", ip=None):
    extra = {"REMOTE_ADDR": ip} if ip else {}
    return client.post("/login/", {"username": username, "password": password}, **extra)


# ---------------------------------------------------------------------------------------------------------- lockout
def test_five_wrong_passwords_lock_the_username_even_for_the_right_one(platform_admin, settings):
    c = Client()
    for _ in range(settings.LOGIN_MAX_FAILURES):
        assert "Please enter a correct" in attempt(c).content.decode()
    r = attempt(c, password=PASSWORD)
    assert r.status_code == 200 and "Too many failed attempts" in r.content.decode()      # the correct password no longer helps
    assert "_auth_user_id" not in c.session
    assert PlatformAuditLog.objects.filter(action="login.locked", target="root").exists()


def test_a_lock_expires(platform_admin, settings):
    c = Client()
    for _ in range(settings.LOGIN_MAX_FAILURES):
        attempt(c)
    LoginAttempt.objects.update(created_at=timezone.now() - timedelta(minutes=settings.LOGIN_LOCK_MINUTES + 1))
    r = attempt(c, password=PASSWORD)
    assert r.status_code == 302 and "_auth_user_id" in c.session


def test_a_successful_sign_in_forgets_earlier_failures(platform_admin, settings):
    c = Client()
    for _ in range(settings.LOGIN_MAX_FAILURES - 1):
        attempt(c)
    assert attempt(c, password=PASSWORD).status_code == 302
    Client().post("/logout/")
    c2 = Client()
    for _ in range(settings.LOGIN_MAX_FAILURES - 1):
        attempt(c2)
    assert attempt(c2, password=PASSWORD).status_code == 302          # the counter started from zero again
    assert not LoginAttempt.objects.filter(username="root").exists()


def test_the_message_does_not_reveal_whether_a_username_exists(platform_admin):
    known = attempt(Client(), "root").content.decode()
    unknown = attempt(Client(), "nobody-here").content.decode()
    assert "Please enter a correct" in known and "Please enter a correct" in unknown
    import re
    strip = lambda html: "".join(re.sub(r'name="csrfmiddlewaretoken"\s+value="[^"]+"', "", html).split())   # noqa: E731
    assert strip(known).replace("root", "") == strip(unknown).replace("nobody-here", "")


def test_one_address_trying_many_usernames_is_locked_too(platform_admin, settings):
    c = Client()
    for i in range(settings.LOGIN_MAX_FAILURES * 4):
        attempt(c, f"user{i}", ip="203.0.113.7")
    r = attempt(c, "root", PASSWORD, ip="203.0.113.7")
    assert "Too many failed attempts" in r.content.decode()
    assert attempt(Client(), "root", PASSWORD, ip="198.51.100.9").status_code == 302        # somebody else is not affected


def test_failures_and_logins_are_audited_without_secrets(platform_admin):
    last = PlatformAuditLog.objects.order_by("-id").values_list("id", flat=True).first() or 0     # other tests may have left rows behind
    mine = lambda: PlatformAuditLog.objects.filter(id__gt=last)                                   # noqa: E731
    c = Client()
    attempt(c, "root", "my-secret-guess-123", ip="203.0.113.5")
    attempt(c, "root", PASSWORD)
    c.post("/logout/")
    actions = list(mine().order_by("id").values_list("action", flat=True))
    assert actions == ["login.failed", "login", "logout"]
    failed = mine().get(action="login.failed")
    assert failed.target == "root" and failed.ip_address == "203.0.113.5"
    assert "my-secret-guess-123" not in str(list(mine().values()))
    assert mine().get(action="login").actor == platform_admin


def test_usernames_are_case_insensitive_for_the_lock(platform_admin, settings):
    c = Client()
    for i in range(settings.LOGIN_MAX_FAILURES):
        attempt(c, "ROOT" if i % 2 else "root")
    assert "Too many failed attempts" in attempt(c, "Root", PASSWORD).content.decode()


def test_services_directly(settings):
    for _ in range(settings.LOGIN_MAX_FAILURES):
        services.register_failure("Someone", "10.0.0.1")
    assert services.is_locked_out("someone", None) and not services.is_locked_out("other", "10.0.0.2")
    services.clear_failures("SOMEONE")
    assert not services.is_locked_out("someone", None)


# ---------------------------------------------------------------------------------------------------------- the client address
def test_forwarded_for_is_only_trusted_behind_our_proxy(platform_admin, settings):
    settings.TRUST_PROXY_HEADERS = False
    attempt(Client(), "root", ip="10.1.1.1")
    assert PlatformAuditLog.objects.get(action="login.failed").ip_address == "10.1.1.1"
    PlatformAuditLog.objects.all().delete()
    Client().post("/login/", {"username": "root", "password": "x"}, HTTP_X_FORWARDED_FOR="9.9.9.9", REMOTE_ADDR="10.1.1.1")
    assert PlatformAuditLog.objects.get(action="login.failed").ip_address == "10.1.1.1"          # a spoofed header means nothing without the proxy
    PlatformAuditLog.objects.all().delete()
    settings.TRUST_PROXY_HEADERS = True
    Client().post("/login/", {"username": "root", "password": "x"}, HTTP_X_FORWARDED_FOR="9.9.9.9, 10.1.1.1", REMOTE_ADDR="10.1.1.1")
    assert PlatformAuditLog.objects.get(action="login.failed").ip_address == "9.9.9.9"


# ---------------------------------------------------------------------------------------------------------- audit-log screen
@pytest.fixture
def entries(platform_admin):
    record("university.register", actor=platform_admin, target="tdiu", code="TDIU")
    record("backup.create", actor=platform_admin, target="tatu", size=10)
    record("backup.delete", target="tatu")
    old = record("subscription.change", actor=platform_admin, target="tdiu")
    PlatformAuditLog.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=10))
    return old


def test_the_audit_screen_requires_login_and_is_read_only(client, admin_client, entries):
    assert "/login/" in Client().get("/audit/")["Location"]
    assert admin_client.post("/audit/").status_code == 405
    assert admin_client.get("/audit/").status_code == 200
    assert Client().get("/audit/export.csv").status_code == 302


def test_filters(admin_client, entries):
    def rows(**q):                                                                          # only the table: the action <select> lists every action
        html = admin_client.get("/audit/", q).content.decode()
        return html, html.split("<tbody>")[1] if "<tbody>" in html else ""

    _, body = rows()
    assert "university.register" in body and "backup.create" in body
    _, body = rows(q="tatu")
    assert "backup.create" in body and "backup.delete" in body and "university.register" not in body
    _, body = rows(action="backup.create")
    assert "backup.create" in body and "backup.delete" not in body
    _, body = rows(q="root")                                                                # by person
    assert "university.register" in body and "backup.delete" not in body
    _, body = rows(**{"from": timezone.localdate().isoformat()})
    assert "subscription.change" not in body and "university.register" in body
    _, body = rows(to=(timezone.localdate() - timedelta(days=5)).isoformat())
    assert "subscription.change" in body and "university.register" not in body
    assert "Nothing matches" in rows(q="zzzz-no-such-thing")[1]
    html, body = rows(**{"from": "yesterday-ish"})
    assert "is not a date" in html and "university.register" in body                         # a bad date is explained, not a crash
    for q in ({"from": "2026-13-45"}, {"page": "999"}, {"page": "abc"}):                    # junk input never crashes the page
        assert admin_client.get("/audit/", q).status_code == 200


def test_paging_keeps_the_filter(admin_client, platform_admin):
    for i in range(70):
        record("bulk.thing", actor=platform_admin, target=f"t{i}")
    record("other.thing", actor=platform_admin, target="x")
    body = admin_client.get("/audit/", {"action": "bulk.thing"}).content.decode()
    assert "Page 1 of 3" in body and "70 entries" in body and "action=bulk.thing&amp;page=2" in body
    assert "other.thing" not in body.split("<tbody>")[1]
    assert "Page 3 of 3" in admin_client.get("/audit/", {"action": "bulk.thing", "page": 3}).content.decode()


def test_csv_follows_the_filter_and_neutralises_formulas(admin_client, platform_admin):
    record("x.one", actor=platform_admin, target="=HYPERLINK(\"http://evil\",\"x\")")
    record("x.two", actor=platform_admin, target="plain")
    r = admin_client.get("/audit/export.csv", {"action": "x.one"})
    text = r.content.decode()
    assert r["Content-Type"].startswith("text/csv") and "attachment" in r["Content-Disposition"] and r["X-Content-Type-Options"] == "nosniff"
    lines = text.strip().splitlines()
    assert lines[0] == "time,actor,action,target,ip,details" and len(lines) == 2 and "x.two" not in text
    assert "'=HYPERLINK" in lines[1] and ",=HYPERLINK" not in lines[1]


def test_nothing_can_be_edited_through_the_admin_site(admin_client):
    from django.contrib import admin

    model_admin = admin.site._registry[PlatformAuditLog]
    assert not model_admin.has_add_permission(None) and not model_admin.has_change_permission(None) and not model_admin.has_delete_permission(None)


# ---------------------------------------------------------------------------------------------------------- production settings
def test_production_cookie_and_proxy_settings():
    """Run settings in a fresh interpreter with DEBUG off and the proxy switch on: this is what the deployed platform uses."""
    import json
    import os
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "PYTHONPATH", "VIRTUAL_ENV")}
    env.update({"DJANGO_DEBUG": "0", "TRUST_PROXY_HEADERS": "1", "CSRF_TRUSTED_ORIGINS": "https://central.unischedule.uz, https://x.example",
                "DJANGO_SECRET_KEY": "s" * 50, "DJANGO_ALLOWED_HOSTS": "central.unischedule.uz", "FIELD_ENCRYPTION_KEY": "x", "DJANGO_SETTINGS_MODULE": "config.settings"})
    code = ("import json, django; from django.conf import settings as s; "
            "print(json.dumps({k: getattr(s, k) for k in ['SESSION_COOKIE_SECURE','CSRF_COOKIE_SECURE','SECURE_SSL_REDIRECT','SECURE_HSTS_SECONDS',"
            "'SECURE_PROXY_SSL_HEADER','CSRF_TRUSTED_ORIGINS','X_FRAME_OPTIONS','SESSION_COOKIE_HTTPONLY']}))")
    proc = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, cwd=str(__import__("pathlib").Path(__file__).resolve().parents[1]))
    assert proc.returncode == 0, proc.stderr[-800:]
    got = json.loads(proc.stdout.strip().splitlines()[-1])
    assert got["SESSION_COOKIE_SECURE"] and got["CSRF_COOKIE_SECURE"] and got["SECURE_SSL_REDIRECT"] and got["SECURE_HSTS_SECONDS"] >= 31536000
    assert got["SECURE_PROXY_SSL_HEADER"] == ["HTTP_X_FORWARDED_PROTO", "https"] and got["X_FRAME_OPTIONS"] == "DENY" and got["SESSION_COOKIE_HTTPONLY"]
    assert got["CSRF_TRUSTED_ORIGINS"] == ["https://central.unischedule.uz", "https://x.example"]


def test_the_admin_site_has_no_login_form_of_its_own(platform_admin):
    """/django-admin/login/ would be a second, UNthrottled place to guess passwords: it must lead to the protected login view."""
    c = Client()
    for method in (c.get, c.post):
        r = method("/django-admin/login/", {"username": "root", "password": "guess"})
        assert r.status_code == 302 and r["Location"].startswith("/login/")
    assert not LoginAttempt.objects.exists()                       # nothing was evaluated there
    assert c.get("/django-admin/").status_code == 302 and "/login/" in c.get("/django-admin/")["Location"]
