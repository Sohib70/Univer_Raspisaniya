from .context import current_actor, current_ip
from .models import AuditLog

SECRET_FIELDS = {"password", "token", "secret"}


def diff(old: dict, new: dict) -> dict:
    return {k: [old.get(k), v] for k, v in new.items() if old.get(k) != v and k not in SECRET_FIELDS}


def snapshot(obj, fields=None) -> dict:
    """Plain-dict view of a model instance (concrete fields only, secrets removed, values stringified)."""
    out = {}
    for f in obj._meta.concrete_fields:
        if f.name in SECRET_FIELDS or (fields and f.name not in fields):
            continue
        v = getattr(obj, f.attname)
        out[f.name] = v if isinstance(v, (int, float, bool, type(None))) else str(v)
    return out


def record(action, obj=None, *, user=None, changes=None, model="", object_id="", repr_=""):
    user = user or current_actor()
    if obj is not None:
        model = model or obj._meta.label
        object_id = object_id or str(obj.pk)
        repr_ = repr_ or str(obj)
    return AuditLog.objects.create(
        user=user, username=getattr(user, "username", "") if user else "", action=action, model=model,
        object_id=object_id, object_repr=repr_[:255], changes=changes or {}, ip_address=current_ip())
