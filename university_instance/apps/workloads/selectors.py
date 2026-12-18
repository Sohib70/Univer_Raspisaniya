"""Read side of the workloads UI. Every function that takes ``user`` applies the user's data scope:

* global roles (admin, rector, pro-rector, study department) -> everything;
* Dean            -> requirements whose groups ALL belong to the dean's faculty (a requirement that also serves a foreign
                     faculty is invisible, so a dean can neither read nor change it); teachers of the dean's faculty;
* Department Head -> requirements whose subject belongs to the department OR whose assigned teacher does; own teachers;
* Teacher/Student -> nothing (they have no workload permission anyway).

Loads are always per semester: a week belongs to one semester.
"""
from collections import defaultdict

from django.db.models import Count, Exists, ExpressionWrapper, F, IntegerField, OuterRef, Q, Sum
from django.http import Http404
from django.utils.translation import gettext as _, gettext_lazy

from apps.accounts import scope as S
from apps.core import scoping

from .models import LessonRequirement, Workload
from .validators import QUALIFICATION_FLAG

KIND_CHOICES = LessonRequirement.Kind.choices
ASSIGN_CHOICES = [("unassigned", gettext_lazy("No teacher")), ("proposed", gettext_lazy("Proposed")), ("locked", gettext_lazy("Locked")),
                  ("assigned", gettext_lazy("Any teacher"))]
LESSONS = ExpressionWrapper(F("requirement__sessions_per_week") * F("requirement__block_size"), output_field=IntegerField())
MAX_CHIPS = 4


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


# ------------------------------------------------------------------------------------------ semesters
def semester_choices():
    from apps.academic_years.models import Semester

    return list(Semester.objects.select_related("academic_year"))


def pick_semester(raw=None):
    """The semester named by ``raw`` (an id), else the current one, else the newest. None when none exists."""
    from apps.academic_years.models import Semester

    qs = Semester.objects.select_related("academic_year")
    pk = _int(raw)
    if pk is not None:
        found = qs.filter(pk=pk).first()
        if found:
            return found
    return qs.filter(is_current=True).first() or qs.first()


def get_semester(pk):
    from apps.academic_years.models import Semester

    try:
        return Semester.objects.select_related("academic_year").get(pk=_int(pk))
    except (Semester.DoesNotExist, TypeError):
        raise Http404(_("Unknown semester.")) from None


# ------------------------------------------------------------------------------------------ scope
def scoped_requirements(user, semester=None):
    """LessonRequirement rows the user may see, optionally of one semester."""
    from apps.groups.models import Group

    qs = LessonRequirement.objects.all()
    if semester is not None:
        qs = qs.filter(semester=semester)
    kind = S.kind(user)
    if kind == "all":
        return qs
    if kind == "faculty":
        fid = S.faculty_id(user)
        if not fid:
            return qs.none()
        mine = Group.objects.filter(requirements=OuterRef("pk"), faculty_id=fid)
        foreign = Group.objects.filter(requirements=OuterRef("pk")).exclude(faculty_id=fid)
        return qs.filter(Exists(mine)).exclude(Exists(foreign))
    if kind == "department":
        did = user.department_id
        if not did:
            return qs.none()
        theirs = Workload.objects.filter(requirement=OuterRef("pk"), teacher__department_id=did)
        return qs.filter(Q(subject__department_id=did) | Exists(theirs))
    return qs.none()


def get_requirement(user, pk):
    """A requirement the user may see, or 404 (a foreign row is indistinguishable from a missing one)."""
    try:
        return scoped_requirements(user).select_related("semester__academic_year", "subject").get(pk=pk)
    except LessonRequirement.DoesNotExist:
        raise Http404(_("Unknown requirement.")) from None


def scoped_teachers(user, qs=None):
    from apps.teachers.models import Teacher

    return scoping.scoped(user, Teacher.objects.all() if qs is None else qs)


def scoped_groups(user):
    from apps.groups.models import Group

    return scoping.scoped(user, Group.objects.filter(is_active=True))


def scoped_faculties(user):
    from apps.faculties.models import Faculty

    return scoping.scoped(user, Faculty.objects.filter(is_active=True))


