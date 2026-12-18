"""Read side of timetables. EVERY screen, export and API reads lessons through this module, so the data scope is enforced once.

Who sees what
-------------
* University admin, rector, pro-rector, study department -> every lesson of the versions they may see;
* Dean            -> lessons of groups of their faculty, plus lessons of teachers of their faculty;
* Department head -> lessons taught by teachers of the department, plus lessons of groups of its programmes;
* Teacher         -> only their own lessons; Student -> only the lessons of their own group.

Versions: a user with a planner permission (generate / edit / approve / publish) sees every non-archived version (archived
ones too when asked); everybody else sees the PUBLISHED version only - drafts never leak to students or teachers.

``Entry`` dicts are plain data (no model instances) so templates, JSON endpoints, Excel and PDF all use the same rows.
"""
from __future__ import annotations

from django.db.models import Q
from django.utils.translation import gettext_lazy

from apps.accounts import scope as S
from apps.accounts.permissions import has_perm
from apps.core import scoping
from apps.core.models import WEEKDAY_NAMES

from .grid import load_grid
from .models import LessonSession, Schedule, ScheduleVersion

PLANNER_PERMS = ("schedule.generate", "schedule.edit", "schedule.approve", "schedule.publish")
MODES = ("week", "group", "teacher", "room", "faculty", "department")
KIND_LABEL = {"lecture": gettext_lazy("Lecture"), "practice": gettext_lazy("Practice"), "lab": gettext_lazy("Laboratory")}


def is_planner(user):
    return any(has_perm(user, p) for p in PLANNER_PERMS)


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------- versions
def visible_versions(user, semester, *, include_archived=False):
    qs = ScheduleVersion.objects.filter(schedule__semester=semester).select_related("schedule__semester", "created_by", "approved_by")
    if is_planner(user):
        return qs if include_archived else qs.exclude(status=ScheduleVersion.Status.ARCHIVED)
    return qs.filter(status=ScheduleVersion.Status.PUBLISHED)


def get_version(user, pk, semester=None):
    """A version this user may see, or None (a hidden version looks exactly like a missing one)."""
    qs = ScheduleVersion.objects.filter(pk=_int(pk)).select_related("schedule__semester__academic_year", "created_by", "approved_by")
    if semester is not None:
        qs = qs.filter(schedule__semester=semester)
    version = qs.first()
    if version is None:
        return None
    return version if visible_versions(user, version.schedule.semester, include_archived=True).filter(pk=version.pk).exists() else None


def pick_version(user, semester, raw=None):
    """Requested version if visible; else the published one; else (planners) the newest recommended / non-archived draft."""
    if raw:
        found = get_version(user, raw, semester)
        if found:
            return found
    qs = visible_versions(user, semester)
    published = qs.filter(status=ScheduleVersion.Status.PUBLISHED).first()
    if published or not is_planner(user):
        return published
    return qs.order_by("-is_recommended", "-number").first()


# ------------------------------------------------------------------------------------------- scoped lessons
def sessions_of(user, version):
    qs = (LessonSession.objects.filter(version=version)
          .select_related("subject", "teacher__department", "classroom__building__campus", "classroom__room_type")
          .prefetch_related("groups"))
    kind = S.kind(user)
    if kind == "all":
        return qs
    if kind == "faculty":
        fid = S.faculty_id(user)
        return qs.filter(Q(groups__faculty_id=fid) | Q(teacher__department__faculty_id=fid)).distinct() if fid else qs.none()
    if kind == "department":
        did = user.department_id
        return qs.filter(Q(teacher__department_id=did) | Q(groups__program__department_id=did)).distinct() if did else qs.none()
    if kind == "self":
        teacher = getattr(user, "teacher_profile", None)
        student = getattr(user, "student_profile", None)
        if teacher is not None:
            return qs.filter(teacher=teacher)
        if student is not None and student.group_id:
            return qs.filter(groups=student.group_id)
    return qs.none()


