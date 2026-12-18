from celery import shared_task

from .models import CodeRelease, UpgradeRecord
from . import releases


@shared_task(name="instances.upgrade")
def run_upgrade(upgrade_id, release_id):
    rec = UpgradeRecord.objects.select_related("started_by").get(pk=upgrade_id)
    if rec.status != UpgradeRecord.Status.RUNNING:
        return rec.status                          # redelivered after it finished
    return releases.execute_upgrade(rec, CodeRelease.objects.get(pk=release_id)).status


@shared_task(name="instances.rollback")
def run_rollback(rollback_id, upgrade_id):
    rec = UpgradeRecord.objects.select_related("started_by").get(pk=rollback_id)
    if rec.status != UpgradeRecord.Status.RUNNING:
        return rec.status
    return releases.execute_rollback(rec, UpgradeRecord.objects.select_related("backup").get(pk=upgrade_id)).status
