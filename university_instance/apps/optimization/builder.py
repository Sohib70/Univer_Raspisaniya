"""Database -> engine ``Problem`` (the only place where the optimiser meets the ORM).

Scope of a run
--------------
``group_ids=None`` schedules every requirement of the semester. With a group selection, every requirement that has at
least one selected group is included **with all its groups** (a joint lecture stream is never cut in half); those groups
form the *affected* set. If a ``base`` version is given, its sessions that touch no affected group stay as they are: they
become fixed busy time for teachers and rooms (and use up part of a teacher's weekly load), and the new version is the new
sessions PLUS those untouched ones (see ``optimization.services``).

Room rule (mirrors the validator, written independently there): a requirement uses the room type set on the subject for
its kind; without one, laboratories need a laboratory room and every other kind needs a non-laboratory room. Capacity must
cover all groups of the requirement together.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from django.db.models import Prefetch
from django.utils.translation import gettext as _

from apps.scheduling.grid import load_grid

from . import engine as E

KIND_FLAG = {"lecture": "can_lecture", "practice": "can_practice", "lab": "can_lab"}
KIND_ROOM_TYPE = {"lecture": "lecture_room_type_id", "practice": "practice_room_type_id", "lab": "lab_room_type_id"}


@dataclass
class Built:
    problem: E.Problem
    requirements: dict                 # engine req id -> LessonRequirement
    affected_group_ids: list           # groups whose lessons this run (re)creates
    fixed: list = field(default_factory=list)   # LessonSession rows of the base version that stay untouched
    notes: list = field(default_factory=list)


def engine_grid(grid=None):
    grid = grid or load_grid()
    slots = grid.slots
    return E.Grid(days=tuple(grid.days), slots=tuple(slots), breaks=tuple(grid.breaks[s] for s in slots[:-1]),
                  long_after=frozenset(i for i, s in enumerate(slots[:-1]) if grid.is_long_after(s)))


def build_problem(semester, group_ids=None, *, base=None, max_group_daily=None) -> Built:
    from apps.buildings.models import Building, BuildingTransfer
    from apps.classrooms.models import Classroom
    from apps.core.models import InstanceSettings
    from apps.groups.models import Group
    from apps.scheduling.models import LessonSession
    from apps.teachers.models import Teacher, TeacherSlot, TeacherSubject
    from apps.workloads.models import LessonRequirement

    cfg = InstanceSettings.load()
    grid = load_grid()
    egrid = engine_grid(grid)
    working = frozenset(grid.days)

    qs = (LessonRequirement.objects.filter(semester=semester).select_related("subject", "workload")
          .prefetch_related(Prefetch("groups", queryset=Group.objects.order_by("name"))))
    if group_ids is not None:
        qs = qs.filter(groups__in=list(group_ids)).distinct()
    reqs = list(qs.order_by("id"))
    notes = []

    # ---- groups
    group_pks = {g.pk for r in reqs for g in r.groups.all()}
    groups = {g.pk: E.Group(g.pk, g.name, g.student_count, frozenset(g.class_days or []) & working)
              for g in Group.objects.filter(pk__in=group_pks)}

    # ---- teachers
    qualified = {}                                            # (subject, kind) -> [teacher ids]
    for q in TeacherSubject.objects.filter(teacher__is_active=True):
        for kind, flag in KIND_FLAG.items():
            if getattr(q, flag):
                qualified.setdefault((q.subject_id, kind), []).append(q.teacher_id)
    locked = {r.pk: r.workload.teacher_id for r in reqs if getattr(r, "workload", None) and r.workload.locked}
    cand_ids = {}
    for r in reqs:
        cand_ids[r.pk] = [locked[r.pk]] if r.pk in locked else sorted(set(qualified.get((r.subject_id, r.kind), [])))
    teacher_pks = {t for ids in cand_ids.values() for t in ids}
    slots = {}
    for ts in TeacherSlot.objects.filter(teacher_id__in=teacher_pks):
        slots.setdefault(ts.teacher_id, {"unavailable": set(), "preferred": set()})[ts.kind].add((ts.weekday, ts.slot_number))
    teachers = {}
    for t in Teacher.objects.filter(pk__in=teacher_pks):
        sl = slots.get(t.pk, {"unavailable": set(), "preferred": set()})
        teachers[t.pk] = E.Teacher(t.pk, t.full_name, t.weekly_load, t.max_daily_lessons, frozenset(t.work_days or []) & working,
                                   t.work_from_slot, t.work_to_slot, frozenset(sl["unavailable"]), frozenset(sl["preferred"]))

    # ---- rooms
    room_rows = list(Classroom.objects.filter(status="active").select_related("room_type", "building").prefetch_related("unavailable_slots"))
    rooms = {r.pk: E.Room(r.pk, str(r), r.capacity, r.room_type.is_lab, r.building_id,
                          frozenset((u.weekday, u.slot_number) for u in r.unavailable_slots.all())) for r in room_rows}
    room_type = {r.pk: r.room_type_id for r in room_rows}

    # ---- fixed lessons of the base version (groups untouched by this run)
    affected = sorted(group_pks)
    fixed = []
    if base is not None and group_ids is not None:
        keep = [s for s in base.sessions.prefetch_related("groups") if not ({g.pk for g in s.groups.all()} & group_pks)]
        fixed = keep
        extra_t, extra_r, used = {}, {}, {}
        for s in keep:
            cells = {(s.weekday, s.start_slot + k) for k in range(s.span)}
            extra_t.setdefault(s.teacher_id, set()).update(cells)
            extra_r.setdefault(s.classroom_id, set()).update(cells)
            used[s.teacher_id] = used.get(s.teacher_id, 0) + s.span
        for tid, cells in extra_t.items():
            if tid in teachers:
                t = teachers[tid]
                t.unavailable = frozenset(t.unavailable | cells)
                t.weekly_load = max(0, t.weekly_load - used[tid])
        for rid, cells in extra_r.items():
            if rid in rooms:
                rooms[rid].blocked = frozenset(rooms[rid].blocked | cells)
        if keep:
            notes.append(_("%(n)s lesson(s) of groups outside the selection stay as they are and block their teachers and rooms.") % {"n": len(keep)})

    # ---- requirements
    ereqs, by_id = [], {}
    for r in reqs:
        gids = tuple(g.pk for g in r.groups.all())
        size = sum(groups[g].size for g in gids)
        need_type = getattr(r.subject, KIND_ROOM_TYPE[r.kind])
        if need_type is not None:
            allowed = [rid for rid, rt in room_type.items() if rt == need_type]
        elif r.kind == "lab":
            allowed = [rid for rid, room in rooms.items() if room.is_lab]
        else:
            allowed = [rid for rid, room in rooms.items() if not room.is_lab]
        allowed = tuple(rid for rid in allowed if rooms[rid].capacity >= size)
        label = f"{r.subject.code} {r.kind} · {', '.join(groups[g].label for g in gids)}"
        ereqs.append(E.Requirement(id=r.pk, label=label, subject_id=r.subject_id, kind=r.kind, group_ids=gids,
                                   sessions=r.sessions_per_week, block=r.block_size,
                                   teacher_ids=tuple(t for t in cand_ids[r.pk] if t in teachers), teacher_locked=r.pk in locked,
                                   room_ids=allowed))
        by_id[r.pk] = r

    transfers = {frozenset((t.from_building_id, t.to_building_id)): t.minutes for t in BuildingTransfer.objects.all()}
    problem = E.Problem(grid=egrid, groups=groups, teachers=teachers, rooms=rooms, requirements=ereqs,
                        room_campus=dict(Building.objects.values_list("pk", "campus_id")), transfers=transfers,
                        default_building_transfer=cfg.default_building_transfer_minutes,
                        default_campus_transfer=cfg.default_campus_transfer_minutes,
                        max_group_daily=max_group_daily or cfg.max_group_daily_lessons,
                        parallel_ratio=cfg.max_parallel_same_subject_ratio)
    return Built(problem=problem, requirements=by_id, affected_group_ids=affected, fixed=fixed, notes=notes)
