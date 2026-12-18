"""Support access: the university's administrator lets the platform's technical support look at THIS university for a limited time.

Flow
1. The administrator creates a grant (reason + 1 / 4 / 24 hours) and receives a one-time **code**; only its hash is stored.
2. The administrator gives the code to the support engineer (phone, chat...). Nothing else about the university leaves it.
3. The engineer enters the code in the central platform. Central signs a short-lived token (HMAC-SHA256, key = this instance's own
   ``SUPPORT_SIGNING_KEY``, which only central and this instance know) and sends the engineer's browser here: ``/support/enter/?token=``.
4. Here the token is verified (signature, university, expiry), the code must match an unused, unrevoked, unexpired grant; the grant is consumed
   and the engineer is signed in as a temporary **read-only** user that lives until the grant expires. The middleware refuses every unsafe HTTP
   method for that user and writes everything they open to this university's audit log. The administrator can end the session at any moment.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model, login
from django.db import transaction
from django.utils import timezone
from django.utils.formats import date_format

from apps.audit.services import record

from .models import SupportGrant, User
from django.utils.translation import gettext as _

DURATIONS = {1: "1 hour", 4: "4 hours", 24: "24 hours"}
TOKEN_TTL_SECONDS = 120
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"          # no 0/O/1/I: read aloud over the phone
SESSION_KEY = "support_grant"


class SupportError(Exception):
    """Message safe to show to the administrator."""


class InvalidToken(Exception):
    """The reason is for the audit log only - the visitor is told nothing but "not valid"."""


def _norm(code: str) -> str:
    return "".join(ch for ch in (code or "").upper() if ch.isalnum())


def hash_code(code: str) -> str:
    return hashlib.sha256(_norm(code).encode()).hexdigest()


def new_code() -> str:
    raw = "".join(secrets.choice(ALPHABET) for _ in range(16))
    return "-".join(raw[i:i + 4] for i in range(0, 16, 4))


# ------------------------------------------------------------------------------------------------ the administrator's side
@transaction.atomic
def create_grant(admin, *, reason, hours) -> tuple[SupportGrant, str]:
    """Returns (grant, code). The code exists in plain text only in this return value."""
    reason = (reason or "").strip()
    if not 5 <= len(reason) <= 200:
        raise SupportError(_("Describe what you need help with (5 to 200 characters)."))
    if int(hours) not in DURATIONS:
        raise SupportError(_("Choose how long support may look: 1, 4 or 24 hours."))
    if not settings.SUPPORT_SIGNING_KEY:
        raise SupportError(_("Support access is not configured for this university (no signing key)."))
    code = new_code()
    grant = SupportGrant.objects.create(created_by=admin, reason=reason, code_hash=hash_code(code),
                                        expires_at=timezone.now() + timedelta(hours=int(hours)))
    record("support.grant", grant, user=admin, repr_=f"Support access for {DURATIONS[int(hours)]}", changes={"reason": reason, "hours": int(hours)})
    return grant, code


def _deactivate(grant):
    if grant.support_user_id:
        User.objects.filter(pk=grant.support_user_id).update(is_active=False)


@transaction.atomic
def revoke(grant, admin):
    """The administrator ends access NOW (also a running session)."""
    if not grant.is_live:
        raise SupportError(_("This access has already ended."))
    grant.revoked_at = timezone.now()
    grant.save(update_fields=["revoked_at"])
    _deactivate(grant)
    record("support.revoke", grant, user=admin, repr_="Support access revoked", changes={"engineer": grant.engineer})
    return grant


# ------------------------------------------------------------------------------------------------ the token (shared format with central)
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign_token(key: str, payload: dict) -> str:
    """Used by central (its own copy of this format) and by the tests."""
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = hmac.new(key.encode(), body.encode(), hashlib.sha256).digest()
    return f"{body}.{_b64(sig)}"


def verify_token(token: str, *, now: float | None = None) -> dict:
    key = settings.SUPPORT_SIGNING_KEY
    if not key:
        raise InvalidToken("support access is not configured")
    try:
        body, sig = token.split(".", 1)
        expected = hmac.new(key.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _unb64(sig)):
            raise InvalidToken("bad signature")
        payload = json.loads(_unb64(body))
    except InvalidToken:
        raise
    except Exception as exc:  # noqa: BLE001 - malformed in any way
        raise InvalidToken("malformed token") from exc
    now = time.time() if now is None else now
    if not isinstance(payload, dict) or payload.get("v") != 1:
        raise InvalidToken("unknown token version")
    if payload.get("u") != settings.UNIVERSITY_SLUG:
        raise InvalidToken("token is for another university")
    if not isinstance(payload.get("exp"), (int, float)) or payload["exp"] < now or payload["exp"] - now > TOKEN_TTL_SECONDS * 2:
        raise InvalidToken("token expired")
    if not payload.get("code") or not payload.get("eng"):
        raise InvalidToken("incomplete token")
    return payload


# ------------------------------------------------------------------------------------------------ the engineer's side
@transaction.atomic
def redeem(request, token: str) -> SupportGrant:
    """Verify the token, consume the grant, sign the engineer in as the temporary read-only user. Raises ``InvalidToken``."""
    payload = verify_token(token)
    try:
        grant = SupportGrant.objects.select_for_update().get(code_hash=hash_code(payload["code"]))
    except SupportGrant.DoesNotExist as exc:
        raise InvalidToken("no such grant") from exc
    if grant.revoked_at:
        raise InvalidToken("grant revoked")
    if grant.redeemed_at:
        raise InvalidToken("grant already used")
    if grant.expires_at <= timezone.now():
        raise InvalidToken("grant expired")
    engineer = str(payload["eng"])[:100]
    user = get_user_model().objects.create(username=f"support-{grant.pk}", role=User.Role.SUPPORT, first_name="Platform", last_name=f"support ({engineer})"[:150],
                                           is_active=True, is_staff=False, is_superuser=False)
    user.set_unusable_password()
    user.save(update_fields=["password"])
    grant.redeemed_at, grant.engineer, grant.support_user = timezone.now(), engineer, user
    grant.save(update_fields=["redeemed_at", "engineer", "support_user"])
    login(request, user, backend="django.contrib.auth.backends.ModelBackend")
    request.session[SESSION_KEY] = grant.pk
    request.session.set_expiry(max(60, int((grant.expires_at - timezone.now()).total_seconds())))
    record("support.session_start", grant, user=user, repr_=f"Support session of {engineer}", changes={"engineer": engineer, "reason": grant.reason,
                                                                                                    "expires_at": grant.expires_at.isoformat()})
    _tell_the_administrator(grant, engineer)
    return grant


def _tell_the_administrator(grant, engineer):
    try:
        from apps.notifications.services import notify

        if grant.created_by_id and grant.created_by.is_active:
            notify([grant.created_by], "support", lambda: _("Platform support has opened a session"),
                   lambda: _("%(engineer)s is looking at your university (read-only) until %(until)s. You can end it at any time.") % {
                       "engineer": engineer, "until": date_format(timezone.localtime(grant.expires_at), "j M, H:i")},
                   url="/support/", email=True)
    except Exception:  # noqa: BLE001 - a notification problem must never block the session or leak into it
        pass


def active_grant(request) -> SupportGrant | None:
    """The live grant behind this request's support session, else None (the caller signs the session out)."""
    gid = request.session.get(SESSION_KEY)
    if not gid:
        return None
    grant = SupportGrant.objects.filter(pk=gid, support_user_id=request.user.pk).first()
    return grant if grant is not None and grant.is_live else None


def end_session(grant, *, by="engineer"):
    grant.ended_at = timezone.now()
    grant.save(update_fields=["ended_at"])
    _deactivate(grant)
    record("support.session_end", grant, user=grant.support_user, repr_="Support session ended", changes={"by": by})


def expire_stale():
    """Housekeeping (nightly): deactivate the temporary users of grants that ran out, and forget grants nobody used."""
    now = timezone.now()
    n = 0
    for grant in SupportGrant.objects.filter(redeemed_at__isnull=False, support_user__is_active=True).filter(expires_at__lte=now):
        _deactivate(grant)
        n += 1
    return n
