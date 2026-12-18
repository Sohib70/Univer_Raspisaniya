"""Timetable export endpoint: ``/timetable/export/<pdf|xlsx>/`` with the query string of the timetable screen (+ ``all=1``).

Same permissions as the screen (``schedule.view_all`` / ``schedule.view_own``); the data comes from the screen's own context
builder, so scope, draft invisibility and allowed modes are applied exactly as there. Every download is audited. A problem the
person can fix (nothing matches, choose a group first) is a plain 422 page with the reason, not a broken file.
"""
from __future__ import annotations

import logging

from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET

from apps.audit.services import record
from apps.core.decorators import permission_required
from apps.core.services import UserFacingError

from . import pdf, services, xlsx
from django.utils.translation import gettext as _

log = logging.getLogger(__name__)
VIEW_PERMS = ("schedule.view_all", "schedule.view_own")
CONTENT_TYPE = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
RENDERERS = {"pdf": pdf.render, "xlsx": xlsx.render}


@permission_required(*VIEW_PERMS)
@require_GET
def timetable_export(request, fmt):
    if fmt not in services.FORMATS:
        raise Http404(_("Unknown export format."))
    everything = request.GET.get("all") == "1"
    try:
        doc = services.build_document(request, everything=everything)
        data = RENDERERS[fmt](doc)
    except UserFacingError as exc:
        return render(request, "exports/refused.html", {"title": _("Nothing to export"), "message": str(exc)}, status=422)
    except Exception:  # noqa: BLE001 - never a stack trace in the person's browser; the details are in the server log
        log.exception("timetable export (%s) failed", fmt)
        return render(request, "exports/refused.html", {"title": _("Export failed"), "message": _("The file could not be created. Try again, or narrow the selection.")}, status=500)
    record("timetable.export", None, user=request.user, model="scheduling.ScheduleVersion", object_id=str(doc.version_id),
           repr_=f"Timetable export ({fmt}): {doc.title}",
           changes={"format": fmt, "mode": doc.mode, "sections": len(doc.sections), "lessons": doc.total_lessons, "all": everything,
                    "filters": doc.filters, "published": doc.published})
    resp = HttpResponse(data, content_type=CONTENT_TYPE[fmt])
    resp["Content-Disposition"] = f'attachment; filename="{services.safe_filename(doc, fmt)}"'
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "private, no-store"
    return resp
