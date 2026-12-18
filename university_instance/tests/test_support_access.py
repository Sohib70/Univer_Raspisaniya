"""Support access: the university administrator lets the platform's technical support look at THIS university - read-only, time-limited,
single-use, audited and revocable. Nobody else can get in."""
import time
from datetime import timedelta

import pytest
from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts import support
from apps.accounts.models import SupportGrant
from apps.accounts.permissions import SUPPORT_PERMISSIONS, user_permissions
from apps.audit.models import AuditLog
from apps.notifications.models import Notification
from tests import factories as F

pytestmark = pytest.mark.django_db
KEY = "test-signing-key-" + "x" * 32
User = get_user_model()


@pytest.fixture(autouse=True)
def _key(settings):
    settings.SUPPORT_SIGNING_KEY = KEY


def login(user):
    c = Client()
    c.force_login(user)
    return c


def token_for(code, *, key=KEY, slug=None, exp=None, engineer="eng.ali", version=1, **extra):
    payload = {"v": version, "u": slug or settings.UNIVERSITY_SLUG, "code": code, "eng": engineer, "iat": int(time.time()),
               "exp": int(time.time()) + 90 if exp is None else exp, "n": "abc", **extra}
    return support.sign_token(key, payload)


@pytest.fixture
def admin(admin_user):
    return admin_user


@pytest.fixture
def grant(admin):
    g, code = support.create_grant(admin, reason="Generator shows an error", hours=4)
    return g, code


def enter(code, **kw):
    c = Client()
    r = c.get("/support/enter/", {"token": token_for(code, **kw)})
    return c, r


# ---------------------------------------------------------------------------------------------------------- the administrator's side
def test_only_the_administrator_manages_support_access(admin, planner):
    assert login(admin).get("/support/").status_code == 200
    for who in (planner, F.make_user("rector"), F.make_user("dean"), F.make_user("teacher")):
        c = login(who)
        assert c.get("/support/").status_code == 403
        assert c.post("/support/grant/", {"reason": "please help me", "hours": 1}).status_code == 403
    assert Client().get("/support/").status_code == 302
    assert not SupportGrant.objects.exists()


def test_the_code_is_shown_once_and_only_its_hash_is_stored(admin):
    c = login(admin)
    r = c.post("/support/grant/", {"reason": "Generator shows an error", "hours": "4"}, follow=True)
    body = r.content.decode()
    import re
    code = re.search(r"data-support-code>([A-Z0-9-]+)<", body).group(1)
    assert re.fullmatch(r"[A-Z2-9]{4}(-[A-Z2-9]{4}){3}", code)
    g = SupportGrant.objects.get()
    assert g.code_hash == support.hash_code(code) and code not in g.code_hash and g.status == "pending"
    assert abs((g.expires_at - timezone.now()) - timedelta(hours=4)) < timedelta(minutes=1) and g.created_by == admin
    assert "data-support-code" not in c.get("/support/").content.decode()            # gone after the first view
    assert not any(code in str(v) for v in AuditLog.objects.values_list("changes", "object_repr"))
    assert AuditLog.objects.filter(action="support.grant", username=admin.username).exists()


def test_grant_validation(admin):
    c = login(admin)
    for data, message in (({"reason": "x", "hours": 4}, "Describe what"), ({"reason": "x" * 201, "hours": 4}, "Describe what"),
                          ({"reason": "valid reason", "hours": 99}, "Choose how long"), ({"reason": "valid reason", "hours": "abc"}, "Choose how long"),
                          ({"reason": "valid reason"}, "Choose how long")):
        assert message in c.post("/support/grant/", data, follow=True).content.decode()
    assert not SupportGrant.objects.exists()
    assert c.get("/support/grant/").status_code == 405


def test_without_a_signing_key_nothing_can_be_granted(admin, settings):
    settings.SUPPORT_SIGNING_KEY = ""
    assert "not configured" in login(admin).post("/support/grant/", {"reason": "valid reason", "hours": 1}, follow=True).content.decode()
    assert not SupportGrant.objects.exists()


# ---------------------------------------------------------------------------------------------------------- redeeming
def test_a_valid_token_opens_a_read_only_session_and_tells_the_administrator(grant, admin):
    g, code = grant
    c, r = enter(code)
    assert r.status_code == 302 and r["Location"] == "/" and r["Cache-Control"].startswith("no-store") and r["Referrer-Policy"] == "no-referrer"
    g.refresh_from_db()
    assert g.status == "in_use" and g.engineer == "eng.ali" and g.support_user.role == "support" and not g.support_user.has_usable_password()
    assert not g.support_user.is_staff and not g.support_user.is_superuser
    assert c.get("/", follow=True).status_code == 200
    assert AuditLog.objects.filter(action="support.session_start", changes__engineer="eng.ali").exists()
    assert Notification.objects.filter(user=admin, kind="support").exists()
    assert c.session.get_expiry_age() <= 4 * 3600


