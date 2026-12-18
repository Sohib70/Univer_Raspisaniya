"""Technical support access, central side. The decisive test at the end runs the WHOLE chain against a REAL provisioned instance:
the university administrator's code -> central's signed link -> the instance's own verification -> a read-only session."""
import base64
import hashlib
import hmac
import json
import re
import time
from urllib.parse import parse_qs, urlparse

import pytest

from apps.audit.models import PlatformAuditLog
from apps.instance_manager import runner
from apps.support import services
from apps.support.models import SupportSession

from .helpers import InstanceHTTP, provision
from .test_subscriptions import make_uni

pytestmark = pytest.mark.django_db
CODE = "ABCD-EFGH-JKLM-NPQR"


def with_key(uni, key="k" * 40):
    inst = uni.instance
    inst.set_support_key(key)
    inst.save()
    return inst


def unpack(url):
    token = parse_qs(urlparse(url).query)["token"][0]
    body, sig = token.split(".")
    payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
    return token, body, sig, payload


# ---------------------------------------------------------------------------------------------------------- unit
def test_the_token_is_signed_with_the_universitys_own_key_and_expires_quickly(platform_admin):
    uni = make_uni(30)
    inst = with_key(uni, "the-key-of-this-university-" + "x" * 20)
    url = services.open_session(uni, platform_admin, code="abcd efgh jklm npqr", reason="Ticket 1: generator error")
    assert url.startswith(f"http://{inst.subdomain}/support/enter/?token=")
    token, body, sig, payload = unpack(url)
    expected = base64.urlsafe_b64encode(hmac.new(inst.support_key.encode(), body.encode(), hashlib.sha256).digest()).rstrip(b"=").decode()
    assert sig == expected
    assert payload["u"] == uni.slug and payload["code"] == CODE
    assert payload["eng"] == "root" and payload["v"] == 1 and 0 < payload["exp"] - payload["iat"] <= 90
    other = with_key(make_uni(30), "a-different-key-" + "y" * 30)
    assert services.sign_token(other.support_key, payload).split(".")[1] != sig          # another university's key signs differently


def test_every_link_is_unique(platform_admin):
    uni = make_uni(30)
    with_key(uni)
    a = unpack(services.open_session(uni, platform_admin, code=CODE, reason="first reason"))[3]["n"]
    b = unpack(services.open_session(uni, platform_admin, code=CODE, reason="second reason"))[3]["n"]
    assert a != b


def test_the_code_is_never_stored_or_logged(platform_admin):
    uni = make_uni(30)
    with_key(uni)
    services.open_session(uni, platform_admin, code=CODE, reason="Ticket 7: error 500")
    s = SupportSession.objects.get()
    assert (s.university, s.admin, s.admin_username, s.reason) == (uni, platform_admin, "root", "Ticket 7: error 500")
    dumped = " ".join(str(v) for v in list(SupportSession.objects.values()) + list(PlatformAuditLog.objects.values()))
    assert "ABCD" not in dumped and "NPQR" not in dumped
    log = PlatformAuditLog.objects.get(action="support.open")
    assert log.actor == platform_admin and log.target == uni.slug and log.meta["reason"] == "Ticket 7: error 500"


@pytest.mark.parametrize("code", ["", "abc", "ABCD-EFGH-JKLM", "ABCD-EFGH-JKLM-NPQR-XXXX", "!!!!-!!!!-!!!!-!!!!"])
def test_bad_codes_are_refused_before_anything_is_recorded(platform_admin, code):
    uni = make_uni(30)
    with_key(uni)
    with pytest.raises(services.SupportError, match="not an access code"):
        services.open_session(uni, platform_admin, code=code, reason="valid reason")
    assert not SupportSession.objects.exists() and not PlatformAuditLog.objects.filter(action="support.open").exists()


def test_refusals(platform_admin):
    uni = make_uni(30)
    with pytest.raises(services.SupportError, match="no signing key"):
        services.open_session(uni, platform_admin, code=CODE, reason="valid reason")
    with_key(uni)
    for reason in ("", "abc", "x" * 201):
        with pytest.raises(services.SupportError, match="why you are entering"):
            services.open_session(uni, platform_admin, code=CODE, reason=reason)
    uni.instance.state = "stopped"
    uni.instance.save()
    with pytest.raises(services.SupportError, match="stopped"):
        services.open_session(uni, platform_admin, code=CODE, reason="valid reason")
    uni.instance.state = "running"
    uni.instance.save()
    uni.status = "failed"
    uni.save()
    with pytest.raises(services.SupportError, match="active or suspended"):
        services.open_session(uni, platform_admin, code=CODE, reason="valid reason")
    nothing = make_uni(30, instance=False)
    with pytest.raises(services.SupportError, match="no instance"):
        services.open_session(nothing, platform_admin, code=CODE, reason="valid reason")
    assert not SupportSession.objects.exists()


