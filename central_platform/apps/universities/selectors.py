from django.db.models import Count, Q

from .models import UniversityRegistry


def university_stats():
    rows = UniversityRegistry.objects.values("status").annotate(n=Count("id"))
    by_status = {r["status"]: r["n"] for r in rows}
    total = sum(by_status.values())
    active = by_status.get(UniversityRegistry.Status.ACTIVE, 0)
    return {"total": total, "active": active, "inactive": total - active, "by_status": by_status}


def recent_universities(limit=5):
    return UniversityRegistry.objects.order_by("-created_at")[:limit]


def university_list(query=""):
    qs = UniversityRegistry.objects.select_related("instance")
    if query:
        qs = qs.filter(Q(full_name__icontains=query) | Q(short_name__icontains=query) | Q(code__icontains=query))
    return qs
