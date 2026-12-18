"""Workloads screens: lesson requirements of a semester, teacher assignment and the teaching-load report.

Rules every endpoint follows
* permission first (``permission_required``): reading needs ANY of ``READ_PERMS``, changing needs ``workload.manage``;
* data scope second: requirements and teachers are always fetched through ``selectors`` (Dean / Department head scoping), and a
  requirement outside the scope is a plain 404, indistinguishable from a missing one;
* business rules live in ``services`` / ``validators`` / ``forms``; the views only translate between HTTP and those calls;
* AJAX endpoints answer ``{"ok": bool, "message": str}`` (or ``{"ok": false, "html": ...}`` with status 422 for a form that has
  to be shown again), the contract ``static/js/app.js`` expects.
"""
import csv
import io
import logging
import re

from django.core.paginator import Paginator
from django.db import transaction
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST
from django.utils.translation import gettext as _, gettext_lazy

from apps.accounts.permissions import has_perm
from apps.audit.services import record, snapshot
from apps.core import services as core_services
from apps.core.crud import page_window
from apps.core.decorators import permission_required
from apps.core.services import UserFacingError
from apps.imports.validators import escape_formula

from . import selectors, services, validators
from .forms import AssignForm, RequirementForm
from .models import LessonRequirement, Workload

log = logging.getLogger(__name__)

READ_PERMS = ("workload.manage", "schedule.generate", "directory.view")
MANAGE_PERM = "workload.manage"
PER_PAGE = 20
FILTER_KEYS = ("f_kind", "f_faculty", "f_group", "f_assign")


# ------------------------------------------------------------------------------------------------ helpers
def _json_error(message, status=409):
    return JsonResponse({"ok": False, "message": message}, status=status)


def _filter_specs(user, params):
    faculties = [(f.pk, f.name) for f in selectors.scoped_faculties(user).order_by("name")]
    groups = [(g.pk, g.name) for g in selectors.scoped_groups(user).order_by("name")]
    specs = [("f_kind", _("Kind"), selectors.KIND_CHOICES), ("f_faculty", _("Faculty"), faculties),
             ("f_group", _("Group"), groups), ("f_assign", _("Teacher"), selectors.ASSIGN_CHOICES)]
    return [{"param": p, "label": label, "choices": choices, "value": params.get(p, "")} for p, label, choices in specs]


def _table_context(request, semester, params):
    user = request.user
    qs = selectors.filter_requirements(selectors.base_table_queryset(user, semester), params)
    page = Paginator(qs, PER_PAGE).get_page(params.get("page"))
    return {"semester": semester, "page": page, "pages": page_window(page),
            "rows": selectors.table_rows(page.object_list, selectors.unstaffable_keys()),
            "summary": selectors.summary(user, semester), "can_manage": has_perm(user, MANAGE_PERM),
            "q": (params.get("q") or "").strip(), "filtered": any(params.get(k, "") != "" for k in FILTER_KEYS)}


def _safe_filename(text):
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "report"


# -------------------------------------------------------------------------------------- requirements page
@permission_required(*READ_PERMS)
@require_GET
def requirement_list(request):
    user = request.user
    semester = selectors.pick_semester(request.GET.get("semester"))
    ctx = {"title": _("Lesson requirements"), "semesters": selectors.semester_choices(), "semester": semester,
           "can_manage": has_perm(user, MANAGE_PERM)}
    if semester is not None:
        ctx.update(_table_context(request, semester, request.GET))
        ctx.update({"filters": _filter_specs(user, request.GET), "table_url": reverse("requirement_table", args=[semester.pk]),
                    "generate_url": reverse("requirement_generate", args=[semester.pk]),
                    "bulk_url": reverse("requirement_bulk", args=[semester.pk]),
                    "new_url": reverse("requirement_new", args=[semester.pk])})
    return render(request, "workloads/requirements.html", ctx)


@permission_required(*READ_PERMS)
@require_GET
def requirement_table(request, semester_id):
    semester = selectors.get_semester(semester_id)
    return render(request, "workloads/_table.html", _table_context(request, semester, request.GET))