def test_the_code_works_exactly_once(grant):
    g, code = grant
    assert enter(code)[1].status_code == 302
    second, r = enter(code)
    assert r.status_code == 403 and "not valid" in r.content.decode()
    assert second.get("/timetable/").status_code == 302                                 # not signed in
    assert User.objects.filter(role="support").count() == 1


@pytest.mark.parametrize("what", ["wrong_key", "other_university", "expired", "far_future", "wrong_version", "no_code", "garbage", "empty", "tampered", "unknown_code"])
def test_every_kind_of_bad_token_is_refused_and_audited(grant, what):
    g, code = grant
    tokens = {
        "wrong_key": token_for(code, key="another-key-" + "y" * 32),
        "other_university": token_for(code, slug="some-other-university"),
        "expired": token_for(code, exp=int(time.time()) - 5),
        "far_future": token_for(code, exp=int(time.time()) + 100000),
        "wrong_version": token_for(code, version=2),
        "no_code": token_for(""),
        "garbage": "not.a.token",
        "empty": "",
        "tampered": token_for(code)[:-3] + "AAA",
        "unknown_code": token_for("AAAA-BBBB-CCCC-DDDD"),
    }
    c = Client()
    r = c.get("/support/enter/", {"token": tokens[what]})
    assert r.status_code == 403 and "not valid" in r.content.decode()
    assert not User.objects.filter(role="support").exists() and SupportGrant.objects.get().status == "pending"
    assert AuditLog.objects.filter(action="support.denied").count() == 1
    assert c.get("/").status_code == 302


def test_a_payload_swapped_under_a_valid_signature_is_refused(grant):
    """Take the signature of one token, the body of another."""
    g, code = grant
    good, evil = token_for(code), token_for(code, engineer="intruder")
    forged = evil.split(".")[0] + "." + good.split(".")[1]
    assert Client().get("/support/enter/", {"token": forged}).status_code == 403