# ------------------------------------------------------------------------------------------ filters
def filter_requirements(qs, params, *, with_search=True, with_assignment=True):
    """Apply the toolbar filters. ``with_*`` switches let bulk actions reuse the 'selection' filters only."""
    from apps.groups.models import Group

    q = (params.get("q") or "").strip()
    if with_search and q:
        qs = qs.filter(Q(subject__name__icontains=q) | Q(subject__code__icontains=q)
                       | Q(workload__teacher__full_name__icontains=q)
                       | Exists(Group.objects.filter(requirements=OuterRef("pk"), name__icontains=q)))
    kind = params.get("f_kind") or ""
    if kind in dict(KIND_CHOICES):
        qs = qs.filter(kind=kind)
    fid = _int(params.get("f_faculty"))
    if fid is not None:
        qs = qs.filter(Exists(Group.objects.filter(requirements=OuterRef("pk"), faculty_id=fid)))
    gid = _int(params.get("f_group"))
    if gid is not None:
        qs = qs.filter(Exists(Group.objects.filter(requirements=OuterRef("pk"), pk=gid)))
    if with_assignment:
        assign = params.get("f_assign") or ""
        if assign == "unassigned":
            qs = qs.filter(workload__isnull=True)
        elif assign == "proposed":
            qs = qs.filter(workload__locked=False)
        elif assign == "locked":
            qs = qs.filter(workload__locked=True)
        elif assign == "assigned":
            qs = qs.filter(workload__isnull=False)
    return qs


def selection_groups(user, params):
    """Groups of the toolbar selection (``f_group`` / ``f_faculty``) inside the user's scope.

    None means "no group restriction" (a global user without any group filter); otherwise a list, possibly empty."""
    gid, fid = _int(params.get("f_group")), _int(params.get("f_faculty"))
    groups = scoped_groups(user)
    if gid is not None:
        groups = groups.filter(pk=gid)
    elif fid is not None:
        groups = groups.filter(faculty_id=fid)
    elif S.kind(user) == "all":
        return None
    return list(groups)


# ------------------------------------------------------------------------------------------ loads
def teacher_lessons(semester):
    """{teacher id: {"locked": lessons/week, "proposed": lessons/week}} for one semester."""
    out = defaultdict(lambda: {"locked": 0, "proposed": 0})
    rows = (Workload.objects.filter(requirement__semester=semester).values("teacher_id", "locked")
            .annotate(n=Sum(LESSONS)))
    for r in rows:
        out[r["teacher_id"]]["locked" if r["locked"] else "proposed"] = r["n"] or 0
    return out


def qualified_teachers(subject_id, kind):
    """Active teachers who may give this kind of session in this subject."""
    from apps.teachers.models import Teacher

    flag = QUALIFICATION_FLAG[kind]
    return Teacher.objects.filter(is_active=True, qualifications__subject_id=subject_id, **{f"qualifications__{flag}": True})


def unstaffable_keys():
    """{(subject id, kind)} for which at least one active qualified teacher exists (global fact, not scoped)."""
    from apps.teachers.models import TeacherSubject

    have = set()
    for kind, flag in QUALIFICATION_FLAG.items():
        ids = TeacherSubject.objects.filter(teacher__is_active=True, **{flag: True}).values_list("subject_id", flat=True)
        have |= {(sid, kind) for sid in ids}
    return have


def candidate_teachers(requirement, user):
    """Qualified, active, in-scope teachers for one requirement with their load in the requirement's semester.

    ``locked`` excludes this requirement itself, so re-picking the current teacher is not double counted. ``fits`` mirrors
    the rule ``assign_teacher`` enforces (locked lessons + this requirement <= weekly limit)."""
    loads = teacher_lessons(requirement.semester)
    current = Workload.objects.filter(requirement=requirement).first()
    need = requirement.lessons_per_week
    rows = []
    teachers = scoped_teachers(user, qualified_teachers(requirement.subject_id, requirement.kind)).select_related("department")
    for t in teachers.order_by("full_name"):
        load = loads[t.pk]
        locked = load["locked"] - (need if current and current.teacher_id == t.pk and current.locked else 0)
        proposed = load["proposed"] - (need if current and current.teacher_id == t.pk and not current.locked else 0)
        rows.append({"teacher": t, "locked": locked, "proposed": proposed, "limit": t.weekly_load,
                     "fits": locked + need <= t.weekly_load, "current": bool(current and current.teacher_id == t.pk)})
    return rows


# ------------------------------------------------------------------------------------------ requirement table
def base_table_queryset(user, semester):
    return (scoped_requirements(user, semester).select_related("subject__department", "workload__teacher")
            .prefetch_related("groups").order_by("subject__name", "kind", "id"))


def table_rows(requirements, unstaffable):
    """Presentation rows (plain dicts) for the page: groups chips, teacher cell, status."""
    rows = []
    for obj in requirements:
        names = sorted(g.name for g in obj.groups.all())
        w = getattr(obj, "workload", None)
        if w is None:
            state = "none"
        else:
            state = "locked" if w.locked else "proposed"
        rows.append({"obj": obj, "group_names": names[:MAX_CHIPS], "more_groups": max(0, len(names) - MAX_CHIPS),
                     "all_groups": ", ".join(names), "workload": w, "state": state,
                     "no_candidates": w is None and (obj.subject_id, obj.kind) not in unstaffable,
                     "editable": obj.source == LessonRequirement.Source.MANUAL})
    return rows


