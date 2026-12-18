"""Generic write path for CRUD screens: transaction + audit. Business rules live in each app's services/validators."""
from django.db import transaction
from django.db.models import ProtectedError

from apps.audit.services import diff, record, snapshot
from django.utils.translation import gettext as _


class UserFacingError(Exception):
    """Message safe to show to the end user."""


@transaction.atomic
def save_form(form, before=None):
    created = form.instance.pk is None
    obj = form.save()
    after = snapshot(obj)
    record("create" if created else "update", obj, changes=after if created else diff(before or {}, after))
    return obj, created


def delete_object(obj):
    label = f"{obj._meta.verbose_name} '{obj}'"
    snap, model, pk = snapshot(obj), obj._meta.label, str(obj.pk)
    try:
        with transaction.atomic():
            obj.delete()
            record("delete", None, changes=snap, model=model, object_id=pk, repr_=str(label))
    except ProtectedError as e:
        names = sorted({o._meta.verbose_name_plural for o in e.protected_objects})
        raise UserFacingError(_("Cannot delete %(label)s: it is still used by %(names)s.") % {"label": label, "names": ', '.join(names)}) from e
