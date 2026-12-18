"""Excel import screens: entity cards, upload, validation preview, confirm, history, template and error-report downloads.

Rules every endpoint follows
* ``import.run`` for the whole section; each entity additionally needs its own manage permission (``services.get_spec_for`` /
  ``get_job`` raise 403 / 404 - a job of someone else is a plain 404 except for the University Admin);
* the file is checked and stored by ``services.start_job``; the views only translate HTTP <-> services;
* AJAX endpoints answer ``{"ok", "message"}`` (+ ``redirect``), the contract of ``static/js/app.js``; downloads are plain GETs with
  ``nosniff`` and an attachment disposition.
"""
from __future__ import annotations

import logging

from django.core.exceptions import PermissionDenied
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.core.decorators import permission_required
from apps.core.services import UserFacingError

from . import parsers, services
from .models import ImportJob
from django.utils.translation import gettext as _, ngettext

log = logging.getLogger(__name__)
PERM = "import.run"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
STATUS_TONE = {ImportJob.Status.VALIDATED: "cyan", ImportJob.Status.IMPORTED: "green", ImportJob.Status.FAILED: "red"}


def _json(message, status=409, **extra):
    return JsonResponse({"ok": False, "message": message, **extra}, status=status)


def _download(data, filename):
    resp = HttpResponse(data, content_type=XLSX)
    resp["Content-Disposition"] = f'attachment; filename="{filename}"'
    resp["X-Content-Type-Options"] = "nosniff"
    resp["Cache-Control"] = "no-store"
    return resp


def _ajax_guard(fn):
    """Turn the service layer's refusals into the JSON the JS layer shows (instead of an HTML error page)."""
    from functools import wraps

    @wraps(fn)
    def inner(request, *a, **kw):
        try:
            return fn(request, *a, **kw)
        except PermissionDenied as exc:
            return _json(str(exc) or _("You are not allowed to do this."), 403)
        except Http404 as exc:
            return _json(str(exc) or _("Not found."), 404)
        except UserFacingError as exc:
            return _json(str(exc), 422)
        except Exception:  # noqa: BLE001 - never an HTML 500 inside an AJAX call; the details are in the server log
            log.exception("import endpoint %s failed", fn.__name__)
            return _json(_("Something went wrong while processing the file. Nothing was imported."), 500)

    return inner


def _marked(rows):
    """Add ``marked`` (cell text + whether the importer rejected that very cell) to every row of a preview page."""
    canon = rows["canon"]
    for r in rows["page"].object_list:
        r["marked"] = [{"text": text, "bad": i < len(canon) and canon[i] in r["bad_columns"]} for i, text in enumerate(r["cells"])]
    rows["pages"] = services.page_window(rows["page"])
    return rows


def _job_rows(job):
    return [{"job": j, "tone": STATUS_TONE.get(j.status, "gray"), "url": reverse("import_job", args=[j.pk])} for j in job]


# ------------------------------------------------------------------------------------------------ home / history
@permission_required(PERM)
@require_GET
def import_home(request):
    recent = services.jobs_page(request.user, "", 1)
    return render(request, "imports/home.html", {"title": _("Import"), "cards": services.entity_cards(request.user),
                                                 "recent": _job_rows(list(recent.object_list)[:5]), "has_more": recent.paginator.count > 5})


@permission_required(PERM)
@require_GET
def import_history(request):
    status = request.GET.get("status", "")
    page = services.jobs_page(request.user, status, request.GET.get("page"))
    return render(request, "imports/history.html", {"title": _("Import history"), "page": page, "pages": services.page_window(page), "status": status,
                                                    "statuses": ImportJob.Status.choices, "rows": _job_rows(page.object_list)})