# ------------------------------------------------------------------------------------------ generation
@permission_required(MANAGE_PERM)
@require_POST
def requirement_generate(request, semester_id):
    """Create / refresh the AUTO requirements of the semester from the curriculum (idempotent).

    The toolbar selection (faculty / group) limits the work; a scoped user (Dean, Department head) is always limited to
    their own groups, whatever they send."""
    semester = selectors.get_semester(semester_id)
    groups = selectors.selection_groups(request.user, request.POST)
    if groups is not None and not groups:
        return JsonResponse({"ok": True, "message": _("There are no groups in this selection, so nothing was generated."),
                             "created": 0, "updated": 0, "deleted": 0, "skipped": []})
    result = services.generate_requirements(semester, groups=groups, user=request.user)
    message = _("Requirements: %(created)s created, %(updated)s updated, %(deleted)s removed.") % {
        "created": result["created"], "updated": result["updated"], "deleted": result["deleted"]}
    if result["skipped"]:
        message += " " + _("%(n)s curriculum row(s) were skipped.") % {"n": len(result["skipped"])}
    return JsonResponse({"ok": True, "message": message, **result})


@permission_required(MANAGE_PERM)
@require_POST
def requirement_bulk(request, semester_id):
    """Lock every proposed teacher / unlock every locked teacher of the toolbar selection (kind, faculty, group)."""
    semester = selectors.get_semester(semester_id)
    action = request.POST.get("action")
    if action not in ("lock", "unlock"):
        return _json_error(_("Unknown action."), 400)
    requirements = selectors.filter_requirements(selectors.scoped_requirements(request.user, semester), request.POST,
                                                 with_search=False, with_assignment=False)
    workloads = (Workload.objects.filter(requirement__in=requirements, locked=(action == "unlock"))
                 .select_related("requirement__subject", "requirement__semester", "teacher").order_by("pk"))
    changed, failed = [], []
    with transaction.atomic():
        for w in workloads:
            if action == "lock":
                try:
                    validators.validate_teacher_load(w.requirement, w.teacher)
                except UserFacingError as exc:
                    failed.append({"requirement": str(w.requirement), "reason": str(exc)})
                    continue
            w.locked = action == "lock"
            w.save(update_fields=["locked"])
            changed.append(w.pk)
        record(f"workload.bulk_{action}", None, model="workloads.Workload", object_id=str(semester.pk),
               repr_=f"Bulk {action} in {semester}", changes={"changed": len(changed), "failed": len(failed), "ids": changed[:200]})
    if action == "lock":
        message = _("%(n)s teacher assignment(s) locked.") % {"n": len(changed)}
    else:
        message = _("%(n)s teacher assignment(s) unlocked.") % {"n": len(changed)}
    if failed:
        message += " " + _("%(n)s could not be locked.") % {"n": len(failed)}
    return JsonResponse({"ok": True, "message": message, "changed": len(changed), "failed": failed})


# ------------------------------------------------------------------------------- manual requirements
def _form_response(request, form, obj, status=200):
    html = render_to_string("workloads/_requirement_form.html", {"form": form, "obj": obj}, request)
    if status == 422:
        return JsonResponse({"ok": False, "html": html}, status=422)
    return HttpResponse(html)


@permission_required(MANAGE_PERM)
@require_http_methods(["GET", "POST"])
def requirement_form(request, semester_id=None, pk=None):
    user = request.user
    if pk is not None:
        obj = selectors.get_requirement(user, pk)
        if obj.source != LessonRequirement.Source.MANUAL:
            return HttpResponse(_("Requirements generated from the curriculum cannot be edited here. Change the curriculum instead."),
                                status=409)
        semester = obj.semester
    else:
        obj, semester = None, selectors.get_semester(semester_id)
    before = snapshot(obj) if obj else {}
    form = RequirementForm(request.POST or None, instance=obj, user=user, semester=semester)
    if request.method == "GET":
        return _form_response(request, form, obj)
    if not form.is_valid():
        return _form_response(request, form, obj, 422)
    saved, created = core_services.save_form(form, before)
    message = _("Requirement created.") if created else _("Requirement saved.")
    if (saved.subject_id, saved.kind) not in selectors.unstaffable_keys():
        message += " " + _("Warning: no active teacher is qualified for this subject and kind yet.")
    return JsonResponse({"ok": True, "message": message})


