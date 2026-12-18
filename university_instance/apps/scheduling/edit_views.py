"""Manual editing of a version: change / delete one lesson, place a lesson that is still missing.

All writes go through ``services.edit_session`` / ``add_session`` / ``delete_session``, which re-run the independent validator
and refuse (``EditConflict``) any change that introduces a rule violation - the answer is then HTTP 409 with the validator's
own messages and NOTHING is saved. Only DRAFT / VALIDATED versions can be edited (the service enforces it too, so a stale tab
cannot edit a version that was approved meanwhile).

Permission: ``schedule.edit`` on every endpoint. Scope: a lesson outside ``selectors.sessions_of`` is a 404, and the teacher
choices come from ``scoping.teachers``.
"""
from __future__ import annotations

from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_GET, require_POST

from apps.core.decorators import permission_required
from apps.core.models import WEEKDAY_NAMES
from apps.core.services import UserFacingError

from . import selectors, services
from .forms import PlacementForm, room_queryset, teacher_queryset
from .grid import load_grid
from .models import ScheduleVersion
from .validator import kind_name
from django.utils.translation import gettext as _

EDIT = "schedule.edit"
SHORT = {0: "Mon", 1: "Tue", 2: "Wed", 3: "Thu", 4: "Fri", 5: "Sat", 6: "Sun"}


def _json(message, status=400, **extra):
    return JsonResponse({"ok": False, "message": message, **extra}, status=status)


def _version(request, pk):
    version = selectors.get_version(request.user, pk)
    if version is None:
        raise Http404(_("No such version."))
    return version


def _editable_or_error(version):
    if version.status not in services.EDITABLE:
        return _json(_("A %(status)s version is locked. Clone it as a draft to change it.") % {"status": version.get_status_display().lower()}, 409)
    return None


def _session(request, version, sid):
    obj = selectors.sessions_of(request.user, version).filter(pk=sid).first()
    if obj is None:
        raise Http404(_("No such lesson."))
    return obj


def _conflict(exc):
    errors = [{"code": e["code"], "title": e["title"], "message": e["message"]} for e in exc.errors]
    return JsonResponse({"ok": False, "conflict": True, "message": str(exc), "errors": errors}, status=409)


def _students(session_or_groups):
    return sum(g.student_count for g in session_or_groups)


def _slot_options(grid):
    return [{"slot": n, "start": grid.starts[n], "end": grid.ends[n]} for n in grid.slots]


def _day_options(grid):
    return [(d, SHORT_FULL[d]) for d in grid.days]


SHORT_FULL = WEEKDAY_NAMES


def _room_options(kind, subject, groups, current_id):
    students = _students(groups)
    return [{"obj": r, "too_small": r.capacity < students and r.pk != current_id} for r in room_queryset(kind, subject, current_id=current_id)]


def _status_message(prefix, version_status, errors):
    if version_status == ScheduleVersion.Status.VALIDATED:
        return f"{prefix} " + _("The timetable still passes every rule.")
    return f"{prefix} " + _("%(n)s violation(s) remain in this draft.") % {"n": errors}


# ------------------------------------------------------------------------------------------------ one lesson
@permission_required(EDIT)
@require_GET
def session_form(request, pk, sid):
    version = _version(request, pk)
    locked = _editable_or_error(version)
    if locked:
        return locked
    session = _session(request, version, sid)
    groups = list(session.groups.all())
    grid = load_grid()
    ctx = {"version": version, "session": session, "groups": groups, "slots": _slot_options(grid), "days": _day_options(grid),
           "rooms": _room_options(session.kind, session.subject, groups, session.classroom_id),
           "teachers": teacher_queryset(request.user, session.kind, session.subject, session.teacher_id),
           "kind_label": str(selectors.KIND_LABEL.get(session.kind, session.kind)), "students": _students(groups),
           "post_url": reverse("session_edit", args=[version.pk, session.pk]), "delete_url": reverse("session_delete", args=[version.pk, session.pk])}
    return render(request, "timetable/_edit_form.html", ctx)


@permission_required(EDIT)
@require_POST
def session_edit(request, pk, sid):
    version = _version(request, pk)
    locked = _editable_or_error(version)
    if locked:
        return locked
    session = _session(request, version, sid)
    form = PlacementForm(request.POST, user=request.user, kind=session.kind, subject=session.subject,
                         current_room=session.classroom_id, current_teacher=session.teacher_id)
    if not form.is_valid():
        return _json(_("Check the form: %(problems)s") % {"problems": "; ".join(f"{k}: {' '.join(v)}" for k, v in form.errors.items())}, 400, fields=form.errors)
    data = form.cleaned_data
    room, teacher = data["classroom"], data["teacher"]
    changes = {"weekday": data["weekday"] if data["weekday"] != session.weekday else None,
               "start_slot": data["start_slot"] if data["start_slot"] != session.start_slot else None,
               "classroom_id": room.pk if room and room.pk != session.classroom_id else None,
               "teacher_id": teacher.pk if teacher and teacher.pk != session.teacher_id else None}
    if all(v is None for v in changes.values()):
        return JsonResponse({"ok": True, "message": _("Nothing changed."), "status": version.status, "errors": len(version.validation_errors or [])})
    try:
        updated, report = services.edit_session(version, session, user=request.user, **changes)
    except services.EditConflict as exc:
        return _conflict(exc)
    except UserFacingError as exc:
        return _json(str(exc), 409)
    status = ScheduleVersion.Status.VALIDATED if report.ok else ScheduleVersion.Status.DRAFT
    return JsonResponse({"ok": True, "message": _status_message(
        _("Saved: %(subject)s is now on %(day)s, lesson %(slot)s.") % {"subject": updated.subject.code, "day": SHORT_FULL.get(updated.weekday, updated.weekday),
                                                                      "slot": updated.start_slot}, status, len(report.errors)),
                         "status": status, "errors": len(report.errors), "warnings": len(report.warnings)})


