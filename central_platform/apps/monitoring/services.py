import hashlib
import hmac
import json
import shutil
import time
import urllib.request

import psutil
from django.conf import settings

from apps.instance_manager.models import InstanceRegistry
from apps.instance_manager import runner
from apps.instance_manager.services import ensure_worker, reconcile_running
from apps.provisioning import db

from .models import InstanceHealth


def system_metrics():
    vm = psutil.virtual_memory()
    du = shutil.disk_usage(settings.INSTANCES_ROOT if settings.INSTANCES_ROOT.exists() else "/")
    load = psutil.getloadavg()
    return {
        "cpu_percent": psutil.cpu_percent(interval=0.2),
        "cpu_count": psutil.cpu_count(),
        "load_1m": round(load[0], 2),
        "ram_percent": vm.percent, "ram_used_gb": round(vm.used / 2**30, 1), "ram_total_gb": round(vm.total / 2**30, 1),
        "disk_percent": round(du.used / du.total * 100, 1), "disk_free_gb": round(du.free / 2**30, 1),
        "disk_total_gb": round(du.total / 2**30, 1),
    }


def stats_signature(key, slug, ts):
    return hmac.new(key.encode(), f"stats:{slug}:{ts}".encode(), hashlib.sha256).hexdigest()


def fetch_stats(instance: InstanceRegistry):
    """Aggregate counts of one instance (``/internal/stats/``, signed with its own key), or None."""
    key = instance.support_key
    if not key:
        return None
    ts = int(time.time())
    req = urllib.request.Request(f"{runner.base_url(instance)}/internal/stats/", headers={
        "Host": instance.subdomain, "X-Stats-Time": str(ts), "X-Stats-Signature": stats_signature(key, instance.university.slug, ts)})
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return json.load(r) if r.status == 200 else None
    except Exception:  # noqa: BLE001 - statistics are optional: an old version of the application may not offer them
        return None


def check_instance(instance: InstanceRegistry) -> InstanceHealth:
    reconcile_running(instance)
    h = InstanceHealth(instance=instance)
    if instance.state != InstanceRegistry.State.RUNNING:
        h.detail = "instance is stopped"
    else:
        restarted = ensure_worker(instance)
        h.worker_ok = runner.worker_alive(instance)
        if restarted:
            h.detail = "worker was down and has been restarted"
        elif not h.worker_ok:
            h.detail = "worker is down"
        req = urllib.request.Request(f"{runner.base_url(instance)}/health/", headers={"Host": instance.subdomain})
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=3) as r:
                body = json.load(r)
                h.http_ok = r.status == 200
                h.db_ok = body.get("database") == "ok"
                h.response_ms = int((time.monotonic() - t0) * 1000)
            stats = fetch_stats(instance) if h.http_ok and h.db_ok else None
            if stats:
                users = stats.get("users") or {}
                h.users_total, h.users_signed_in_30d = users.get("total"), users.get("signed_in_30d")
                h.teachers, h.students, h.groups = stats.get("teachers"), stats.get("students"), stats.get("groups")
                h.published_timetable = stats.get("published_timetable")
        except Exception as exc:  # noqa: BLE001
            h.detail = (h.detail + f" {type(exc).__name__}").strip()[:300]
    try:
        h.db_size_bytes = db.database_size(instance.db_name)
    except Exception:  # noqa: BLE001
        h.detail = (h.detail + " db-size-unavailable").strip()
    h.save()
    return h


def check_all():
    return [check_instance(i) for i in InstanceRegistry.objects.select_related("university")]


def prune_health():
    """Retention: one check every 5 minutes per instance would grow without limit. Always keeps the newest row of every instance."""
    from datetime import timedelta

    from django.db.models import Max
    from django.utils import timezone

    keep = list(InstanceHealth.objects.values("instance").annotate(last=Max("id")).values_list("last", flat=True))
    cutoff = timezone.now() - timedelta(days=settings.HEALTH_RETENTION_DAYS)
    deleted, __ = InstanceHealth.objects.filter(checked_at__lt=cutoff).exclude(pk__in=keep).delete()
    return deleted
