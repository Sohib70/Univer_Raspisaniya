"""Timetable screen: weekly grid per group / teacher / room / faculty / department, filters, search, print and export links.

Every number and every lesson on this page comes from ``selectors.timetable_data`` (which applies the data scope of the
user). The view adds the only two checks the selectors do not know about: the requested mode must be one the role may
use, and the picked entity must be among the choices the user is allowed to open - tampering with ``?entity=`` therefore
never reaches the database as an unscoped query. Teachers and students can only ever open the PUBLISHED version
(``selectors.visible_versions``).

The same URL serves the full page and, for AJAX (``X-Requested-With`` or ``?partial=1``), only the result block.
"""
from __future__ import annotations

from urllib.parse import urlencode

from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_GET

from apps.accounts.permissions import has_perm
from apps.core.decorators import permission_required

from . import presenters, selectors
from .grid import load_grid
from .services import EDITABLE
from django.utils.translation import gettext as _, gettext_lazy

VIEW_PERMS = ("schedule.view_all", "schedule.view_own")
EDIT_PERM = "schedule.edit"
MODE_LABELS = {"week": ("Week", "bi-calendar-week"), "group": ("Group", "bi-people"), "teacher": ("Teacher", "bi-person-workspace"),
               "room": ("Room", "bi-door-open"), "faculty": ("Faculty", "bi-bank"), "department": ("Department", "bi-diagram-3")}
# Whole phrases per timetable mode (not a noun glued into an English sentence), so every language can inflect them properly.
ENTITY_TEXT = {
    "group": {"label": gettext_lazy("Group"), "choose": gettext_lazy("Choose a group"), "pick": gettext_lazy("Pick a group above to see its weekly timetable."),
              "retry": gettext_lazy("Try another group, or clear the search and filters."), "all": gettext_lazy("All groups"),
              "one_pdf": gettext_lazy("One PDF, a page per group"), "one_xlsx": gettext_lazy("One Excel file, a sheet per group"),
              "export_first": gettext_lazy("Choose a group first, or export all of them.")},
    "teacher": {"label": gettext_lazy("Teacher"), "choose": gettext_lazy("Choose a teacher"), "pick": gettext_lazy("Pick a teacher above to see their weekly timetable."),
                "retry": gettext_lazy("Try another teacher, or clear the search and filters."), "all": gettext_lazy("All teachers"),
                "one_pdf": gettext_lazy("One PDF, a page per teacher"), "one_xlsx": gettext_lazy("One Excel file, a sheet per teacher"),
                "export_first": gettext_lazy("Choose a teacher first, or export all of them.")},
    "room": {"label": gettext_lazy("Room"), "choose": gettext_lazy("Choose a room"), "pick": gettext_lazy("Pick a room above to see its weekly timetable."),
             "retry": gettext_lazy("Try another room, or clear the search and filters."), "all": gettext_lazy("All rooms"),
             "one_pdf": gettext_lazy("One PDF, a page per room"), "one_xlsx": gettext_lazy("One Excel file, a sheet per room"),
             "export_first": gettext_lazy("Choose a room first, or export all of them.")},
    "faculty": {"label": gettext_lazy("Faculty"), "choose": gettext_lazy("Choose a faculty"), "pick": gettext_lazy("Pick a faculty above to see its weekly timetable."),
                "retry": gettext_lazy("Try another faculty, or clear the search and filters."), "all": gettext_lazy("All faculties"),
                "one_pdf": gettext_lazy("One PDF, a page per faculty"), "one_xlsx": gettext_lazy("One Excel file, a sheet per faculty"),
                "export_first": gettext_lazy("Choose a faculty first, or export all of them.")},
    "department": {"label": gettext_lazy("Department"), "choose": gettext_lazy("Choose a department"), "pick": gettext_lazy("Pick a department above to see its weekly timetable."),
                   "retry": gettext_lazy("Try another department, or clear the search and filters."), "all": gettext_lazy("All departments"),
                   "one_pdf": gettext_lazy("One PDF, a page per department"), "one_xlsx": gettext_lazy("One Excel file, a sheet per department"),
                   "export_first": gettext_lazy("Choose a department first, or export all of them.")},
}
NO_ENTITY_TEXT = {"label": "", "choose": "", "pick": "", "retry": gettext_lazy("Try another filter, or clear the search and filters."),
                  "all": "", "one_pdf": "", "one_xlsx": "", "export_first": gettext_lazy("Choose an entry first, or export all of them.")}
QUERY_KEYS = ("semester", "version", "mode", "entity", "q", "day", "kind")
STATUS_TEXT = {
    "DRAFT": gettext_lazy("Draft: it still breaks timetable rules and is not visible to teachers or students."),
    "VALIDATED": gettext_lazy("Validated: it passes every rule and waits for approval. Teachers and students do not see it yet."),
    "APPROVED": gettext_lazy("Approved: ready to publish. It is locked; clone it as a draft to change anything."),
    "PUBLISHED": gettext_lazy("Published: this is the timetable teachers and students see."),
    "ARCHIVED": gettext_lazy("Archived: kept for the history, read only."),
}


def is_ajax(request):
    return request.headers.get("X-Requested-With") == "XMLHttpRequest" or request.GET.get("partial") == "1"


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return None


def canonical_query(**params):
    """Query string made of the known, non-empty parameters only (also what the export buttons carry)."""
    return urlencode([(k, params[k]) for k in QUERY_KEYS if params.get(k) not in (None, "")])


