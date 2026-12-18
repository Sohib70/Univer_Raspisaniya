"""Constructive heuristic (pure python): places the hardest sessions first and respects every hard rule of the model.

It is used as a STARTING SOLUTION (``AddHint``) for CP-SAT: a complete, feasible hint lets the solver improve immediately
instead of searching blindly for its first solution. If it cannot place everything it still returns what it placed;
CP-SAT repairs the rest. It never raises.
"""
import math
import random
import time as _time

from .engine import Placement, room_fit_cost, teacher_candidates


def _gap_after(positions):
    return (max(positions) - min(positions) + 1 - len(positions)) if len(positions) > 1 else 0


class _State:
    def __init__(self, problem, cands):
        self.pb, self.g, self.cands = problem, problem.grid, cands
        self.ns, self.nd = self.g.ns, self.g.nd
        self.wd_index = {wd: i for i, wd in enumerate(self.g.days)}
        self.slot_pos = {n: i for i, n in enumerate(self.g.slots)}
        self.gbusy = {}       # (group, cell) -> building id
        self.tbusy = {}
        self.rbusy = set()    # (room, cell)
        self.gday = {}        # (group, day idx) -> sorted positions
        self.tday = {}
        self.tweek = {}
        self.par = {}         # (subject, kind, cell) -> count
        self.reqdays = {}     # req id -> {day idx: count}
        self.subj_day = {}    # (group, subject, day idx) -> sessions
        self.tblocked = {}
        self.rblocked = {}
        for tid, t in problem.teachers.items():
            self.tblocked[tid] = {di * self.ns + p for di, wd in enumerate(self.g.days) for p, sl in enumerate(self.g.slots)
                                  if (wd not in t.days or (t.from_slot is not None and sl < t.from_slot)
                                      or (t.to_slot is not None and sl > t.to_slot) or (wd, sl) in t.unavailable)}
        for rid, r in problem.rooms.items():
            self.rblocked[rid] = {self.wd_index[wd] * self.ns + self.slot_pos[sl] for wd, sl in r.blocked
                                  if wd in self.wd_index and sl in self.slot_pos}

    def neighbours_ok(self, entity_busy, ent, cells, building):
        """Transfer rule (hard): the neighbouring lessons of the entity must be reachable within the break."""
        pb, ns = self.pb, self.ns
        first, last = cells[0], cells[-1]
        if first % ns > 0:
            b = entity_busy.get((ent, first - 1))
            if b is not None and b != building and pb.transfer_minutes(b, building) > self.g.breaks[first % ns - 1]:
                return False
        if last % ns < ns - 1:
            b = entity_busy.get((ent, last + 1))
            if b is not None and b != building and pb.transfer_minutes(b, building) > self.g.breaks[last % ns]:
                return False
        return True


def _plan(state, req, starts_cache, cap_days, size, tid, parallel_cap, relax_days, rnd):
    """Best (score, start, room) for one session of ``req`` with teacher ``tid`` or None."""
    pb, ns, g = state.pb, state.ns, state.g
    teacher = pb.teachers[tid]
    best = None
    used_days = state.reqdays.get(req.id, {})
    tcap_week = teacher.weekly_load - state.tweek.get(tid, 0)
    if tcap_week < req.block:
        return None
    for di, p in starts_cache:
        cells = [di * ns + p + q for q in range(req.block)]
        if any(c in state.tblocked[tid] for c in cells):
            continue
        if not relax_days and used_days.get(di, 0) >= cap_days:
            continue
        ok = True
        for gid in req.group_ids:
            if any((gid, c) in state.gbusy for c in cells) or len(state.gday.get((gid, di), ())) + req.block > pb.max_group_daily:
                ok = False
                break
        if not ok:
            continue
        if any((tid, c) in state.tbusy for c in cells) or len(state.tday.get((tid, di), ())) + req.block > teacher.max_daily:
            continue
        if parallel_cap is not None and any(state.par.get((req.subject_id, req.kind, c), 0) >= parallel_cap for c in cells):
            continue
        # room: smallest sufficient room that is free, reachable (transfer) for all entities
        room_choice = None
        for rid in req.room_ids:
            room = pb.rooms.get(rid)
            if room is None or any((rid, c) in state.rbusy or c in state.rblocked[rid] for c in cells):
                continue
            b = room.building_id
            if not state.neighbours_ok(state.tbusy, tid, cells, b):
                continue
            if not all(state.neighbours_ok(state.gbusy, gid, cells, b) for gid in req.group_ids):
                continue
            key = (room_fit_cost(room.capacity, size), room.capacity, rid)
            if room_choice is None or key < room_choice[0]:
                room_choice = (key, rid)
        if room_choice is None:
            continue
        # soft score (lower is better)
        score = p * 1.0
        for gid in req.group_ids:
            day = state.gday.get((gid, di), [])
            score += 10 * (_gap_after(day + [p + q for q in range(req.block)]) - _gap_after(day)) + 3 * len(day)
            score += 4 * state.subj_day.get((gid, req.subject_id, di), 0)
        tday = state.tday.get((tid, di), [])
        score += 6 * (_gap_after(tday + [p + q for q in range(req.block)]) - _gap_after(tday))
        score += room_choice[0][0] * 0.5 + rnd.random() * 0.01
        if best is None or score < best[0]:
            best = (score, (di, p), room_choice[1])
    return best