@permission_required(MANAGE_PERM)
@require_POST
def requirement_delete(request, pk):
    obj = selectors.get_requirement(request.user, pk)
    if obj.source != LessonRequirement.Source.MANUAL:
        return _json_error(_("Requirements generated from the curriculum cannot be deleted here. Change the curriculum instead."))
    try:
        core_services.delete_object(obj)
    except UserFacingError as exc:
        return _json_error(str(exc))
    return JsonResponse({"ok": True, "message": _("Requirement deleted.")})


# ------------------------------------------------------------------------------------ teacher assignment
def _candidate_rows(requirement, user):
    rows = []
    for c in selectors.candidate_teachers(requirement, user):
        limit = c["limit"] or 0
        pct = (lambda n: min(100, round(n * 100 / limit)) if limit else (100 if n else 0))
        rows.append({**c, "w_locked": pct(c["locked"]), "w_proposed": min(100 - pct(c["locked"]), pct(c["proposed"])),
                     "total": c["locked"] + c["proposed"]})
    return rows


def _assign_response(request, requirement, form, status=200):
    current = Workload.objects.filter(requirement=requirement).select_related("teacher").first()
    selected = form["teacher"].value() if form.is_bound else (current.teacher_id if current else None)
    ctx = {"req": requirement, "form": form, "current": current, "candidates": _candidate_rows(requirement, request.user),
           "selected": str(selected) if selected not in (None, "") else "",
           "group_names": ", ".join(sorted(g.name for g in requirement.groups.all()))}
    html = render_to_string("workloads/_assign.html", ctx, request)
    return JsonResponse({"ok": False, "html": html}, status=422) if status == 422 else HttpResponse(html)


def _notify_assigned(workload, user):
    """Tell the teacher (when they have an account) about a LOCKED assignment. Never breaks the assignment itself."""
    try:
        from apps.notifications.models import Notification
        from apps.notifications.services import notify, users_for_teachers

        req = workload.requirement
        notify(users_for_teachers([workload.teacher]), Notification.Kind.TEACHER_ASSIGNED,
               lambda: _("You were assigned to %(subject)s") % {"subject": req.subject.name},
               lambda: _("%(kind)s · %(lessons)s lesson(s) per week · %(semester)s") % {
                   "kind": req.get_kind_display(), "lessons": req.lessons_per_week, "semester": req.semester}, "/timetable/")
    except Exception:  # noqa: BLE001
        log.exception("could not notify the assigned teacher")


@permission_required(MANAGE_PERM)
@require_http_methods(["GET", "POST"])
def requirement_assign(request, pk):
    user = request.user
    requirement = selectors.get_requirement(user, pk)
    teachers = selectors.scoped_teachers(user, selectors.qualified_teachers(requirement.subject_id, requirement.kind))
    form = AssignForm(request.POST or None, teachers=teachers)
    if request.method == "GET":
        return _assign_response(request, requirement, form)
    if form.is_valid():
        try:
            workload = services.assign_teacher(requirement, form.cleaned_data["teacher"], locked=form.cleaned_data["locked"], user=user)
        except UserFacingError as exc:
            form.add_error(None, str(exc))
        else:
            if workload.locked:
                _notify_assigned(workload, user)
            state = "locked" if workload.locked else "proposed"
            return JsonResponse({"ok": True, "message": _("%(full_name)s is assigned (%(state)s).") % {"full_name": workload.teacher.full_name, "state": state}})
    return _assign_response(request, requirement, form, 422)


@permission_required(MANAGE_PERM)
@require_POST
def requirement_clear(request, pk):
    requirement = selectors.get_requirement(request.user, pk)
    try:
        services.clear_teacher(requirement, user=request.user)
    except UserFacingError as exc:
        return _json_error(str(exc))
    return JsonResponse({"ok": True, "message": _("Teacher removed from the requirement.")})