# ------------------------------------------------------------------------------------------------ one entity
@permission_required(PERM)
@require_GET
def import_entity(request, key):
    spec = services.get_spec_for(request.user, key)
    card = next(c for c in services.entity_cards(request.user) if c["key"] == spec.key)
    from django.conf import settings

    return render(request, "imports/entity.html", {"title": _("Import %(label)s") % {"label": spec.label.lower()}, "card": card, "spec": spec,
                                                   "max_mb": settings.MAX_UPLOAD_BYTES // (1024 * 1024), "max_bytes": settings.MAX_UPLOAD_BYTES,
                                                   "max_rows": parsers.max_rows()})


@permission_required(PERM)
@require_GET
def import_template(request, key):
    spec = services.get_spec_for(request.user, key)
    return _download(services.template_workbook(spec), services.template_filename(spec))


@permission_required(PERM)
@require_POST
@_ajax_guard
def import_upload(request, key):
    job = services.start_job(request.user, key, request.FILES.get("file"))
    if job.error_rows:
        message = _("Checked %(total)s rows: %(valid)s valid, %(errors)s with errors. Nothing is imported yet.") % {
            "total": job.total_rows, "valid": job.valid_rows, "errors": job.error_rows}
    else:
        message = _("Checked %(total)s rows: all are valid. Review them and confirm the import.") % {"total": job.total_rows}
    return JsonResponse({"ok": True, "message": message, "redirect": reverse("import_job", args=[job.pk])})


# ------------------------------------------------------------------------------------------------ one job
@permission_required(PERM)
@require_GET
def import_job(request, pk):
    job = services.get_job(request.user, pk)
    info = services.summary(job)
    ctx = {"title": _("Import #%(pk)s") % {"pk": job.pk}, "job": job, "info": info, "tone": STATUS_TONE.get(job.status, "gray"),
           "errors_url": reverse("import_errors", args=[job.pk]), "rows_url": reverse("import_rows", args=[job.pk])}
    try:
        ctx["rows"] = _marked(services.rows_page(job, request.GET.get("show", ""), request.GET.get("page")))
    except UserFacingError as exc:
        ctx["rows_error"] = str(exc)
    return render(request, "imports/job.html", ctx)


@permission_required(PERM)
@require_GET
def import_rows(request, pk):
    job = services.get_job(request.user, pk)
    try:
        rows = _marked(services.rows_page(job, request.GET.get("show", ""), request.GET.get("page")))
    except UserFacingError as exc:
        return render(request, "imports/_rows.html", {"job": job, "rows_error": str(exc)})
    resp = render(request, "imports/_rows.html", {"job": job, "rows": rows})
    resp["Cache-Control"] = "no-store"
    return resp


@permission_required(PERM)
@require_POST
@_ajax_guard
def import_commit(request, pk):
    job = services.get_job(request.user, pk)
    done = services.commit_job(request.user, job, valid_only=request.POST.get("valid_only") == "1")
    parts = [_("%(n)s created") % {"n": done.created_count}, _("%(n)s updated") % {"n": done.updated_count}]
    if done.error_rows:
        parts.append(ngettext("%(n)s row skipped", "%(n)s rows skipped", done.error_rows) % {"n": done.error_rows})
    return JsonResponse({"ok": True, "message": _("Import finished: %(parts)s.") % {"parts": ", ".join(parts)}, "redirect": reverse("import_job", args=[done.pk])})


@permission_required(PERM)
@require_POST
@_ajax_guard
def import_delete(request, pk):
    job = services.get_job(request.user, pk)
    was_pending = job.status == ImportJob.Status.VALIDATED
    services.delete_job(request.user, job)
    return JsonResponse({"ok": True, "message": _("The upload was discarded.") if was_pending else _("Removed from the history. The imported data is untouched."),
                         "redirect": reverse("import_home")})


@permission_required(PERM)
@require_GET
def import_errors(request, pk):
    job = services.get_job(request.user, pk)
    if not services.job_row_errors(job):
        raise Http404(_("This import has no rows with errors."))
    try:
        data = services.error_workbook(job)
    except UserFacingError as exc:
        raise Http404(str(exc)) from exc
    return _download(data, f"import-{job.pk}-errors.xlsx")