def construct(problem, *, seed=1, max_candidates=4, time_budget=5.0, tries=4):
    """Returns (placements, unplaced) for the best of a few randomised attempts. ``unplaced`` = [(req_id, index)]."""
    cands = teacher_candidates(problem, max_candidates)
    best = None
    deadline = _time.monotonic() + time_budget
    for attempt in range(tries):
        try:
            result = _attempt(problem, cands, random.Random(seed * 1000 + attempt))
        except Exception:  # noqa: BLE001 - a heuristic must never break the solve
            continue
        if best is None or len(result[1]) < len(best[1]):
            best = result
        if not best[1] or _time.monotonic() > deadline:
            break
    return best or ([], [])


def _attempt(problem, cands, rnd):
    pb = problem
    st = _State(pb, cands)
    g, ns = pb.grid, pb.grid.ns
    reqs = {r.id: r for r in pb.requirements}
    # per-requirement facts
    info = {}
    for req in pb.requirements:
        groups = [pb.groups[x] for x in req.group_ids]
        days_ok = set(g.days)
        for grp in groups:
            days_ok &= set(grp.days)
        starts = [(di, p) for di, wd in enumerate(g.days) if wd in days_ok
                  for p in range(0, ns - req.block + 1)
                  if not any(q in g.long_after for q in range(p, p + req.block - 1))]
        days = sorted({s[0] for s in starts})
        info[req.id] = {"starts": starts, "size": sum(x.size for x in groups),
                        "cap_days": math.ceil(req.sessions / max(1, len(days))),
                        "options": len(starts) * max(1, len(req.room_ids)) * max(1, len(cands[req.id]))}
    # subject+kind parallel caps (streams exempt)
    keycount = {}
    for req in pb.requirements:
        if not req.stream:
            keycount.setdefault((req.subject_id, req.kind), set()).update(req.group_ids)
    par_cap = {k: max(1, math.ceil(pb.parallel_ratio * len(v))) if len(v) >= 2 else None for k, v in keycount.items()}

    order = sorted(pb.requirements, key=lambda r: (info[r.id]["options"] / max(1, r.sessions), -r.block, -len(r.group_ids),
                                                   -info[r.id]["size"], rnd.random()))
    chosen_teacher, placements, unplaced = {}, [], []
    for req in order:
        meta = info[req.id]
        pcap = par_cap.get((req.subject_id, req.kind)) if not req.stream else None
        for k in range(req.sessions):
            plan, tid = None, chosen_teacher.get(req.id)
            for relax in (False, True):
                options = [tid] if tid is not None else sorted(
                    cands[req.id], key=lambda t: (st.tweek.get(t, 0), rnd.random()))
                scored = []
                for t in options:
                    p = _plan(st, req, meta["starts"], meta["cap_days"], meta["size"], t, pcap, relax, rnd)
                    if p is not None:
                        scored.append((p[0] + 0.05 * st.tweek.get(t, 0), t, p))
                if scored:
                    _, tid, plan = min(scored, key=lambda s: (s[0], s[1]))
                    break
            if plan is None:
                unplaced.append((req.id, k))
                continue
            chosen_teacher.setdefault(req.id, tid)
            _, (di, p), rid = plan
            cells = [di * ns + p + q for q in range(req.block)]
            b = pb.rooms[rid].building_id
            for c in cells:
                for gid in req.group_ids:
                    st.gbusy[(gid, c)] = b
                st.tbusy[(tid, c)] = b
                st.rbusy.add((rid, c))
                st.par[(req.subject_id, req.kind, c)] = st.par.get((req.subject_id, req.kind, c), 0) + 1
            for gid in req.group_ids:
                st.gday.setdefault((gid, di), []).extend(p + q for q in range(req.block))
                st.subj_day[(gid, req.subject_id, di)] = st.subj_day.get((gid, req.subject_id, di), 0) + 1
            st.tday.setdefault((tid, di), []).extend(p + q for q in range(req.block))
            st.tweek[tid] = st.tweek.get(tid, 0) + req.block
            st.reqdays.setdefault(req.id, {})[di] = st.reqdays.get(req.id, {}).get(di, 0) + 1
            placements.append(Placement(req.id, k, g.days[di], g.slots[p], req.block, rid, tid))
    return placements, unplaced