def entry(s):
    groups = sorted(s.groups.all(), key=lambda g: g.name)
    return {"id": s.pk, "day": s.weekday, "day_name": str(WEEKDAY_NAMES.get(s.weekday, s.weekday)), "start": s.start_slot, "span": s.span,
            "end": s.start_slot + s.span - 1, "subject_id": s.subject_id, "subject_code": s.subject.code, "subject_name": s.subject.name,
            "kind": s.kind, "kind_label": str(KIND_LABEL.get(s.kind, s.kind)), "teacher_id": s.teacher_id, "teacher_name": s.teacher.full_name,
            "department_id": s.teacher.department_id, "room_id": s.classroom_id, "room_label": str(s.classroom),
            "building": s.classroom.building.name, "campus": s.classroom.building.campus.name, "group_ids": [g.pk for g in groups], "group_names": [g.name for g in groups],
            "faculty_ids": sorted({g.faculty_id for g in groups}), "requirement_id": s.requirement_id}


def filter_entries(rows, *, q="", day=None, kind=None):
    """Toolbar filters on entry dicts: free-text search (subject, teacher, room, group), weekday and lesson kind."""
    q = (q or "").strip().lower()
    out = []
    for e in rows:
        if day is not None and e["day"] != day:
            continue
        if kind and e["kind"] != kind:
            continue
        if q and q not in " ".join([e["subject_code"], e["subject_name"], e["teacher_name"], e["room_label"], *e["group_names"]]).lower():
            continue
        out.append(e)
    return out


def timetable_entries(user, version, *, mode="week", entity=None, q="", day=None, kind=None):
    """Entry dicts the user may see, filtered. Department mode matches teachers of the department and groups of its programmes."""
    qs = sessions_of(user, version)
    mode = mode if mode in MODES else "week"
    if mode == "group" and entity is not None:
        qs = qs.filter(groups=entity)
    elif mode == "teacher" and entity is not None:
        qs = qs.filter(teacher_id=entity)
    elif mode == "room" and entity is not None:
        qs = qs.filter(classroom_id=entity)
    elif mode == "faculty" and entity is not None:
        qs = qs.filter(groups__faculty_id=entity).distinct()
    elif mode == "department" and entity is not None:
        qs = qs.filter(Q(teacher__department_id=entity) | Q(groups__program__department_id=entity)).distinct()
    rows = [entry(s) for s in qs]
    return filter_entries(rows, q=q, day=day, kind=kind)       # entity filtering already happened in SQL


def pickers(user, version):
    """Choices for the entity pickers, limited to what the user may open and to what actually has lessons in the version."""
    from apps.classrooms.models import Classroom
    from apps.departments.models import Department
    from apps.faculties.models import Faculty
    from apps.groups.models import Group
    from apps.teachers.models import Teacher

    sessions = sessions_of(user, version)
    group_ids = set(Group.objects.filter(sessions__in=sessions).values_list("pk", flat=True))
    teacher_ids = set(sessions.values_list("teacher_id", flat=True))
    room_ids = set(sessions.values_list("classroom_id", flat=True))
    groups = scoping.groups(user, Group.objects.filter(pk__in=group_ids))
    if S.kind(user) == "self":
        groups = Group.objects.filter(pk__in=group_ids)               # a student sees their own group only (already in scope)
    return {
        "group": [(g.pk, g.name) for g in groups.order_by("name")],
        "teacher": [(t.pk, t.full_name) for t in Teacher.objects.filter(pk__in=teacher_ids).order_by("full_name")],
        "room": [(r.pk, str(r)) for r in Classroom.objects.filter(pk__in=room_ids).select_related("building").order_by("building__code", "number")],
        "faculty": [(f.pk, f.name) for f in scoping.faculties(user, Faculty.objects.filter(is_active=True)).order_by("name")],
        "department": [(d.pk, d.name) for d in scoping.departments(user, Department.objects.all()).order_by("name")],
    }


def allowed_modes(user):
    """Modes shown to the user. Teachers and students only get their own week."""
    if S.kind(user) == "self":
        return ("week",)
    return MODES


def entity_label(user, version, mode, entity, choices=None):
    """Label of the picked entity. ``choices`` (the result of ``pickers``) may be passed in to save the queries."""
    for pk, label in (choices if choices is not None else pickers(user, version)).get(mode, []):
        if pk == entity:
            return label
    return ""