# ------------------------------------------------------------------------------------------------ report
def _report_context(request):
    user = request.user
    semester = selectors.pick_semester(request.GET.get("semester"))
    ctx = {"title": _("Teaching load"), "semesters": selectors.semester_choices(), "semester": semester}
    if semester is not None:
        report = selectors.teacher_report(user, semester)
        ctx.update({"report": report, "chart": selectors.chart_rows(report),
                    "warnings": selectors.requirements_without_qualified_teacher(user, semester),
                    "states": selectors.STATE_LABEL, "can_manage": has_perm(user, MANAGE_PERM)})
    return ctx


@permission_required(*READ_PERMS)
@require_GET
def workload_report(request):
    return render(request, "workloads/report.html", _report_context(request))


EXPORT_HEADERS = [gettext_lazy("Faculty"), gettext_lazy("Department"), gettext_lazy("Teacher"), gettext_lazy("Locked lessons"),
                  gettext_lazy("Proposed lessons"), gettext_lazy("Total lessons"), gettext_lazy("Weekly limit"),
                  gettext_lazy("Utilisation %"), gettext_lazy("State"), gettext_lazy("Requirements")]


def _export_rows(report):
    for r in report["rows"]:
        t = r["teacher"]
        yield [t.department.faculty.name, t.department.name, t.full_name, r["locked"], r["proposed"], r["total"], r["limit"],
               r["percent"], r["state_label"], r["requirements"]]


@permission_required(*READ_PERMS)
@require_GET
def workload_export(request):
    semester = selectors.pick_semester(request.GET.get("semester"))
    if semester is None:
        return _json_error(_("There is no semester to export."), 404)
    report = selectors.teacher_report(request.user, semester)
    fmt = request.GET.get("format", "xlsx")
    if fmt not in ("xlsx", "csv"):
        return _json_error(_("Unknown format."), 400)
    base = _safe_filename(f"teaching-load-{semester.academic_year.name}-{semester.get_term_display()}")
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(EXPORT_HEADERS)
        for row in _export_rows(report):
            writer.writerow([escape_formula(v) for v in row])
        response = HttpResponse("﻿" + buf.getvalue(), content_type="text/csv; charset=utf-8")
        response["Content-Disposition"] = f'attachment; filename="{base}.csv"'
        return response
    response = HttpResponse(_workbook(report, semester),
                            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{base}.xlsx"'
    return response


def _workbook(report, semester):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    head_font, head_fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="4F46E5")

    def sheet(ws, headers, rows):
        headers = [str(h) for h in headers]
        ws.append(headers)
        for cell in ws[1]:
            cell.font, cell.fill, cell.alignment = head_font, head_fill, Alignment(vertical="center")
        for row in rows:
            ws.append([escape_formula(v) for v in row])
        ws.freeze_panes = "A2"
        for i, header in enumerate(headers, start=1):
            longest = max([len(str(header))] + [len(str(c.value)) for c in ws[get_column_letter(i)][1:] if c.value is not None])
            ws.column_dimensions[get_column_letter(i)].width = min(48, longest + 3)

    ws = wb.active
    ws.title = str(_("Teachers"))[:31]
    sheet(ws, EXPORT_HEADERS, _export_rows(report))
    sheet(wb.create_sheet(str(_("Departments"))[:31]),
          [_("Department"), _("Teachers"), _("Locked lessons"), _("Proposed lessons"), _("Total lessons"), _("Weekly limit"), _("Utilisation %")],
          ([d["department"].name, len(d["rows"]), d["locked"], d["proposed"], d["total"], d["limit"], d["percent"]]
           for d in report["departments"]))
    info = wb.create_sheet(str(_("Info"))[:31])
    sheet(info, [_("Semester"), _("Teachers"), _("Locked lessons"), _("Proposed lessons")],
          [[str(semester), report["totals"]["teachers"], report["totals"]["locked"], report["totals"]["proposed"]]])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