def _resolve(request):
    """Semester + version the request refers to, honouring visibility. Returns (semester, version)."""
    user, get = request.user, request.GET
    sem_raw, ver_raw = get.get("semester"), get.get("version")
    version = None
    if ver_raw and not sem_raw:
        version = selectors.get_version(user, ver_raw)
        semester = version.schedule.semester if version else selectors.pick_semester()
    else:
        semester = selectors.pick_semester(sem_raw)
    if semester is None:
        return None, None
    if version is None or version.schedule.semester_id != semester.pk:
        version = selectors.pick_version(user, semester, ver_raw)
    return semester, version


def build_context(request):
    user, get = request.user, request.GET
    semester, version = _resolve(request)
    modes = selectors.allowed_modes(user)
    mode = get.get("mode") if get.get("mode") in modes else "week"
    kind = get.get("kind") if get.get("kind") in selectors.KIND_LABEL else None
    q = (get.get("q") or "").strip()[:100]
    ctx = {"title": _("Timetable"), "semester": semester, "version": version, "mode": mode, "q": q, "kind": kind or "",
           "kinds": list(selectors.KIND_LABEL.items()), "is_planner": selectors.is_planner(user),
           "semesters": selectors.semester_choices() if semester else [], "show_mode_tabs": len(modes) > 1,
           "is_self": modes == ("week",), "export_pdf": _url_export("pdf"), "export_xlsx": _url_export("xlsx")}
    if version is None:
        ctx.update(versions=[], qs="", day="", entity=None, state="no_version", options=[], modes=[], data=None, board=None)
        return ctx

    grid = load_grid()
    day = _int(get.get("day"))
    day = day if day in grid.days else None
    choices = selectors.pickers(user, version) if mode != "week" else {}
    options = choices.get(mode, [])
    entity = _int(get.get("entity"))
    if mode == "week" or entity not in {pk for pk, _ in options}:
        entity = None                      # an entity the user may not open is treated as "nothing chosen", never queried
    needs_entity = mode != "week" and entity is None
    data = None
    if not needs_entity:
        data = selectors.timetable_data(user, version, mode=mode, entity=entity, q=q, day=day, kind=kind, choices=choices)
    focus = _int(get.get("focus"))
    editable = has_perm(user, EDIT_PERM) and version.status in EDITABLE
    conflicts = selectors.conflict_ids(version) if ctx["is_planner"] else set()
    board = None
    if data is not None:
        long_after = {s for s in grid.slots if grid.is_long_after(s)}
        board = presenters.build_board(data["entries"], data["grid"], day=day, conflicts=conflicts, focus=focus, long_after=long_after)
    versions = selectors.version_options(user, semester)
    qs = canonical_query(semester=semester.pk if get.get("semester") else "", version=version.pk, mode=mode if mode != "week" else "",
                         entity=entity, q=q, day=day if day is not None else "", kind=kind)
    if needs_entity:
        state = "needs_entity"
    elif data["entries"]:
        state = "ok"
    elif not (q or kind or day is not None or entity is not None) and not version.sessions.exists():
        state = "empty_version"               # nothing was ever placed in this version
    else:
        state = "no_match"                    # the filters / the chosen entity leave nothing to show
    counts = {"errors": len(version.validation_errors or []), "warnings": len(version.validation_warnings or [])}
    can_see_version_pages = ctx["is_planner"]
    ctx.update({
        "versions": versions, "day": day if day is not None else "", "entity": entity, "options": options, "state": state,
        "data": data, "board": board, "qs": qs, "editable": editable,
        "status_text": STATUS_TEXT.get(version.status, ""), "counts": counts, "days": data["grid"]["days"] if data else [],
        "txt": ENTITY_TEXT.get(mode, NO_ENTITY_TEXT), "locked_planner": ctx["is_planner"] and version.status not in EDITABLE,
        "can_view_all": has_perm(user, "schedule.view_all"), "can_edit_perm": has_perm(user, EDIT_PERM), "can_clone": has_perm(user, "schedule.generate") or has_perm(user, EDIT_PERM),
        "detail_url": _url("version_detail", version.pk) if can_see_version_pages else None,
        "versions_url": _url("version_list") if (ctx["is_planner"] or has_perm(user, "schedule.view_all")) else None,
        "generator_url": _url("generator") if has_perm(user, "schedule.generate") else None,
        "unplaced_count": len(selectors.unplaced_requirements(version)) if editable else 0,
        "entity_label": data["title"] if data else "", "focus": focus,
        "mode_links": [{"mode": m, "label": MODE_LABELS[m][0], "icon": MODE_LABELS[m][1], "active": m == mode,
                        "href": "?" + canonical_query(semester=semester.pk if get.get("semester") else "", version=version.pk,
                                                      mode=m if m != "week" else "", q=q, day=day if day is not None else "", kind=kind)}
                       for m in modes],
    })
    return ctx


def _url_export(fmt):
    try:
        return reverse("timetable_export", kwargs={"fmt": fmt})
    except NoReverseMatch:
        return None


@permission_required(*VIEW_PERMS)
@require_GET
def timetable(request):
    ctx = build_context(request)
    template = "timetable/_result.html" if is_ajax(request) else "timetable/index.html"
    response = render(request, template, ctx)
    patch_vary_headers(response, ("X-Requested-With",))
    response["Cache-Control"] = "private, no-store"
    return response
