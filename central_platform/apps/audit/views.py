"""Read-only screen of the platform audit log: filter by text, action, person and date; paged. There is no way to edit or delete from here."""
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import render
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET

from .models import PlatformAuditLog

PER_PAGE = 30


def filtered(params):
    qs = PlatformAuditLog.objects.select_related("actor")
    errors = []
    q = (params.get("q") or "").strip()
    if q:
        qs = qs.filter(Q(action__icontains=q) | Q(target__icontains=q) | Q(actor__username__icontains=q) | Q(ip_address__startswith=q))
    if params.get("action"):
        qs = qs.filter(action=params["action"])
    for key, lookup in (("from", "created_at__date__gte"), ("to", "created_at__date__lte")):
        raw = (params.get(key) or "").strip()
        if raw:
            try:
                day = parse_date(raw) if len(raw) == 10 else None
            except ValueError:                                      # well-formed but impossible, e.g. 2026-13-45
                day = None
            if day is None:
                errors.append(f"'{raw}' is not a date (use YYYY-MM-DD); that filter was ignored.")
            else:
                qs = qs.filter(**{lookup: day})
    return qs, errors


@login_required
@require_GET
def audit_list(request):
    qs, errors = filtered(request.GET)
    page = Paginator(qs, PER_PAGE).get_page(request.GET.get("page"))
    keep = request.GET.copy()
    keep.pop("page", None)
    return render(request, "central/audit_list.html", {
        "page": page, "errors": errors, "q": request.GET.get("q", ""), "action": request.GET.get("action", ""), "date_from": request.GET.get("from", ""),
        "date_to": request.GET.get("to", ""), "actions": PlatformAuditLog.objects.order_by().values_list("action", flat=True).distinct().order_by("action"),
        "querystring": keep.urlencode()})


@login_required
@require_GET
def audit_csv(request):
    """The same filter as a CSV download (capped), for the people who have to hand it to an auditor."""
    import csv

    qs, __ = filtered(request.GET)
    resp = HttpResponse(content_type="text/csv; charset=utf-8")
    resp["Content-Disposition"] = 'attachment; filename="platform-audit-log.csv"'
    resp["X-Content-Type-Options"] = "nosniff"
    w = csv.writer(resp)
    w.writerow(["time", "actor", "action", "target", "ip", "details"])
    for row in qs[:10000]:
        cells = [f"{row.created_at:%Y-%m-%d %H:%M:%S}", row.actor.username if row.actor else "", row.action, row.target, row.ip_address or "", str(row.meta)]
        w.writerow(["'" + c if c[:1] in ("=", "+", "-", "@", "\t", "\r") else c for c in cells])          # spreadsheet formula injection
    return resp
