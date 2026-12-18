from datetime import timedelta

from django.conf import settings
from django.db.models import OuterRef, Subquery
from django.urls import reverse
from django.utils.translation import gettext as _
from django.utils import timezone

from apps.instance_manager.models import InstanceRegistry

from .models import InstanceHealth

COUNT_FIELDS = ("users_total", "users_signed_in_30d", "teachers", "students", "groups")


def instances_with_latest_health():
    latest = InstanceHealth.objects.filter(instance=OuterRef("pk")).order_by("-checked_at")
    annotations = {f"h_{name}": Subquery(latest.values(name)[:1]) for name in ("http_ok", "db_ok", "worker_ok", "response_ms", "db_size_bytes", "checked_at", *COUNT_FIELDS)}
    annotations["h_size"] = annotations.pop("h_db_size_bytes")
    annotations["h_ms"] = annotations.pop("h_response_ms")
    annotations["h_http"] = annotations.pop("h_http_ok")
    annotations["h_db"] = annotations.pop("h_db_ok")
    annotations["h_at"] = annotations.pop("h_checked_at")
    annotations["h_worker"] = annotations.pop("h_worker_ok")
    return InstanceRegistry.objects.select_related("university").annotate(**annotations)


def usage_totals():
    """Sum of what every instance last reported about itself. ``reporting`` = how many instances have reported at all."""
    totals = {name: 0 for name in COUNT_FIELDS}
    reporting = 0
    for inst in instances_with_latest_health():
        if inst.h_users_total is None:
            continue
        reporting += 1
        for name in COUNT_FIELDS:
            totals[name] += getattr(inst, f"h_{name}") or 0
    return {**totals, "reporting": reporting}


def attention():
    """What a platform administrator should look at first: [{tone, text, url}], most urgent first."""
    from apps.backups.models import BackupRecord
    from apps.instance_manager.models import UpgradeRecord
    from apps.provisioning.models import ProvisioningJob
    from apps.subscriptions import services as subscriptions
    from apps.universities.models import UniversityRegistry

    items = []
    now = timezone.now()
    for job in ProvisioningJob.objects.filter(status="failed").select_related("university")[:5]:
        items.append({"tone": "danger", "text": _("%(university)s: provisioning failed at %(step)s") % {"university": job.university.short_name, "step": job.current_step},
                      "url": reverse("university_detail", args=[job.university.slug])})
    parts = {"web": _("web"), "database": _("database"), "worker": _("worker")}
    for inst in instances_with_latest_health():
        if inst.state != "running" or inst.university.status != UniversityRegistry.Status.ACTIVE or inst.h_at is None:
            continue
        problems = [parts[n] for n, ok in (("web", inst.h_http), ("database", inst.h_db), ("worker", inst.h_worker)) if not ok]
        if problems:
            items.append({"tone": "danger", "text": _("%(university)s is unhealthy: %(parts)s down") % {"university": inst.university.short_name, "parts": ", ".join(problems)},
                          "url": reverse("university_detail", args=[inst.university.slug])})
    for up in UpgradeRecord.objects.filter(status__in=["failed", "rolled_back"], started_at__gte=now - timedelta(days=3)).select_related("instance__university")[:5]:
        values = {"university": up.instance.university.short_name, "version": up.to_version}
        if up.kind == "rollback":
            text = _("%(university)s: rollback to %(version)s failed") % values if up.status == "failed" else _("%(university)s: rollback to %(version)s was rolled back") % values
        else:
            text = _("%(university)s: upgrade to %(version)s failed") % values if up.status == "failed" else _("%(university)s: upgrade to %(version)s was rolled back") % values
        items.append({"tone": "danger" if up.status == "failed" else "warning", "text": text,
                      "url": reverse("version_page", args=[up.instance.university.slug])})
    for b in BackupRecord.objects.filter(status="failed", created_at__gte=now - timedelta(days=2)).select_related("university")[:5]:
        items.append({"tone": "warning", "text": _("%(university)s: a %(kind)s backup failed") % {"university": b.university.short_name, "kind": b.get_kind_display().lower()},
                      "url": reverse("backup_list", args=[b.university.slug])})
    stale = now - timedelta(days=settings.BACKUP_STALE_DAYS)
    for uni in UniversityRegistry.objects.filter(status="active", instance__isnull=False):
        last = BackupRecord.objects.filter(university=uni, status="succeeded").order_by("-created_at").values_list("created_at", flat=True).first()
        if last is None or last < stale:
            items.append({"tone": "warning", "text": _("%(university)s: no successful backup in the last %(days)s days") % {"university": uni.short_name, "days": settings.BACKUP_STALE_DAYS},
                          "url": reverse("backup_list", args=[uni.slug])})
    for row in subscriptions.expiring():
        text = _("%(university)s: subscription - %(state)s") % {"university": row["university"].short_name, "state": str(row["label"]).lower()}
        if row["days_left"] is not None and row["days_left"] >= 0:
            text += " " + _("(%(days)s days left)") % {"days": row["days_left"]}
        items.append({"tone": row["tone"], "text": text, "url": reverse("university_detail", args=[row["university"].slug])})
    order = {"danger": 0, "warning": 1}
    return sorted(items, key=lambda i: order.get(i["tone"], 2))
