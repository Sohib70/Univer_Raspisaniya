import logging

from django.conf import settings
from django.db import transaction

from apps.audit.services import record
from apps.universities.models import UniversityRegistry

from . import runner
from django.utils.translation import gettext as _

log = logging.getLogger(__name__)


class InstanceError(Exception):
    pass


@transaction.atomic
def suspend(university, *, request=None, reason="", by="admin"):
    if university.status != UniversityRegistry.Status.ACTIVE:
        raise InstanceError(_("Only active universities can be suspended."))
    runner.stop(university.instance)
    university.status = UniversityRegistry.Status.SUSPENDED
    university.suspended_by = by
    university.save(update_fields=["status", "suspended_by"])
    record("university.suspend", request=request, target=university.slug, by=by, **({"reason": reason} if reason else {}))


@transaction.atomic
def activate(university, *, request=None):
    if university.status != UniversityRegistry.Status.SUSPENDED:
        raise InstanceError(_("Only suspended universities can be activated."))
    runner.start(university.instance)
    university.status = UniversityRegistry.Status.ACTIVE
    university.suspended_by = ""
    university.save(update_fields=["status", "suspended_by"])
    record("university.activate", request=request, target=university.slug)


def reconcile_running(instance):
    """Make the registry truthful. If the web process / container died, mark the instance stopped (and do not leave an
    orphaned worker behind); a dead worker next to a live web process is reported by the health check and restarted there."""
    if instance.state == instance.State.RUNNING and not runner.web_alive(instance):
        runner.stop(instance)


def ensure_worker(instance):
    """Restart a Celery worker that died while the web process is still up. Returns True when it had to be restarted."""
    if (settings.AUTO_RESTART_WORKER and instance.state == instance.State.RUNNING and runner.web_alive(instance)
            and not runner.worker_alive(instance)):
        runner.start_worker(instance)
        record("instance.worker_restarted", target=instance.university.slug)
        return True
    return False