def summary(user, semester):
    """Header numbers of the requirements page (always for the whole semester inside the user's scope)."""
    qs = scoped_requirements(user, semester)
    agg = qs.aggregate(n=Count("id"), lessons=Sum(F("sessions_per_week") * F("block_size")))
    ids = list(qs.values_list("pk", flat=True))
    have = Workload.objects.filter(requirement_id__in=ids)
    unstaffable = unstaffable_keys()
    stuck = sum(1 for subject_id, kind in qs.filter(workload__isnull=True).values_list("subject_id", "kind")
                if (subject_id, kind) not in unstaffable)
    return {"total": agg["n"] or 0, "lessons": agg["lessons"] or 0, "locked": have.filter(locked=True).count(),
            "proposed": have.filter(locked=False).count(), "without_teacher": (agg["n"] or 0) - have.count(),
            "unstaffable": stuck}


# ------------------------------------------------------------------------------------------ report
def _state(total, limit):
    if total == 0:
        return "idle"
    if total > limit:
        return "over"
    if total >= 0.9 * limit:
        return "full"
    if total < 0.5 * limit:
        return "under"
    return "ok"


STATE_LABEL = {"idle": gettext_lazy("No lessons"), "over": gettext_lazy("Over limit"), "full": gettext_lazy("Almost full"),
               "under": gettext_lazy("Under-loaded"), "ok": gettext_lazy("Balanced")}


def teacher_report(user, semester):
    """One row per in-scope active teacher plus department totals, for the report page, chart and exports."""
    loads = teacher_lessons(semester)
    counts = dict(Workload.objects.filter(requirement__semester=semester).values_list("teacher_id").annotate(c=Count("id")))
    teachers = scoped_teachers(user).filter(is_active=True).select_related("department__faculty").order_by(
        "department__faculty__name", "department__name", "full_name")
    rows = []
    for t in teachers:
        locked, proposed = loads[t.pk]["locked"], loads[t.pk]["proposed"]
        total = locked + proposed
        pct = round(total * 100 / t.weekly_load) if t.weekly_load else (0 if total == 0 else None)
        state = _state(total, t.weekly_load)
        rows.append({"teacher": t, "department": t.department, "locked": locked, "proposed": proposed, "total": total,
                     "limit": t.weekly_load, "percent": pct, "bar": min(100, pct or (100 if total else 0)), "state": state,
                     "state_label": str(STATE_LABEL[state]), "requirements": counts.get(t.pk, 0)})
    departments = []
    by_dep = {}
    for r in rows:
        d = by_dep.get(r["department"].pk)
        if d is None:
            d = by_dep[r["department"].pk] = {"department": r["department"], "rows": [], "locked": 0, "proposed": 0, "limit": 0}
            departments.append(d)
        d["rows"].append(r)
        d["locked"] += r["locked"]
        d["proposed"] += r["proposed"]
        d["limit"] += r["limit"]
    for d in departments:
        d["total"] = d["locked"] + d["proposed"]
        d["percent"] = round(d["total"] * 100 / d["limit"]) if d["limit"] else 0
    return {"rows": rows, "departments": departments,
            "totals": {"teachers": len(rows), "locked": sum(r["locked"] for r in rows), "proposed": sum(r["proposed"] for r in rows),
                       "over": sum(1 for r in rows if r["state"] == "over"), "idle": sum(1 for r in rows if r["state"] == "idle")}}


def chart_rows(report, limit=25):
    """The busiest teachers (by utilisation) for the bar chart; the table below always lists everybody."""
    busy = [r for r in report["rows"] if r["total"] or r["limit"]]
    busy.sort(key=lambda r: (-(r["total"] / r["limit"] if r["limit"] else 99), -r["total"], r["teacher"].full_name))
    return [{"label": r["teacher"].full_name, "locked": r["locked"], "proposed": r["proposed"], "limit": r["limit"]} for r in busy[:limit]]


def requirements_without_qualified_teacher(user, semester):
    """Requirements nobody active is qualified for: the generator cannot place them (early infeasibility warning)."""
    have = unstaffable_keys()
    qs = scoped_requirements(user, semester).select_related("subject").prefetch_related("groups").order_by("subject__name", "kind", "id")
    return [{"obj": r, "groups": ", ".join(sorted(g.name for g in r.groups.all()))} for r in qs if (r.subject_id, r.kind) not in have]