@permission_required(EDIT)
@require_POST
def session_delete(request, pk, sid):
    version = _version(request, pk)
    locked = _editable_or_error(version)
    if locked:
        return locked
    session = _session(request, version, sid)
    label = f"{session.subject.code} {session.kind}"
    try:
        report = services.delete_session(version, session, user=request.user)
    except UserFacingError as exc:
        return _json(str(exc), 409)
    status = ScheduleVersion.Status.VALIDATED if report.ok else ScheduleVersion.Status.DRAFT
    return JsonResponse({"ok": True, "message": _status_message(_("Deleted %(label)s.") % {"label": label}, status, len(report.errors)), "status": status,
                         "errors": len(report.errors), "warnings": len(report.warnings)})


# ------------------------------------------------------------------------------------------------ add a missing lesson
@permission_required(EDIT)
def session_add(request, pk):
    version = _version(request, pk)
    locked = _editable_or_error(version)
    if locked:
        return locked
    unplaced = selectors.unplaced_requirements(version)
    if request.method == "POST":
        return _add_post(request, version, unplaced)
    if request.method != "GET":
        return _json(_("Method not allowed."), 405)
    wanted = request.GET.get("requirement")
    if wanted:
        match = next(((r, n) for r, n in unplaced if str(r.pk) == wanted), None)
        if match is None:
            raise Http404(_("That requirement has no missing lessons."))
        req = match[0]
        grid = load_grid()
        groups = list(req.groups.all())
        default_teacher = getattr(getattr(req, "workload", None), "teacher", None)
        return render(request, "timetable/_add_form.html", {
            "version": version, "req": req, "groups": groups, "slots": _slot_options(grid), "days": _day_options(grid),
            "rooms": _room_options(req.kind, req.subject, groups, None),
            "teachers": teacher_queryset(request.user, req.kind, req.subject, default_teacher.pk if default_teacher else None),
            "default_teacher": default_teacher.pk if default_teacher else None, "post_url": reverse("session_add", args=[version.pk])})
    rows = [{"req": r, "missing": n, "groups": ", ".join(sorted(g.name for g in r.groups.all())),
             "teacher": getattr(getattr(r, "workload", None), "teacher", None), "kind_label": str(selectors.KIND_LABEL.get(r.kind, r.kind)),
             "form_url": f"{reverse('session_add', args=[version.pk])}?requirement={r.pk}"} for r, n in unplaced]
    return render(request, "timetable/_add_list.html", {"version": version, "rows": rows})


def _add_post(request, version, unplaced):
    from apps.workloads.models import LessonRequirement

    req_id = request.POST.get("requirement")
    match = next((r for r, n in unplaced if str(r.pk) == req_id), None)
    if match is None:
        return _json(_("That requirement has no missing lessons in this version."), 400)
    req = get_object_or_404(LessonRequirement.objects.select_related("subject").prefetch_related("groups"), pk=match.pk)
    form = PlacementForm(request.POST, user=request.user, kind=req.kind, subject=req.subject)
    if not form.is_valid():
        return _json(_("Check the form: %(problems)s") % {"problems": "; ".join(f"{k}: {' '.join(v)}" for k, v in form.errors.items())}, 400, fields=form.errors)
    data = form.cleaned_data
    if not data["classroom"] or not data["teacher"]:
        return _json(_("Choose a classroom and a teacher."), 400)
    try:
        obj, report = services.add_session(version, req, weekday=data["weekday"], start_slot=data["start_slot"], classroom_id=data["classroom"].pk,
                                           teacher_id=data["teacher"].pk, user=request.user)
    except services.EditConflict as exc:
        return _conflict(exc)
    except UserFacingError as exc:
        return _json(str(exc), 409)
    status = ScheduleVersion.Status.VALIDATED if report.ok else ScheduleVersion.Status.DRAFT
    return JsonResponse({"ok": True, "message": _status_message(_("Placed %(subject)s %(kind)s on %(day)s, lesson %(slot)s.") % {
        "subject": req.subject.code, "kind": kind_name(req.kind), "day": SHORT_FULL.get(obj.weekday), "slot": obj.start_slot}, status, len(report.errors)),
                         "status": status, "errors": len(report.errors), "warnings": len(report.warnings)})