# ---------------------------------------------------------------------------------------------------------- pages
def test_pages_need_a_platform_admin(client):
    uni = make_uni(30)
    assert client.get(f"/universities/{uni.slug}/support/")["Location"].startswith("/login/")
    r = client.post(f"/universities/{uni.slug}/support/open/", {"code": CODE, "reason": "valid reason"})
    assert r.status_code == 302 and "/login/" in r["Location"] and not SupportSession.objects.exists()


def test_opening_redirects_to_the_university_and_never_leaks_the_link(admin_client):
    uni = make_uni(30)
    inst = with_key(uni)
    secret = "WXYZ-2345-6789-KMNP"
    r = admin_client.post(f"/universities/{uni.slug}/support/open/", {"code": secret, "reason": "Ticket 9: wrong room"})
    assert r.status_code == 302 and r["Location"].startswith(f"http://{inst.subdomain}/support/enter/?token=")
    assert r["Referrer-Policy"] == "no-referrer" and "no-store" in r["Cache-Control"]
    page = admin_client.get(f"/universities/{uni.slug}/support/")
    assert "no-store" in page["Cache-Control"] and "Ticket 9: wrong room" in page.content.decode() and "WXYZ" not in page.content.decode()


def test_the_form_reports_problems_and_get_is_not_allowed(admin_client):
    uni = make_uni(30)
    with_key(uni)
    r = admin_client.post(f"/universities/{uni.slug}/support/open/", {"code": "nope", "reason": "valid reason"}, follow=True)
    assert "not an access code" in r.content.decode() and not SupportSession.objects.exists()
    assert admin_client.get(f"/universities/{uni.slug}/support/open/").status_code == 405
    assert admin_client.get("/universities/nope/support/").status_code == 404


def test_university_detail_links_to_support(admin_client):
    uni = make_uni(30)
    assert f"/universities/{uni.slug}/support/" in admin_client.get(f"/universities/{uni.slug}/").content.decode()


# ---------------------------------------------------------------------------------------------------------- the whole chain, for real
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("e2e_cleanup")
def test_a_real_instance_accepts_centrals_link_only_with_the_administrators_code(admin_client):
    uni, job = provision(language="en")                 # the assertions below read the English refusal page
    assert job.status == "succeeded", job.last_error
    inst = uni.instance
    http = InstanceHTTP(inst.port, inst.subdomain)

    def instance_shell(code):
        proc = runner.run_manage(inst, "shell", "-c", code)
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip().splitlines()[-1] if proc.stdout.strip() else ""

    # 1. the university administrator creates the grant INSIDE the instance and reads out the code
    code = instance_shell(
        "from django.contrib.auth import get_user_model; from apps.accounts import support\n"
        "admin = get_user_model().objects.get(role='university_admin')\n"
        "print(support.create_grant(admin, reason='Generator problem', hours=1)[1])")
    assert re.fullmatch(r"[A-Z2-9]{4}(-[A-Z2-9]{4}){3}", code)

    # 2. without the administrator's code central cannot get anybody in, even with a perfectly signed link
    wrong = services.build_url(inst, code="AAAA-BBBB-CCCC-DDDD", engineer="intruder")
    path = wrong.split(inst.subdomain, 1)[1]
    status, _, body = http.request("GET", path)
    assert status == 403 and "not valid" in body

    # 3. a link signed with ANY other key is worthless
    forged = services.sign_token("not-the-key-" + "z" * 30, {"v": 1, "u": uni.slug, "code": code, "eng": "intruder", "iat": int(time.time()), "exp": int(time.time()) + 60, "n": "x"})
    assert http.request("GET", f"/support/enter/?token={forged}")[0] == 403

    # 4. the engineer enters through central, as the real flow does
    r = admin_client.post(f"/universities/{uni.slug}/support/open/", {"code": code.lower(), "reason": "Ticket 1042"})
    assert r.status_code == 302
    link = r["Location"].split(inst.subdomain, 1)[1]
    status, location, _ = http.request("GET", link)
    assert status == 302 and location in ("/", f"http://{inst.subdomain}/")

    # 5. a read-only session: can look, cannot change; the banner says so
    status, _, body = http.request("GET", "/faculties/")
    assert status == 200 and "Platform support session" in body
    status, _, body = http.request("POST", "/faculties/new/", "name=Hacked", {"Content-Type": "application/x-www-form-urlencoded"})
    assert status in (403, 302) and "Hacked" not in http.request("GET", "/faculties/")[2]

    # 6. the link works once: replaying it gets nobody in
    assert InstanceHTTP(inst.port, inst.subdomain).request("GET", link)[0] == 403

    # 7. everything is on record in the university's own audit log
    out = instance_shell(
        "from apps.audit.models import AuditLog\n"
        "print(','.join(sorted(set(AuditLog.objects.filter(action__startswith='support.').values_list('action', flat=True)))))")
    assert {"support.grant", "support.session_start", "support.view", "support.denied"} <= set(out.split(","))
    assert PlatformAuditLog.objects.filter(action="support.open", target=uni.slug).count() == 1
