"""Generator screens: start card (with pre-check), live run page, run history.

Rules every endpoint follows
* ``schedule.generate`` for everything here - runs name teachers, rooms and groups of the WHOLE university;
* the real work lives in ``services`` (``start_run``, ``preflight``, ``request_cancel``); views only translate HTTP <-> those calls;
* AJAX endpoints answer ``{"ok", "message"}`` (``redirect`` when the page should move on), the contract of ``static/js/app.js``;
  an input mistake is a 422 with the first message, a business refusal (run already active ...) a 409.
"""
from __future__ import annotations

import logging

from django.core.paginator import Paginator
from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.core.crud import page_window
from apps.core.decorators import permission_required
from apps.core.services import UserFacingError

from . import selectors, services
from .forms import StartForm
from .models import ScheduleRun
from django.utils.translation import gettext as _

log = logging.getLogger(__name__)
PERM = "schedule.generate"
PER_PAGE = 20
TIME_PRESETS = ((30, "30 s"), (60, "1 min"), (120, "2 min"), (300, "5 min"), (600, "10 min"), (1800, "30 min"))


def _error(message, status=409):
    return JsonResponse({"ok": False, "message": message}, status=status)


def _run_or_404(pk):
    run = selectors.get_run(pk)
    if run is None:
        raise Http404(_("No such run."))
    return run


# ------------------------------------------------------------------------------------------------ start card
@permission_required(PERM)
@require_GET
def generator_home(request):
    semester = selectors.pick_semester(request.GET.get("semester"))
    ctx = {"title": _("Generator"), "semesters": selectors.semester_choices(), "semester": semester, "presets": TIME_PRESETS}
    if semester is not None:
        active = services.active_run(semester)
        ctx.update({"summary": selectors.requirement_summary(semester), "groups": selectors.group_choices(semester),
                    "faculties": sorted({(g["faculty_id"], g["faculty"]) for g in selectors.group_choices(semester)}, key=lambda x: x[1]),
                    "active": selectors.run_row(active) if active else None, "published": selectors.published_version(semester),
                    "recent": [selectors.run_row(r) for r in selectors.runs(semester)[:5]],
                    "max_variants": services.MAX_VARIANTS, "max_time": services.MAX_TIME_LIMIT})
    return render(request, "generator/index.html", ctx)


@permission_required(PERM)
@require_POST
def generator_preflight(request):
    form = StartForm(request.POST)
    if not form.is_valid():
        return _error(form.first_error(), 422)
    try:
        result = services.preflight(form.cleaned_data["semester"], form.group_ids)
    except UserFacingError as exc:
        return _error(str(exc), 409)
    except Exception:  # noqa: BLE001 - a broken data set must not become an HTML 500 inside an AJAX call
        log.exception("generator pre-check failed")
        return _error(_("The pre-check could not be completed. The technical details are in the server log."), 500)
    html = render_to_string("generator/_preflight.html", {"r": result}, request=request)
    return JsonResponse({"ok": True, "html": html, "errors": result["errors"], "warnings": result["warnings"],
                         "sessions": result["sessions"], "message": _("Pre-check finished.")})


@permission_required(PERM)
@require_POST
def generator_start(request):
    form = StartForm(request.POST)
    if not form.is_valid():
        return _error(form.first_error(), 422)
    data = form.cleaned_data
    try:
        run = services.start_run(request.user, data["semester"], group_ids=form.group_ids, time_limit=data["time_limit"],
                                 variants=data["variants"], seed=data["seed"] if data["seed"] is not None else 1)
    except UserFacingError as exc:
        return _error(str(exc), 409)
    return JsonResponse({"ok": True, "message": _("The generator has started."), "redirect": reverse("run_detail", args=[run.pk])})


# ------------------------------------------------------------------------------------------------ runs
@permission_required(PERM)
@require_GET
def run_list(request):
    semester = selectors.pick_semester(request.GET.get("semester"))
    status = request.GET.get("status", "")
    page = Paginator(selectors.runs(semester, status or None), PER_PAGE).get_page(request.GET.get("page"))
    ctx = {"title": _("Generator runs"), "semesters": selectors.semester_choices(), "semester": semester, "status": status,
           "statuses": ScheduleRun.Status.choices, "page": page, "pages": page_window(page),
           "rows": [selectors.run_row(r) for r in page.object_list]}
    return render(request, "generator/runs.html", ctx)


@permission_required(PERM)
@require_GET
def run_detail(request, pk):
    run = _run_or_404(pk)
    group_names = list(run.groups.order_by("name").values_list("name", flat=True))
    base = run.params.get("base_version")
    ctx = {"title": _("Run #%(pk)s") % {"pk": run.pk}, "run": run, "row": selectors.run_row(run), "variants": selectors.variant_cards(run),
           "conflict_groups": selectors.conflict_groups(run), "group_names": group_names,
           "status_url": reverse("generator_status", args=[run.pk]), "cancel_url": reverse("generator_cancel", args=[run.pk]),
           "elapsed": selectors.elapsed_seconds(run), "base_version": base, "unplaced": run.unplaced or [],
           "log_lines": (run.log or "").splitlines()[-200:],
           "versions_url": f"{reverse('version_list')}?semester={run.semester_id}"}
    return render(request, "generator/run_detail.html", ctx)


@permission_required(PERM)
@require_GET
def run_status(request, pk):
    run = _run_or_404(pk)
    resp = JsonResponse(selectors.status_payload(run))
    resp["Cache-Control"] = "no-store"
    return resp


@permission_required(PERM)
@require_POST
def run_cancel(request, pk):
    run = _run_or_404(pk)
    try:
        services.request_cancel(run, request.user)
    except UserFacingError as exc:
        return _error(str(exc), 409)
    return JsonResponse({"ok": True, "message": _("Stopping the generator. The best result found so far is kept.")})
