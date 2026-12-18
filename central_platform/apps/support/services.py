"""Opening a support session in ONE university - only possible with the one-time code its own administrator created.

Central never reads a university's data. It only proves WHO is asking: it signs a short-lived token with that instance's own support key
(HMAC-SHA256; only central and that instance know it) and sends the engineer's browser to the instance, which checks the signature, the code and the
grant the administrator made. The token format is shared with ``university_instance/apps/accounts/support.py``.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlencode

from django.db import transaction

from apps.audit.services import record
from apps.instance_manager import routing
from apps.universities.models import UniversityRegistry

from .models import SupportSession
from django.utils.translation import gettext as _

TOKEN_TTL_SECONDS = 90


class SupportError(Exception):
    """Message safe to show to the platform admin."""


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def sign_token(key: str, payload: dict) -> str:
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    return f"{body}.{_b64(hmac.new(key.encode(), body.encode(), hashlib.sha256).digest())}"


def normalise_code(raw: str) -> str:
    code = "".join(ch for ch in (raw or "").upper() if ch.isalnum())
    if len(code) != 16:
        raise SupportError(_("That is not an access code. It has 16 letters and digits, like ABCD-EFGH-JKLM-NPQR."))
    return "-".join(code[i:i + 4] for i in range(0, 16, 4))


def build_url(instance, *, code: str, engineer: str, now: float | None = None) -> str:
    now = time.time() if now is None else now
    key = instance.support_key
    if not key:
        raise SupportError(_("Support access is not set up for this university (it has no signing key)."))
    payload = {"v": 1, "u": instance.university.slug, "code": code, "eng": engineer, "iat": int(now), "exp": int(now) + TOKEN_TTL_SECONDS,
               "n": secrets.token_urlsafe(8)}
    return f"{routing.public_url(instance)}/support/enter/?{urlencode({'token': sign_token(key, payload)})}"


@transaction.atomic
def open_session(university: UniversityRegistry, admin, *, code: str, reason: str, request=None) -> str:
    """Validate, record and return the URL the engineer's browser must be sent to."""
    reason = (reason or "").strip()
    if not 5 <= len(reason) <= 200:
        raise SupportError(_("Write why you are entering (5 to 200 characters). It is kept in the platform audit log."))
    inst = getattr(university, "instance", None)
    if inst is None:
        raise SupportError(_("This university has no instance yet."))
    if university.status not in (UniversityRegistry.Status.ACTIVE, UniversityRegistry.Status.SUSPENDED):
        raise SupportError(_("Only active or suspended universities can be entered."))
    if inst.state != inst.State.RUNNING:
        raise SupportError(_("The university is stopped, so there is nothing to look at. Activate it first, or ask the administrator."))
    code = normalise_code(code)
    url = build_url(inst, code=code, engineer=admin.username)
    ip = request.META.get("REMOTE_ADDR") if request is not None else None
    SupportSession.objects.create(university=university, admin=admin, admin_username=admin.username, reason=reason, ip_address=ip)
    record("support.open", actor=admin, request=request, target=university.slug, reason=reason)      # never the code
    return url