# ------------------------------------------------------------------------------------------- the grid
def week_grid(entries, grid=None):
    """Rows = lesson numbers, columns = working weekdays. ``cells[slot][day]`` is a list of entries STARTING there;
    a block of 2 spans two rows (``span``), the covered row is marked in ``covered[slot][day]``. Overlaps (several lessons in one
    cell, normal for a faculty overview) simply stack."""
    grid = grid or load_grid()
    cells = {s: {d: [] for d in grid.days} for s in grid.slots}
    covered = {s: {d: [] for d in grid.days} for s in grid.slots}
    for e in entries:
        if e["day"] in grid.days and e["start"] in cells:
            cells[e["start"]][e["day"]].append(e)
            for s in range(e["start"] + 1, e["end"] + 1):
                if s in covered:
                    covered[s][e["day"]].append(e)
    rows = []
    for s in grid.slots:
        rows.append({"slot": s, "start": grid.starts[s], "end": grid.ends[s],
                     "cells": [{"day": d, "entries": cells[s][d], "covered": bool(covered[s][d] and not cells[s][d])} for d in grid.days]})
    return {"days": [(d, str(WEEKDAY_NAMES[d])) for d in grid.days], "rows": rows, "count": len(entries)}


def timetable_data(user, version, *, mode="week", entity=None, q="", day=None, kind=None, choices=None):
    """Everything a timetable screen / export needs, in one call. ``choices`` = ``pickers(user, version)`` if already loaded."""
    entries = timetable_entries(user, version, mode=mode, entity=entity, q=q, day=day, kind=kind)
    entries.sort(key=lambda e: (e["day"], e["start"], e["subject_code"]))
    return {"version": version, "mode": mode, "entity": entity, "entries": entries, "grid": week_grid(entries),
            "title": _title(user, version, mode, entity, choices)}


def _title(user, version, mode, entity, choices=None):
    base = f"{version.schedule.semester} · {version.title}"
    if mode == "week" or entity is None:
        return base
    label = entity_label(user, version, mode, entity, choices)
    return f"{label} · {base}" if label else base


# ------------------------------------------------------------------------------------------- screens (timetable / versions)
def semester_choices():
    from apps.academic_years.models import Semester

    return list(Semester.objects.select_related("academic_year").order_by("-academic_year__start_date", "-term"))


def pick_semester(raw=None):
    """The semester with id ``raw``, else the current one, else the newest. ``None`` when the university has none."""
    from apps.academic_years.models import Semester

    qs = Semester.objects.select_related("academic_year")
    pk = _int(raw)
    if pk is not None:
        found = qs.filter(pk=pk).first()
        if found:
            return found
    return qs.filter(is_current=True).first() or qs.order_by("-academic_year__start_date", "-term").first()


def version_options(user, semester):
    """Versions of the semester shown in selectors: planners see all of them (archived too), others only the published one."""
    return list(visible_versions(user, semester, include_archived=True).order_by("-number"))


def conflict_ids(version):
    """Ids of lessons named by an error of the last validation (drawn with a red outline)."""
    return {sid for issue in (version.validation_errors or []) for sid in issue.get("sessions", [])}


def unplaced_requirements(version):
    """Requirements of the version's scope that still miss lessons: ``[(requirement, missing_count)]``."""
    from django.db.models import Count

    from apps.workloads.models import LessonRequirement

    reqs = (LessonRequirement.objects.filter(semester=version.schedule.semester)
            .select_related("subject", "workload__teacher").prefetch_related("groups").order_by("subject__code", "kind", "pk"))
    if version.scope_group_ids is not None:
        reqs = reqs.filter(groups__in=version.scope_group_ids).distinct()
    placed = dict(LessonSession.objects.filter(version=version, requirement__isnull=False)
                  .values("requirement_id").annotate(n=Count("pk")).values_list("requirement_id", "n"))
    return [(r, r.sessions_per_week - placed.get(r.pk, 0)) for r in reqs if r.sessions_per_week - placed.get(r.pk, 0) > 0]
