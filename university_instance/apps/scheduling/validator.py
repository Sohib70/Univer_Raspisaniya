"""Independent timetable validator.

It re-checks EVERY hard rule of a timetable from the stored lessons only. It deliberately imports nothing from
``apps.optimization`` (no solver, no model builder): a bug in the optimiser can therefore never hide itself here. The
same function validates generator output, manual edits and approvals, so "valid" means one thing everywhere.

Layout
------
* ``VContext``  - reference data (teachers, rooms, groups, requirements, grid, travel times), loaded once.
* ``VSession``  - one scheduled lesson as plain data.
* ``check(ctx, sessions)`` - pure function -> ``Report`` (errors, warnings, metrics). Unit-testable without a database.
* ``load_context`` / ``load_sessions`` - the only parts that touch the ORM.

Hard rules (errors, see ``CODES``)
-----------------------------------
 1 teacher clash   2 group clash   3 room clash   4 room capacity   5 teacher qualification   6 laboratory / room type
 7 lesson duration (block size, no block across the long break)   8 teacher availability (days, hours, busy slots)
 9 weekly / daily load limits   10 group clash (same check as 2)   11 travel time between buildings / campuses
12 required lessons present (none missing, none extra)   + group study days, locked teacher, parallel-group limit.
Warnings (never block): several sessions of one requirement on the same day, one requirement taught by several teachers.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from apps.core.i18n import english, multilingual
from apps.core.models import WEEKDAY_NAMES

from .grid import GridInfo, load_grid
from django.utils.translation import gettext as _, gettext_lazy, gettext_noop

KIND_NAMES = {"lecture": gettext_lazy("lecture"), "practice": gettext_lazy("practice"), "lab": gettext_lazy("lab")}


def kind_name(kind):
    """Session kind as a word in the current language ('lecture', 'practice', 'lab')."""
    return str(KIND_NAMES.get(kind, kind))


CODES = {
    "TEACHER_CLASH": gettext_noop("Teacher in two lessons at once"),
    "GROUP_CLASH": gettext_noop("Group in two lessons at once"),
    "ROOM_CLASH": gettext_noop("Classroom used by two lessons at once"),
    "ROOM_CAPACITY": gettext_noop("Classroom too small"),
    "ROOM_TYPE": gettext_noop("Wrong classroom type"),
    "ROOM_UNAVAILABLE": gettext_noop("Classroom not available"),
    "TEACHER_NOT_QUALIFIED": gettext_noop("Teacher not qualified for the subject"),
    "SLOT_INVALID": gettext_noop("Lesson outside the timetable grid"),
    "BLOCK_INVALID": gettext_noop("Wrong lesson duration"),
    "TEACHER_UNAVAILABLE": gettext_noop("Teacher not available at this time"),
    "GROUP_DAY_OFF": gettext_noop("Group has no classes on this day"),
    "TEACHER_WEEKLY_LOAD": gettext_noop("Teacher weekly load exceeded"),
    "TEACHER_DAILY_LOAD": gettext_noop("Teacher daily limit exceeded"),
    "GROUP_DAILY_LOAD": gettext_noop("Group daily limit exceeded"),
    "TRANSFER_TIME": gettext_noop("Not enough time to change building"),
    "SESSIONS_MISSING": gettext_noop("Required lessons are not scheduled"),
    "SESSIONS_EXTRA": gettext_noop("More lessons than required"),
    "GROUP_MISMATCH": gettext_noop("Lesson groups differ from the requirement"),
    "TEACHER_LOCKED_MISMATCH": gettext_noop("Another teacher than the assigned one"),
    "PARALLEL_LIMIT": gettext_noop("Too many groups have this subject at the same time"),
    "REQ_SAME_DAY": gettext_noop("Several sessions of one requirement on the same day"),
    "TEACHER_INCONSISTENT": gettext_noop("One requirement is taught by different teachers"),
    "NO_REQUIREMENT": gettext_noop("Lesson is not linked to a requirement"),
}


# ------------------------------------------------------------------------------------------------ data
@dataclass(frozen=True)
class VSession:
    id: int
    req_id: Optional[int]
    subject_id: int
    kind: str
    teacher_id: int
    room_id: int
    group_ids: tuple
    day: int
    start: int
    span: int

    @property
    def end(self):
        return self.start + self.span - 1

    def cells(self):
        return [(self.day, s) for s in range(self.start, self.start + self.span)]


@dataclass
class VTeacher:
    id: int
    name: str
    weekly_load: int
    max_daily: int
    days: frozenset
    from_slot: Optional[int] = None
    to_slot: Optional[int] = None
    unavailable: frozenset = frozenset()
    preferred: frozenset = frozenset()
    qualified: frozenset = frozenset()       # {(subject_id, kind)}
    active: bool = True


@dataclass
class VRoom:
    id: int
    label: str
    capacity: int
    is_lab: bool
    room_type_id: Optional[int]
    building_id: int
    blocked: frozenset = frozenset()
    active: bool = True


@dataclass
class VGroup:
    id: int
    name: str
    size: int
    days: frozenset


@dataclass
class VSubject:
    id: int
    code: str
    name: str
    room_type: dict = field(default_factory=dict)    # kind -> required room type id (None = any suitable)


@dataclass
class VReq:
    id: int
    label: str
    subject_id: int
    kind: str
    group_ids: tuple
    sessions: int
    block: int
    locked_teacher_id: Optional[int] = None


@dataclass
class VContext:
    grid: GridInfo
    teachers: dict
    rooms: dict
    groups: dict
    subjects: dict
    requirements: dict
    building_campus: dict = field(default_factory=dict)
    transfers: dict = field(default_factory=dict)          # frozenset({b1, b2}) -> minutes
    default_building_transfer: int = 5
    default_campus_transfer: int = 30
    max_group_daily: int = 6
    parallel_ratio: float = 0.5

    def transfer_minutes(self, b1, b2):
        if b1 == b2:
            return 0
        explicit = self.transfers.get(frozenset((b1, b2)))
        if explicit is not None:
            return explicit
        same_campus = self.building_campus.get(b1) == self.building_campus.get(b2)
        return self.default_building_transfer if same_campus else self.default_campus_transfer

    def when(self, day, slot):
        t = self.grid.starts.get(slot)
        text = _("%(day)s lesson %(slot)s") % {"day": WEEKDAY_NAMES.get(day, day), "slot": slot}
        return text + (f" ({t:%H:%M})" if t else "")


def signature(issue):
    """Identity of an issue, used to tell *new* problems from old ones after an edit. The count of missing / extra lessons
    of a requirement is identified by the requirement alone (its list of lessons changes whenever one is added)."""
    if issue["code"] in ("SESSIONS_MISSING", "SESSIONS_EXTRA"):
        return (issue["code"], (), issue.get("key", ""))
    return (issue["code"], tuple(issue["sessions"]), issue.get("key", ""))


@dataclass
class Report:
    errors: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    metrics: dict = field(default_factory=dict)

    @property
    def ok(self):
        return not self.errors

    def signatures(self):
        return {signature(e) for e in self.errors}


class _Issues:
    def __init__(self):
        self.errors, self.warnings, self._seen = [], [], set()

    def add(self, severity, code, message, sessions=(), key=""):
        sig = (code, tuple(sorted(sessions)), key)
        if sig in self._seen:
            return
        self._seen.add(sig)
        item = {"code": code, "severity": severity, "title": english(CODES[code]), "message": "", "sessions": sorted(sessions), "key": key}
        if callable(message):
            texts = multilingual(message)
            item["message"] = texts.pop("en")
            item["i18n"] = texts                      # the same text in the other interface languages
        else:
            item["message"] = message
        (self.errors if severity == "error" else self.warnings).append(item)

    def error(self, code, message, sessions=(), key=""):
        self.add("error", code, message, sessions, key)

    def warn(self, code, message, sessions=(), key=""):
        self.add("warning", code, message, sessions, key)


# ------------------------------------------------------------------------------------------------ the check
def check(ctx: VContext, sessions) -> Report:
    sessions = list(sessions)
    out = _Issues()
    by_id = {s.id: s for s in sessions}
    grid = ctx.grid

    def tname(tid):
        t = ctx.teachers.get(tid)
        return t.name if t else _("teacher #%(id)s") % {"id": tid}

    def gname(gid):
        g = ctx.groups.get(gid)
        return g.name if g else _("group #%(id)s") % {"id": gid}

    def rname(rid):
        r = ctx.rooms.get(rid)
        return r.label if r else _("room #%(id)s") % {"id": rid}

    def sname(s):
        sub = ctx.subjects.get(s.subject_id)
        return f"{sub.code if sub else s.subject_id} {kind_name(s.kind)} ({', '.join(gname(g) for g in s.group_ids)})"

    # ---- per-session rules -------------------------------------------------------------------------
    for s in sessions:
        req = ctx.requirements.get(s.req_id) if s.req_id else None
        teacher, room = ctx.teachers.get(s.teacher_id), ctx.rooms.get(s.room_id)
        if s.req_id is None or req is None:
            out.warn("NO_REQUIREMENT", lambda: _("%(lesson)s at %(when)s is not linked to a lesson requirement.") % {"lesson": sname(s), "when": ctx.when(s.day, s.start)}, [s.id])

        # grid + duration (rules 7)
        if s.day not in grid.days or any(not grid.has_slot(c[1]) for c in s.cells()):
            out.error("SLOT_INVALID", lambda: _("%(lesson)s is placed outside the timetable (%(when)s, %(span)s lesson(s)).") % {"lesson": sname(s), "when": ctx.when(s.day, s.start), "span": s.span}, [s.id])
            continue                                      # nothing else can be judged reliably
        if req is not None and s.span != req.block:
            out.error("BLOCK_INVALID", lambda: _("%(lesson)s lasts %(span)s lesson(s) but must last %(block)s.") % {"lesson": sname(s), "span": s.span, "block": req.block}, [s.id], "span")
        if not grid.block_ok(s.start, s.span):
            out.error("BLOCK_INVALID", lambda: _("%(lesson)s at %(when)s runs across the long break.") % {"lesson": sname(s), "when": ctx.when(s.day, s.start)}, [s.id], "break")

        # groups: size, study days, linkage
        total = 0
        for gid in s.group_ids:
            g = ctx.groups.get(gid)
            if g is None:
                continue
            total += g.size
            if s.day not in g.days:
                out.error("GROUP_DAY_OFF", lambda: _("%(name)s has no classes on %(day)s (%(lesson)s).") % {"name": g.name, "day": WEEKDAY_NAMES.get(s.day, s.day), "lesson": sname(s)}, [s.id], str(gid))
        if req is not None and set(s.group_ids) != set(req.group_ids):
            out.error("GROUP_MISMATCH", lambda: _("%(lesson)s is scheduled for other groups than the requirement lists.") % {"lesson": sname(s)}, [s.id])

        # room: capacity (4), type (6), availability
        if room is None:
            out.error("ROOM_UNAVAILABLE", lambda: _("%(lesson)s uses an unknown classroom.") % {"lesson": sname(s)}, [s.id])
        else:
            if room.capacity < total:
                out.error("ROOM_CAPACITY", lambda: _("%(room)s seats %(capacity)s but %(lesson)s has %(total)s students.") % {"room": rname(s.room_id), "capacity": room.capacity, "lesson": sname(s), "total": total}, [s.id])
            subject = ctx.subjects.get(s.subject_id)
            need_type = subject.room_type.get(s.kind) if subject else None
            if need_type is not None:
                ok = room.room_type_id == need_type
            else:
                ok = room.is_lab if s.kind == "lab" else not room.is_lab
            if not ok:
                def what(s=s, need_type=need_type):
                    if need_type is not None:
                        return _("the room type set for the subject")
                    return _("a laboratory room") if s.kind == "lab" else _("a regular (non-laboratory) room")
                out.error("ROOM_TYPE", lambda: _("%(lesson)s must be held in %(what)s, not in %(room)s.") % {"lesson": sname(s), "what": what(), "room": rname(s.room_id)}, [s.id])
            if not room.active:
                out.error("ROOM_UNAVAILABLE", lambda: _("%(room)s is not in service (%(lesson)s).") % {"room": rname(s.room_id), "lesson": sname(s)}, [s.id], "status")
            for c in s.cells():
                if c in room.blocked:
                    out.error("ROOM_UNAVAILABLE", lambda: _("%(room)s is not available at %(when)s (%(lesson)s).") % {"room": rname(s.room_id), "when": ctx.when(*c), "lesson": sname(s)}, [s.id], "slot")
                    break

        # teacher: qualification (5), availability (8)
        if teacher is None:
            out.error("TEACHER_NOT_QUALIFIED", lambda: _("%(lesson)s has an unknown teacher.") % {"lesson": sname(s)}, [s.id])
        else:
            if (s.subject_id, s.kind) not in teacher.qualified:
                out.error("TEACHER_NOT_QUALIFIED", lambda: _("%(name)s is not qualified to give %(kind)s sessions of %(lesson)s.") % {"name": teacher.name, "kind": kind_name(s.kind), "lesson": sname(s)}, [s.id])
            for c in s.cells():
                day, slot = c
                if (day not in teacher.days or (teacher.from_slot is not None and slot < teacher.from_slot)
                        or (teacher.to_slot is not None and slot > teacher.to_slot) or c in teacher.unavailable):
                    out.error("TEACHER_UNAVAILABLE", lambda: _("%(name)s is not available at %(when)s (%(lesson)s).") % {"name": teacher.name, "when": ctx.when(*c), "lesson": sname(s)}, [s.id])
                    break
        if req is not None and req.locked_teacher_id and s.teacher_id != req.locked_teacher_id:
            out.error("TEACHER_LOCKED_MISMATCH", lambda: _("%(lesson)s is assigned to %(teacher)s but taught by %(actual)s.") % {"lesson": sname(s), "teacher": tname(req.locked_teacher_id), "actual": tname(s.teacher_id)}, [s.id])

    # ---- clashes (1, 2, 3, 10) ---------------------------------------------------------------------
    def clashes(code, owners, label):
        occupied = defaultdict(list)                       # (owner, day, slot) -> [session ids]
        for s in sessions:
            for owner in owners(s):
                for day, slot in s.cells():
                    occupied[(owner, day, slot)].append(s.id)
        for (owner, day, slot), ids in occupied.items():
            if len(ids) > 1:
                names = "; ".join(sname(by_id[i]) for i in ids)
                out.error(code, lambda: _("%(owner)s has %(count)s lessons at %(when)s: %(names)s.") % {"owner": label(owner), "count": len(ids), "when": ctx.when(day, slot), "names": names}, ids, str(owner))

    clashes("TEACHER_CLASH", lambda s: (s.teacher_id,), tname)
    clashes("GROUP_CLASH", lambda s: s.group_ids, gname)
    clashes("ROOM_CLASH", lambda s: (s.room_id,), rname)

    # ---- loads (9) --------------------------------------------------------------------------------
    t_week, t_day, g_day = defaultdict(int), defaultdict(int), defaultdict(int)
    for s in sessions:
        t_week[s.teacher_id] += s.span
        t_day[(s.teacher_id, s.day)] += s.span
        for gid in s.group_ids:
            g_day[(gid, s.day)] += s.span
    for tid, n in t_week.items():
        t = ctx.teachers.get(tid)
        if t and n > t.weekly_load:
            ids = [s.id for s in sessions if s.teacher_id == tid]
            out.error("TEACHER_WEEKLY_LOAD", lambda: _("%(name)s teaches %(n)s lessons a week; the limit is %(weekly_load)s.") % {"name": t.name, "n": n, "weekly_load": t.weekly_load}, ids, str(tid))
    for (tid, day), n in t_day.items():
        t = ctx.teachers.get(tid)
        if t and n > t.max_daily:
            ids = [s.id for s in sessions if s.teacher_id == tid and s.day == day]
            out.error("TEACHER_DAILY_LOAD", lambda: _("%(name)s has %(n)s lessons on %(day)s; the daily limit is %(max_daily)s.") % {"name": t.name, "n": n, "day": WEEKDAY_NAMES.get(day, day), "max_daily": t.max_daily}, ids, f"{tid}:{day}")
    for (gid, day), n in g_day.items():
        if n > ctx.max_group_daily:
            ids = [s.id for s in sessions if gid in s.group_ids and s.day == day]
            out.error("GROUP_DAILY_LOAD", lambda: _("%(group)s has %(n)s lessons on %(day)s; the daily limit is %(max_group_daily)s.") % {"group": gname(gid), "n": n, "day": WEEKDAY_NAMES.get(day, day), "max_group_daily": ctx.max_group_daily}, ids, f"{gid}:{day}")

    # ---- required lessons present (12) ----------------------------------------------------------------
    per_req = defaultdict(list)
    for s in sessions:
        if s.req_id is not None:
            per_req[s.req_id].append(s)
    for rid, req in ctx.requirements.items():
        have = per_req.get(rid, [])
        ids = [s.id for s in have]
        if len(have) < req.sessions:
            out.error("SESSIONS_MISSING", lambda: _("%(requirement)s: %(missing)s of %(sessions)s weekly session(s) are not scheduled.") % {"requirement": req.label, "missing": req.sessions - len(have), "sessions": req.sessions}, ids, str(rid))
        elif len(have) > req.sessions:
            out.error("SESSIONS_EXTRA", lambda: _("%(requirement)s: %(count)s sessions scheduled but only %(sessions)s required.") % {"requirement": req.label, "count": len(have), "sessions": req.sessions}, ids, str(rid))
        teachers = {s.teacher_id for s in have}
        if len(teachers) > 1:
            out.warn("TEACHER_INCONSISTENT", lambda: _("%(requirement)s: taught by %(teachers)s.") % {"requirement": req.label, "teachers": ', '.join(sorted(tname(t) for t in teachers))}, ids, str(rid))
        days = defaultdict(list)
        for s in have:
            days[s.day].append(s.id)
        for day, dids in days.items():
            if len(dids) > 1 and len(grid.days) >= len(have):
                out.warn("REQ_SAME_DAY", lambda: _("%(requirement)s: %(count)s sessions on %(day)s.") % {"requirement": req.label, "count": len(dids), "day": WEEKDAY_NAMES.get(day, day)}, dids, str(day))

    # ---- parallel groups of one subject (stream lectures exempt) -------------------------------------------
    groups_of = defaultdict(set)
    for req in ctx.requirements.values():
        if len(req.group_ids) == 1:
            groups_of[(req.subject_id, req.kind)].update(req.group_ids)
    cells_of = defaultdict(list)
    for s in sessions:
        if len(s.group_ids) == 1:
            for c in s.cells():
                cells_of[(s.subject_id, s.kind, c)].append(s.id)
    for (subject_id, kind, (day, slot)), ids in cells_of.items():
        n = len(groups_of.get((subject_id, kind), ()))
        if n >= 2:
            cap = max(1, math.ceil(ctx.parallel_ratio * n))
            if len(ids) > cap:
                sub = ctx.subjects.get(subject_id)
                out.error("PARALLEL_LIMIT", lambda: _("%(count)s of %(total)s groups have %(subject)s %(kind)s at %(when)s; at most %(cap)s may.") % {
                    "count": len(ids), "total": n, "subject": sub.code if sub else subject_id, "kind": kind_name(kind),
                    "when": ctx.when(day, slot), "cap": cap}, ids, f"{subject_id}:{kind}:{day}:{slot}")

    # ---- travel between buildings (11) ---------------------------------------------------------------------------
    def travel(owner_sessions, label):
        for owner, items in owner_sessions.items():
            items.sort(key=lambda s: (s.day, s.start))
            for a, b in zip(items, items[1:]):
                if a.day != b.day or a.id == b.id or b.start <= a.end:
                    continue
                ra, rb = ctx.rooms.get(a.room_id), ctx.rooms.get(b.room_id)
                if ra is None or rb is None or ra.building_id == rb.building_id:
                    continue
                gap = _minutes(grid.starts[b.start]) - _minutes(grid.ends[a.end])
                need = ctx.transfer_minutes(ra.building_id, rb.building_id)
                if need > gap:
                    out.error("TRANSFER_TIME", lambda: _("%(owner)s needs %(need)s min to get from %(room)s to %(to_room)s but only has %(gap)s min (%(when)s -> lesson %(start)s).") % {"owner": label(owner), "need": need, "room": rname(a.room_id), "to_room": rname(b.room_id), "gap": gap, "when": ctx.when(a.day, a.end), "start": b.start}, [a.id, b.id], str(owner))

    by_group, by_teacher = defaultdict(list), defaultdict(list)
    for s in sessions:
        if s.day in grid.days and grid.has_slot(s.start) and grid.has_slot(s.end):
            by_teacher[s.teacher_id].append(s)
            for gid in s.group_ids:
                by_group[gid].append(s)
    travel(by_group, gname)
    travel(by_teacher, tname)

    return Report(errors=out.errors, warnings=out.warnings, metrics=_metrics(ctx, sessions, by_group, by_teacher))


def _minutes(t):
    return t.hour * 60 + t.minute


def _gaps(items):
    """Empty lessons between the first and last lesson of every day."""
    per_day = defaultdict(set)
    for s in items:
        per_day[s.day].update(range(s.start, s.end + 1))
    return sum(max(occ) - min(occ) + 1 - len(occ) for occ in per_day.values() if len(occ) > 1)


def _metrics(ctx, sessions, by_group, by_teacher):
    fills = []
    for s in sessions:
        room = ctx.rooms.get(s.room_id)
        size = sum(ctx.groups[g].size for g in s.group_ids if g in ctx.groups)
        if room and room.capacity:
            fills.append(min(1.0, size / room.capacity))
    pref_miss = 0
    for s in sessions:
        t = ctx.teachers.get(s.teacher_id)
        if t and t.preferred:
            pref_miss += sum(1 for c in s.cells() if c not in t.preferred)
    return {
        "sessions": len(sessions), "lessons": sum(s.span for s in sessions),
        "group_gaps": sum(_gaps(v) for v in by_group.values()), "teacher_gaps": sum(_gaps(v) for v in by_teacher.values()),
        "rooms_used": len({s.room_id for s in sessions}), "teachers_used": len({s.teacher_id for s in sessions}),
        "avg_room_fill_percent": round(100 * sum(fills) / len(fills)) if fills else 0, "teacher_preference_misses": pref_miss,
    }


# ------------------------------------------------------------------------------------------------ ORM loaders
def load_sessions(version):
    """Plain VSession objects of one stored version."""
    rows = version.sessions.prefetch_related("groups").all()
    return [VSession(id=r.pk, req_id=r.requirement_id, subject_id=r.subject_id, kind=r.kind, teacher_id=r.teacher_id,
                     room_id=r.classroom_id, group_ids=tuple(sorted(g.pk for g in r.groups.all())), day=r.weekday,
                     start=r.start_slot, span=r.span) for r in rows]


def load_context(semester, scope_group_ids=None, sessions=(), grid=None) -> VContext:
    """Reference data for ``semester``: requirements in scope (None = all) plus everything the sessions refer to."""
    from apps.classrooms.models import Classroom
    from apps.core.models import InstanceSettings
    from apps.buildings.models import Building, BuildingTransfer
    from apps.groups.models import Group
    from apps.subjects.models import Subject
    from apps.teachers.models import Teacher, TeacherSlot, TeacherSubject
    from apps.workloads.models import LessonRequirement

    cfg = InstanceSettings.load()
    grid = grid or load_grid()
    reqs_qs = LessonRequirement.objects.filter(semester=semester).select_related("subject", "workload").prefetch_related("groups")
    if scope_group_ids is not None:
        reqs_qs = reqs_qs.filter(groups__in=scope_group_ids).distinct()
    requirements, group_ids, subject_ids = {}, set(), set()
    for r in reqs_qs:
        gids = tuple(sorted(g.pk for g in r.groups.all()))
        w = getattr(r, "workload", None)
        requirements[r.pk] = VReq(id=r.pk, label=_("%(code)s %(kind)s (%(items)s)") % {"code": r.subject.code, "kind": r.kind, "items": ', '.join(sorted(g.name for g in r.groups.all()))},
                                  subject_id=r.subject_id, kind=r.kind, group_ids=gids, sessions=r.sessions_per_week,
                                  block=r.block_size, locked_teacher_id=w.teacher_id if (w and w.locked) else None)
        group_ids.update(gids)
        subject_ids.add(r.subject_id)
    teacher_ids, room_ids = set(), set()
    for s in sessions:
        group_ids.update(s.group_ids)
        subject_ids.add(s.subject_id)
        teacher_ids.add(s.teacher_id)
        room_ids.add(s.room_id)
    teacher_ids.update(r.locked_teacher_id for r in requirements.values() if r.locked_teacher_id)

    working = frozenset(grid.days)
    groups = {g.pk: VGroup(g.pk, g.name, g.student_count, frozenset(g.class_days or []) & working)
              for g in Group.objects.filter(pk__in=group_ids)}
    subjects = {s.pk: VSubject(s.pk, s.code, s.name, {"lecture": s.lecture_room_type_id, "practice": s.practice_room_type_id,
                                                      "lab": s.lab_room_type_id})
                for s in Subject.objects.filter(pk__in=subject_ids)}
    qualified = defaultdict(set)
    for q in TeacherSubject.objects.filter(teacher_id__in=teacher_ids):
        for kind, flag in (("lecture", q.can_lecture), ("practice", q.can_practice), ("lab", q.can_lab)):
            if flag:
                qualified[q.teacher_id].add((q.subject_id, kind))
    slots = defaultdict(lambda: {"unavailable": set(), "preferred": set()})
    for ts in TeacherSlot.objects.filter(teacher_id__in=teacher_ids):
        slots[ts.teacher_id][ts.kind].add((ts.weekday, ts.slot_number))
    teachers = {t.pk: VTeacher(t.pk, t.full_name, t.weekly_load, t.max_daily_lessons, frozenset(t.work_days or []) & working,
                               t.work_from_slot, t.work_to_slot, frozenset(slots[t.pk]["unavailable"]),
                               frozenset(slots[t.pk]["preferred"]), frozenset(qualified[t.pk]), t.is_active)
                for t in Teacher.objects.filter(pk__in=teacher_ids)}
    rooms = {r.pk: VRoom(r.pk, str(r), r.capacity, r.room_type.is_lab, r.room_type_id, r.building_id,
                         frozenset((u.weekday, u.slot_number) for u in r.unavailable_slots.all()), r.status == "active")
             for r in Classroom.objects.filter(pk__in=room_ids).select_related("building", "room_type").prefetch_related("unavailable_slots")}
    transfers = {frozenset((t.from_building_id, t.to_building_id)): t.minutes for t in BuildingTransfer.objects.all()}
    campus = dict(Building.objects.values_list("pk", "campus_id"))
    return VContext(grid=grid, teachers=teachers, rooms=rooms, groups=groups, subjects=subjects, requirements=requirements,
                    building_campus=campus, transfers=transfers, default_building_transfer=cfg.default_building_transfer_minutes,
                    default_campus_transfer=cfg.default_campus_transfer_minutes, max_group_daily=cfg.max_group_daily_lessons,
                    parallel_ratio=cfg.max_parallel_same_subject_ratio)


def validate_version(version) -> Report:
    """Validate a stored version against the live reference data."""
    sessions = load_sessions(version)
    ctx = load_context(version.schedule.semester, version.scope_group_ids, sessions)
    return check(ctx, sessions)
