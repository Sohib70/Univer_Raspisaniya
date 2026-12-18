"""Pre-solve diagnostics: certain-to-fail situations explained in plain words BEFORE the solver spends its time budget.

Pure python on an engine ``Problem`` (no database). Every finding is ``{"code", "severity", "message", ...}``:

* ``error``   - the requirement can never be placed as configured (no teacher, no room, no start time, overloaded person);
* ``warning`` - tight but not impossible (utilisation > 90 %).

When the solver later reports INFEASIBLE / leaves lessons unplaced, these messages tell the planner what to change.
"""
from __future__ import annotations

import math
from collections import defaultdict

from django.utils.translation import gettext as _

from apps.core.i18n import multilingual
from apps.scheduling.validator import kind_name


def _cell_count(problem, teacher):
    g = problem.grid
    n = 0
    for wd in g.days:
        if wd not in teacher.days:
            continue
        for slot in g.slots:
            if teacher.from_slot is not None and slot < teacher.from_slot:
                continue
            if teacher.to_slot is not None and slot > teacher.to_slot:
                continue
            if (wd, slot) in teacher.unavailable:
                continue
            n += 1
    return n


def diagnose(problem) -> list:
    out = []
    g = problem.grid
    ns = g.ns

    def add(severity, code, message, **extra):
        texts = multilingual(message)          # stored with the finding: shown later in the reader's own language
        out.append({"code": code, "severity": severity, "message": texts.pop("en"), "i18n": texts, **extra})

    # ---- per requirement
    for req in problem.requirements:
        groups = [problem.groups[x] for x in req.group_ids]
        size = sum(x.size for x in groups)
        if not req.teacher_ids:
            add("error", "NO_TEACHER", lambda: _("%(requirement)s: no active teacher is qualified for this %(kind)s session.") % {"requirement": req.label, "kind": kind_name(req.kind)}, req_id=req.id)
        if not req.room_ids:
            fits_type = max((r.capacity for r in problem.rooms.values() if r.is_lab == (req.kind == "lab")), default=0)
            add("error", "NO_ROOM", lambda: _("%(requirement)s: no suitable classroom for %(size)s students (largest matching room seats %(fits_type)s).") % {"requirement": req.label, "size": size, "fits_type": fits_type}, req_id=req.id)
        days = set(g.days)
        for x in groups:
            days &= set(x.days)
        if not days:
            add("error", "NO_COMMON_DAY", lambda: _("%(requirement)s: the groups share no study day.") % {"requirement": req.label}, req_id=req.id)
        elif req.block > min(ns, problem.max_group_daily):
            add("error", "BLOCK_TOO_LONG", lambda: _("%(requirement)s: a block of %(block)s lessons does not fit a day.") % {"requirement": req.label, "block": req.block}, req_id=req.id)
        elif req.sessions * req.block > len(days) * min(ns, problem.max_group_daily):
            add("error", "TOO_MANY_LESSONS", lambda: _("%(requirement)s: %(value)s lessons a week do not fit %(count)s study day(s).") % {"requirement": req.label, "value": req.sessions * req.block, "count": len(days)}, req_id=req.id)

    # ---- teachers whose assignment is forced (locked or the only candidate)
    forced = defaultdict(int)
    for req in problem.requirements:
        if len(req.teacher_ids) == 1:
            forced[req.teacher_ids[0]] += req.sessions * req.block
    for tid, lessons in forced.items():
        t = problem.teachers[tid]
        free = _cell_count(problem, t)
        if lessons > t.weekly_load:
            add("error", "TEACHER_OVERLOAD", lambda: _("%(teacher)s must teach %(lessons)s lessons a week (only qualified/assigned teacher) but the weekly limit is %(weekly_load)s.") % {"teacher": t.label, "lessons": lessons, "weekly_load": t.weekly_load}, teacher_id=tid)
        elif lessons > free:
            add("error", "TEACHER_NO_TIME", lambda: _("%(teacher)s must teach %(lessons)s lessons but is available for only %(free)s lesson slots a week.") % {"teacher": t.label, "lessons": lessons, "free": free},
                teacher_id=tid)
        elif lessons >= 0.9 * min(t.weekly_load, free) and lessons > 4:
            add("warning", "TEACHER_TIGHT", lambda: _("%(teacher)s: %(lessons)s of %(min)s possible lessons - little room to move.") % {"teacher": t.label, "lessons": lessons, "min": min(t.weekly_load, free)},
                teacher_id=tid)

    # ---- groups
    per_group = defaultdict(int)
    for req in problem.requirements:
        for gid in req.group_ids:
            per_group[gid] += req.sessions * req.block
    for gid, lessons in per_group.items():
        grp = problem.groups[gid]
        cap = len([d for d in g.days if d in grp.days]) * min(ns, problem.max_group_daily)
        if lessons > cap:
            add("error", "GROUP_OVERLOAD", lambda: _("%(group)s: %(lessons)s lessons a week but at most %(cap)s fit (%(count)s day(s) x %(min)s lessons).") % {"group": grp.label, "lessons": lessons, "cap": cap, "count": len(grp.days), "min": min(ns, problem.max_group_daily)}, group_id=gid)
        elif cap and lessons >= 0.9 * cap:
            add("warning", "GROUP_TIGHT", lambda: _("%(group)s: %(lessons)s of %(cap)s possible lessons a week.") % {"group": grp.label, "lessons": lessons, "cap": cap}, group_id=gid)

    # ---- rooms: lecture-hall and laboratory capacity as a whole
    for lab in (False, True):
        demand = sum(r.sessions * r.block for r in problem.requirements if (r.kind == "lab") == lab and r.room_ids)
        supply = sum(1 for r in problem.rooms.values() if r.is_lab == lab) * len(g.days) * ns \
            - sum(len(r.blocked) for r in problem.rooms.values() if r.is_lab == lab)
        if demand > supply:
            if lab:
                add("error", "ROOMS_FULL", lambda: _("%(demand)s laboratory lessons a week but the laboratory rooms offer only %(supply)s lesson slots.")
                    % {"demand": demand, "supply": supply})
            else:
                add("error", "ROOMS_FULL", lambda: _("%(demand)s regular lessons a week but the regular rooms offer only %(supply)s lesson slots.")
                    % {"demand": demand, "supply": supply})
        elif supply and demand >= 0.9 * supply:
            percent = math.ceil(100 * demand / supply)
            if lab:
                add("warning", "ROOMS_TIGHT", lambda: _("Laboratory rooms are %(percent)s%% booked.") % {"percent": percent})
            else:
                add("warning", "ROOMS_TIGHT", lambda: _("Regular rooms are %(percent)s%% booked.") % {"percent": percent})
    return out