def test_revoked_expired_and_missing_grants_cannot_be_used(admin, grant):
    g, code = grant
    support.revoke(g, admin)
    assert enter(code)[1].status_code == 403
    g2, code2 = support.create_grant(admin, reason="another one", hours=1)
    SupportGrant.objects.filter(pk=g2.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    assert enter(code2)[1].status_code == 403
    assert not User.objects.filter(role="support").exists()


def test_without_a_signing_key_no_token_is_accepted(grant, settings):
    g, code = grant
    token = token_for(code)
    settings.SUPPORT_SIGNING_KEY = ""
    assert Client().get("/support/enter/", {"token": token}).status_code == 403
    assert Client().get("/support/enter/", {"token": token_for(code, key="")}).status_code == 403


def test_enter_is_get_only(grant):
    assert Client().post("/support/enter/", {"token": token_for(grant[1])}).status_code == 405


# ---------------------------------------------------------------------------------------------------------- what the engineer can and cannot do
@pytest.fixture
def engineer(grant, world):
    c, r = enter(grant[1])
    assert r.status_code == 302
    return c


def test_the_engineer_can_look_at_everything_academic(engineer, world, planner):
    for url in ("/faculties/", "/teachers/", "/groups/", "/subjects/", "/classrooms/", "/audit-log/", "/timetable/"):
        r = engineer.get(url)
        assert r.status_code == 200, url
    assert world["faculty"].name in engineer.get("/faculties/").content.decode()
    banner = engineer.get("/faculties/").content.decode()
    assert "Platform support session" in banner and "End session" in banner


def test_the_engineer_can_change_nothing(engineer, world, planner):
    from apps.faculties.models import Faculty

    before = (Faculty.objects.count(), User.objects.count())
    attempts = [("post", "/faculties/new/"), ("post", f"/faculties/{world['faculty'].pk}/edit/"), ("post", f"/faculties/{world['faculty'].pk}/delete/"),
                ("post", "/generator/start/"), ("post", "/import/faculty/upload/"), ("post", "/support/grant/"), ("put", "/faculties/new/"),
                ("delete", f"/faculties/{world['faculty'].pk}/delete/"), ("patch", "/faculties/new/"), ("post", "/users/1/reset-password/"),
                ("post", "/logout/"), ("post", "/permissions/")]
    for method, url in attempts:
        r = getattr(engineer, method)(url, {"name": "Hacked", "reason": "valid reason", "hours": 24})
        assert r.status_code == 403, f"{method} {url} -> {r.status_code}"
    ajax = engineer.post("/faculties/new/", {"name": "x"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    assert ajax.status_code == 403 and ajax.json()["ok"] is False and "read-only" in ajax.json()["message"]
    assert (Faculty.objects.count(), User.objects.count()) == before
    assert AuditLog.objects.filter(action="support.blocked").count() >= len(attempts)


def test_the_engineer_has_no_administrative_screens(engineer, admin):
    for url in ("/users/", "/permissions/", "/support/", "/import/", "/generator/", "/settings/"):
        assert engineer.get(url).status_code == 403, url
    assert user_permissions(User.objects.get(role="support")) == set(SUPPORT_PERMISSIONS)


def test_the_administrator_cannot_widen_the_support_role(admin, engineer):
    from apps.accounts.models import RolePermission

    RolePermission.objects.create(role="support", codename="user.manage")             # a hand-edited matrix row is ignored
    assert "user.manage" not in user_permissions(User.objects.get(role="support"))
    html = login(admin).get("/permissions/").content.decode()
    assert "Platform support" not in html                                                # the role is not even editable


def test_support_users_are_invisible_in_the_user_list_and_forms(admin, engineer):
    html = login(admin).get("/users/").content.decode()
    assert "support-" not in html
    form = login(admin).get("/users/new/").content.decode()
    assert "Platform support" not in form
    # nor can an administrator create one by posting the role
    r = login(admin).post("/users/new/", {"username": "fake@x.uz", "role": "support", "first_name": "a", "last_name": "b", "is_active": "on"},
                          HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    assert not User.objects.filter(username="fake@x.uz").exists()


def test_everything_the_engineer_opens_is_in_the_audit_log(engineer, admin):
    engineer.get("/faculties/")
    engineer.get("/teachers/?q=ali")
    views = list(AuditLog.objects.filter(action="support.view").values_list("object_repr", "username"))
    assert any(v[0] == "/faculties/" for v in views)
    assert any(v[0].startswith("/teachers/?q=ali") for v in views) and all(v[1].startswith("support-") for v in views)
    assert not AuditLog.objects.filter(action="support.view", object_repr__startswith="/static/").exists()
    # and the administrator sees it on the support page
    page = login(admin).get("/support/").content.decode()
    assert "support.view" in page and "/teachers/?q=ali" in page


# ---------------------------------------------------------------------------------------------------------- ending
def test_the_engineer_can_end_the_session(grant, engineer):
    r = engineer.post("/support/end/", follow=True)
    assert "support session has ended" in r.content.decode()
    g = SupportGrant.objects.get()
    assert g.status == "ended" and not g.support_user.is_active
    assert engineer.get("/faculties/").status_code == 302
    assert enter(grant[1])[1].status_code == 403                                       # the code cannot be used again
    assert AuditLog.objects.filter(action="support.session_end").exists()


def test_the_administrator_ends_a_running_session_immediately(admin, grant, engineer):
    g, _ = grant
    assert engineer.get("/faculties/").status_code == 200
    r = login(admin).post(f"/support/grant/{g.pk}/revoke/", follow=True)
    assert "Support access ended" in r.content.decode()
    r = engineer.get("/faculties/", follow=False)
    assert r.status_code == 302 and "/login/" in r["Location"]
    assert SupportGrant.objects.get().status == "revoked" and not SupportGrant.objects.get().support_user.is_active
    assert login(admin).post(f"/support/grant/{g.pk}/revoke/", follow=True) and "already ended" in login(admin).post(f"/support/grant/{g.pk}/revoke/", follow=True).content.decode()


def test_a_session_dies_when_the_grant_expires(grant, engineer):
    g, _ = grant
    assert engineer.get("/faculties/").status_code == 200
    SupportGrant.objects.filter(pk=g.pk).update(expires_at=timezone.now() - timedelta(seconds=1))
    r = engineer.get("/faculties/")
    assert r.status_code == 302 and "/login/" in r["Location"]
    assert support.expire_stale() == 1 and not User.objects.get(role="support").is_active


def test_a_support_cookie_cannot_be_replayed_after_the_session_ended(grant, engineer):
    cookie = engineer.cookies["sessionid"].value
    engineer.post("/support/end/")
    thief = Client()
    thief.cookies["sessionid"] = cookie
    assert thief.get("/faculties/").status_code == 302


def test_a_normal_user_is_never_treated_as_support(admin, planner):
    c = login(planner)
    assert getattr(c.get("/").wsgi_request, "support_grant", None) is None
    assert "Platform support session" not in c.get("/").content.decode()
