from .models import PlatformAuditLog
from .utils import client_ip

_SECRET_KEYS = {"password", "secret", "token", "db_password"}


def _clean(meta):
    return {k: ("***" if k.lower() in _SECRET_KEYS else v) for k, v in (meta or {}).items()}


def record(action, *, actor=None, target="", request=None, **meta):
    ip = None
    if request is not None:
        ip = client_ip(request)
        if actor is None and getattr(request, "user", None) and request.user.is_authenticated:
            actor = request.user
    return PlatformAuditLog.objects.create(actor=actor, action=action, target=target, ip_address=ip, meta=_clean(meta))
