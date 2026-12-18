"""CP-SAT timetable engine. PURE python + ortools: plain dataclasses in, plain dataclasses out (no Django, no DB).

Time model
----------
A *cell* is (weekday, lesson). With ``ns`` lessons per day and the working weekdays ``days`` the cell index is
``day_index * ns + position``. A session instance of a requirement with ``block`` consecutive lessons starts at a cell and
covers ``block`` cells of ONE day; it may not straddle a long break (``Grid.long_after``).

Decisions (per session instance ``i`` of a requirement)
  x[i][start]  exactly one start cell (a boolean per valid start)
  r[i][room]   exactly one room (boolean per allowed room)
  P[req][t]    exactly one teacher per REQUIREMENT (all its sessions share the teacher, like the Workload record)
Resource conflicts are cell based: for every (group | teacher, cell) at most one literal covering the cell is true; rooms
use optional interval variables + NoOverlap (blocked room cells are fixed intervals).

All objective terms are integers, minimised. See README.md for the list of weights.
"""
from __future__ import annotations

import math
import threading
import time as _time
from dataclasses import dataclass, field
from typing import Callable, Optional

from ortools.sat.python import cp_model

# --------------------------------------------------------------------------------------------- input
DEFAULT_WEIGHTS = {
    "group_gaps": 10,        # per empty lesson between two lessons of a group's day
    "teacher_gaps": 6,       # same for teachers
    "group_balance": 3,      # per lesson above the group's average daily load
    "subject_spread": 4,     # per extra session of the same subject on one day for a group
    "req_spread": 20,        # per extra session of one requirement on a day (only when spreading is not a hard rule)
    "teacher_preferred": 3,  # per lesson placed outside the teacher's preferred slots (teachers who set any)
    "earliness": 1,          # per lesson position of the start (compact, early days)
    "room_fit": 1,           # 0..10 per session: share of the room that stays empty
    "transfers": 5,          # per building change between consecutive lessons
    "teacher_balance": 4,    # per lesson of the busiest teacher among the interchangeable ones
    "unplaced": 10000,       # per session that stays unplaced (allow_unplaced mode only)
}
# multipliers applied to DEFAULT_WEIGHTS: variants rotate through these emphases
PROFILES = {
    "balanced": {},
    "compact_students": {"group_gaps": 3, "group_balance": 2, "subject_spread": 2, "earliness": 2},
    "compact_teachers": {"teacher_gaps": 3, "teacher_balance": 2, "earliness": 0},
}
PROFILE_ORDER = ("balanced", "compact_students", "compact_teachers")


@dataclass(frozen=True)
class Grid:
    days: tuple              # weekday numbers
    slots: tuple             # lesson numbers, consecutive, ascending
    breaks: tuple            # minutes between position p and p + 1  (len = len(slots) - 1)
    long_after: frozenset    # positions p whose boundary p | p+1 is a long break

    @property
    def ns(self):
        return len(self.slots)

    @property
    def nd(self):
        return len(self.days)


@dataclass
class Group:
    id: int
    label: str
    size: int
    days: frozenset          # weekdays with classes


@dataclass
class Teacher:
    id: int
    label: str
    weekly_load: int
    max_daily: int
    days: frozenset                  # weekdays the teacher works
    from_slot: Optional[int] = None  # lesson numbers (inclusive)
    to_slot: Optional[int] = None
    unavailable: frozenset = frozenset()   # {(weekday, lesson)}
    preferred: frozenset = frozenset()


@dataclass
class Room:
    id: int
    label: str
    capacity: int
    is_lab: bool
    building_id: int
    blocked: frozenset = frozenset()       # {(weekday, lesson)}


@dataclass
class Requirement:
    id: int
    label: str
    subject_id: int
    kind: str                        # lecture | practice | lab
    group_ids: tuple
    sessions: int
    block: int
    teacher_ids: tuple               # candidates (1 when locked)
    teacher_locked: bool
    room_ids: tuple                  # allowed rooms (capacity / type already applied)

    @property
    def stream(self):
        return len(self.group_ids) > 1


@dataclass
class Problem:
    grid: Grid
    groups: dict                     # id -> Group
    teachers: dict
    rooms: dict
    requirements: list
    room_campus: dict = field(default_factory=dict)       # building id -> campus id
    transfers: dict = field(default_factory=dict)         # frozenset({b1, b2}) -> minutes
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
        c1, c2 = self.room_campus.get(b1), self.room_campus.get(b2)
        return self.default_building_transfer if c1 == c2 else self.default_campus_transfer


@dataclass
class Params:
    time_limit: float = 30.0
    seed: int = 1
    workers: int = 1
    profile: str = "balanced"
    weights: dict = field(default_factory=dict)          # overrides applied BEFORE the profile multipliers
    allow_unplaced: bool = False
    spread_hard: bool = True
    max_teacher_candidates: int = 4
    relative_gap: float = 0.02
    hint: Optional[list] = None                          # list[Placement] used as a starting solution
    monitor: Optional[Callable[[dict], bool]] = None     # called ~1/s from a helper thread; return True to cancel
    monitor_cleanup: Optional[Callable[[], None]] = None  # runs in that helper thread when it ends
    monitor_interval: float = 1.0
    no_greedy: bool = False                              # skip the constructive starting solution


# -------------------------------------------------------------------------------------------- output
@dataclass
class Placement:
    req_id: int
    index: int          # 0-based session number inside the requirement
    day: int            # weekday number
    slot: int           # first lesson number
    span: int
    room_id: int
    teacher_id: int


@dataclass
class Result:
    status: str                       # OPTIMAL | FEASIBLE | INFEASIBLE | UNKNOWN
    objective: Optional[float] = None
    placements: list = field(default_factory=list)
    unplaced: list = field(default_factory=list)          # [(req_id, index)]
    wall_time: float = 0.0
    cancelled: bool = False
    breakdown: dict = field(default_factory=dict)         # objective term -> value
    log: list = field(default_factory=list)
    stats: dict = field(default_factory=dict)
    relaxed: bool = False             # solved with the day-spread rule relaxed to a soft term

    @property
    def has_solution(self):
        return self.status in ("OPTIMAL", "FEASIBLE")


def effective_weights(params: Params):
    w = dict(DEFAULT_WEIGHTS)
    w.update(params.weights or {})
    for key, mult in PROFILES.get(params.profile, {}).items():
        w[key] = w[key] * mult
    return w


# ------------------------------------------------------------------------------------------- helpers
def room_fit_cost(room_capacity, size):
    """Integer 0..10: how much of the room stays empty."""
    return max(0, (room_capacity - size) * 10 // max(room_capacity, 1))


def teacher_candidates(problem, max_k):
    """Candidate teachers per requirement id (shared by the model and the greedy heuristic so both see the same pool).
    A locked requirement has exactly its teacher. Otherwise at most ``max_k`` teachers, handed out round-robin by the
    number of lessons already offered to each teacher, so the pool is spread over all qualified teachers."""
    offered = {}
    out = {}
    for req in sorted(problem.requirements, key=lambda r: (len(r.teacher_ids), r.id)):
        cands = [t for t in req.teacher_ids if t in problem.teachers]
        if not req.teacher_locked and len(cands) > max_k:
            cands = sorted(cands, key=lambda t: (offered.get(t, 0), t))[:max_k]
        for t in cands:
            offered[t] = offered.get(t, 0) + req.sessions * req.block
        out[req.id] = tuple(cands)
    return out


class _Inst:
    """One session instance."""
    __slots__ = ("idx", "req", "k", "groups", "starts", "x", "S", "placed", "rooms", "r", "size")


class _Builder:
    def __init__(self, problem: Problem, params: Params, relax_spread=False):
        self.pb, self.pa = problem, params
        self.g = problem.grid
        self.ns, self.nd = self.g.ns, self.g.nd
        self.W = effective_weights(params)
        self.relax_spread = relax_spread
        self.model = cp_model.CpModel()
        self.terms: dict[str, list] = {}
        self.insts: list[_Inst] = []
        self.log: list[str] = []
        self.forced_unplaced: list[_Inst] = []
        self.infeasible_reason: Optional[str] = None
        self.has_objective = False
        self._pres_cache, self._dayl_cache, self._z_cache = {}, {}, {}
        self.P: dict = {}                 # req id -> {teacher id -> literal}
        self.cands: dict = {}             # req id -> tuple of teacher ids actually used
        self.gcell: dict = {}             # group id -> {cell -> [(lit, inst)]}
        self.tcell: dict = {}             # teacher id -> {cell -> [(lit, inst)]}
        self.wd_index = {wd: i for i, wd in enumerate(self.g.days)}
        self.slot_pos = {n: i for i, n in enumerate(self.g.slots)}
        self.ncell = self.nd * self.ns

    # -------------------------------------------------------------------------------- cells
    def cell(self, wd, slot):
        d, p = self.wd_index.get(wd), self.slot_pos.get(slot)
        return None if d is None or p is None else d * self.ns + p

    def blocked_cells_of_teacher(self, t):
        out = set()
        for di, wd in enumerate(self.g.days):
            for p, slot in enumerate(self.g.slots):
                if (wd not in t.days or (t.from_slot is not None and slot < t.from_slot)
                        or (t.to_slot is not None and slot > t.to_slot) or (wd, slot) in t.unavailable):
                    out.add(di * self.ns + p)
        return out

    def blocked_cells_of_room(self, room):
        return {c for c in (self.cell(wd, sl) for wd, sl in room.blocked) if c is not None}

    # ------------------------------------------------------------------------------- build
    def build(self):
        m, pb = self.model, self.pb
        allow = self.pa.allow_unplaced
        tblocked = {tid: self.blocked_cells_of_teacher(t) for tid, t in pb.teachers.items()}
        rblocked = {rid: self.blocked_cells_of_room(r) for rid, r in pb.rooms.items()}

        # ---- teacher candidates (limited) and P literals
        self.cands = teacher_candidates(pb, self.pa.max_teacher_candidates)
        for req in pb.requirements:
            cands = self.cands[req.id]
            if not cands:
                self.P[req.id] = {}
                continue
            lits = {t: (True if len(cands) == 1 else m.NewBoolVar(f"P_{req.id}_{t}")) for t in cands}
            self.P[req.id] = lits
            if len(cands) > 1:
                m.AddExactlyOne(list(lits.values()))

        # ---- session instances
        for req in pb.requirements:
            groups = [pb.groups[g] for g in req.group_ids]
            days_ok = set(self.g.days)
            for grp in groups:
                days_ok &= set(grp.days)
            size = sum(g.size for g in groups)
            starts = []
            if req.block <= pb.max_group_daily:
                for di, wd in enumerate(self.g.days):
                    if wd not in days_ok:
                        continue
                    for p in range(0, self.ns - req.block + 1):
                        if any(q in self.g.long_after for q in range(p, p + req.block - 1)):
                            continue
                        starts.append((di, p))
            single = self.cands[req.id][0] if len(self.cands[req.id]) == 1 else None
            if single is not None:
                bl = tblocked[single]
                starts = [(di, p) for di, p in starts if not any(di * self.ns + p + q in bl for q in range(req.block))]
            for k in range(req.sessions):
                inst = _Inst()
                inst.idx, inst.req, inst.k, inst.groups, inst.size = len(self.insts), req, k, groups, size
                inst.starts, inst.rooms = starts, [r for r in req.room_ids if r in pb.rooms]
                self.insts.append(inst)
                if not starts or not inst.rooms or not self.cands[req.id]:
                    why = ("no possible start time" if not starts else "no suitable room" if not inst.rooms
                           else "no available teacher")
                    if not allow:
                        self.infeasible_reason = f"{req.label}: {why}"
                    inst.x, inst.placed, inst.r, inst.S = {}, 0, {}, None
                    self.forced_unplaced.append(inst)
                    continue
                inst.placed = m.NewBoolVar(f"placed_{inst.idx}") if allow else 1
                inst.x = {s: m.NewBoolVar(f"x_{inst.idx}_{s[0]}_{s[1]}") for s in starts}
                m.Add(sum(inst.x.values()) == inst.placed)
                inst.S = m.NewIntVar(0, max(self.ncell - 1, 0), f"S_{inst.idx}")
                m.Add(inst.S == sum((di * self.ns + p) * lit for (di, p), lit in inst.x.items()))
                inst.r = {rid: m.NewBoolVar(f"r_{inst.idx}_{rid}") for rid in inst.rooms}
                m.Add(sum(inst.r.values()) == inst.placed)
        if self.infeasible_reason:
            return

        live = [i for i in self.insts if i.x]
        self._symmetry(live)
        self._groups(live)
        self._teachers(live, tblocked)
        self._rooms(live, rblocked)
        self._parallel_rule(live)
        self._spread(live)
        self._transfers(live)
        self._soft_simple(live)
        if allow:
            self.terms.setdefault("unplaced", []).extend(
                (self.W["unplaced"], 1 - i.placed) for i in live if not isinstance(i.placed, int))
            self.terms["unplaced"].extend((self.W["unplaced"], 1) for i in self.forced_unplaced)
        obj = []
        for name, items in self.terms.items():
            for coef, expr in items:
                if coef:
                    obj.append(coef * expr)
        self.has_objective = bool(obj)
        if obj:
            m.Minimize(sum(obj))
        if self.pa.hint:
            self._add_hint(live)

    # ----------------------------------------------------------------------------- pieces
    def _symmetry(self, live):
        m = self.model
        by_req = {}
        for i in live:
            by_req.setdefault(i.req.id, []).append(i)
        for items in by_req.values():
            for a, b in zip(items, items[1:]):
                if self.pa.allow_unplaced:
                    m.Add(a.placed >= b.placed)
                    m.Add(b.S >= a.S + a.req.block).OnlyEnforceIf(b.placed)
                else:
                    m.Add(b.S >= a.S + a.req.block)

    def _covered(self, inst, start):
        c0 = start[0] * self.ns + start[1]
        return range(c0, c0 + inst.req.block)

    def _groups(self, live):
        m, pb = self.model, self.pb
        for inst in live:
            for s, lit in inst.x.items():
                for c in self._covered(inst, s):
                    for gid in inst.req.group_ids:
                        self.gcell.setdefault(gid, {}).setdefault(c, []).append((lit, inst))
        gap_w = self.W["group_gaps"]
        for gid, cells in self.gcell.items():
            grp = pb.groups[gid]
            for lits in cells.values():
                if len(lits) > 1:
                    m.AddAtMostOne([l for l, _ in lits])
            # daily cap (hard)
            total_potential = 0
            for di in range(self.nd):
                day_lits = [l for p in range(self.ns) for l, _ in cells.get(di * self.ns + p, [])]
                total_potential += len(day_lits)
                if len(day_lits) > pb.max_group_daily:
                    m.Add(sum(day_lits) <= pb.max_group_daily)
            # soft: gaps and daily balance
            if gap_w:
                self._gap_terms([[self._occ(cells.get(di * self.ns + p)) for p in range(self.ns)]
                                 for di in range(self.nd)], "group_gaps")
            self._balance(gid, grp, cells)

    def _occ(self, lit_inst):
        """Occupancy of a cell: a literal (1 candidate), a new bool equal to their OR (several) or None (impossible)."""
        if not lit_inst:
            return None
        lits = [l for l, _ in lit_inst]
        if len(lits) == 1:
            return lits[0]
        occ = self.model.NewBoolVar("occ")
        for l in lits:
            self.model.AddImplication(l, occ)
        self.model.AddBoolOr([occ.Not()] + lits)
        return occ

    def _gap_terms(self, occs_by_day, term):
        m, ns = self.model, self.ns
        for occs in occs_by_day:
            live = [(p, o) for p, o in enumerate(occs) if o is not None]
            if len(live) < 2:
                continue
            first, last = m.NewIntVar(0, ns - 1, "first"), m.NewIntVar(0, ns - 1, "last")
            for p, o in live:
                m.Add(first <= p).OnlyEnforceIf(o)
                m.Add(last >= p).OnlyEnforceIf(o)
            gap = m.NewIntVar(0, ns, "gap")
            m.Add(gap >= last - first + 1 - sum(o for _, o in live))
            self.terms.setdefault(term, []).append((self.W[term], gap))

    def _balance(self, gid, grp, cells):
        w = self.W["group_balance"]
        if not w:
            return
        total = sum(i.req.block for i in self.insts if gid in i.req.group_ids)
        ndays = len([d for d in self.g.days if d in grp.days])
        if ndays <= 0:
            return
        cap = math.ceil(total / ndays)
        for di in range(self.nd):
            day_lits = [l for p in range(self.ns) for l, _ in cells.get(di * self.ns + p, [])]
            if len(day_lits) > cap:
                over = self.model.NewIntVar(0, len(day_lits), "over")
                self.model.Add(over >= sum(day_lits) - cap)
                self.terms.setdefault("group_balance", []).append((w, over))

    # ---- teachers ------------------------------------------------------------------------------
    def _pres(self, inst, t):
        """Literal (or True) meaning 'teacher t gives this session instance'."""
        key = (inst.idx, t)
        if key in self._pres_cache:
            return self._pres_cache[key]
        P, placed = self.P[inst.req.id][t], inst.placed
        if isinstance(placed, int):
            lit = P
        elif P is True:
            lit = placed
        else:
            lit = self.model.NewBoolVar("pres")
            self.model.AddBoolAnd([P, placed]).OnlyEnforceIf(lit)
            self.model.AddBoolOr([P.Not(), placed.Not(), lit])
        self._pres_cache[key] = lit
        return lit

    def _dayl(self, inst, di):
        """Boolean: the instance is on day index ``di`` (None when impossible)."""
        key = (inst.idx, di)
        if key not in self._dayl_cache:
            lits = [lit for s, lit in inst.x.items() if s[0] == di]
            if not lits:
                self._dayl_cache[key] = None
            elif len(lits) == len(inst.x):
                self._dayl_cache[key] = inst.placed
            else:
                v = self.model.NewBoolVar("dayl")
                self.model.Add(sum(lits) == v)
                self._dayl_cache[key] = v
        return self._dayl_cache[key]

    def _and(self, a, b):
        """Literal for a AND b where either side may be the constant True."""
        if a is True:
            return b
        if b is True:
            return a
        v = self.model.NewBoolVar("and")
        self.model.AddBoolAnd([a, b]).OnlyEnforceIf(v)
        self.model.AddBoolOr([a.Not(), b.Not(), v])
        return v

    def _z(self, inst, t):
        """{start: literal} for 'teacher t gives this instance starting at start' (x itself when t is the only candidate)."""
        key = (inst.idx, t)
        if key not in self._z_cache:
            if len(self.cands[inst.req.id]) == 1:
                self._z_cache[key] = dict(inst.x)
            else:
                P, out = self.P[inst.req.id][t], {}
                for s, x in inst.x.items():
                    z = self.model.NewBoolVar("z")
                    self.model.AddImplication(z, P)
                    self.model.AddImplication(z, x)
                    self.model.AddBoolOr([P.Not(), x.Not(), z])
                    out[s] = z
                self._z_cache[key] = out
        return self._z_cache[key]

    def _teachers(self, live, tblocked):
        m, pb = self.model, self.pb
        pref_w, gap_w = self.W["teacher_preferred"], self.W["teacher_gaps"]
        per_teacher = {}
        for inst in live:
            for t in self.cands[inst.req.id]:
                per_teacher.setdefault(t, []).append(inst)
        pool = {t for req in pb.requirements if len(self.cands[req.id]) > 1 for t in self.cands[req.id]}
        loads = {}
        for t, insts in per_teacher.items():
            teacher = pb.teachers[t]
            # 1) no two sessions at once + availability (blocked cells are fixed intervals)
            ivs = []
            for inst in insts:
                pr = self._pres(inst, t)
                if pr is True:
                    ivs.append(m.NewFixedSizeIntervalVar(inst.S, inst.req.block, "t_iv"))
                else:
                    ivs.append(m.NewOptionalFixedSizeIntervalVar(inst.S, inst.req.block, pr, "t_iv"))
            for a, b in self._runs(tblocked[t]):
                ivs.append(m.NewFixedSizeIntervalVar(a, b - a, "t_blk"))
            if len(ivs) > 1:
                m.AddNoOverlap(ivs)
            # 2) weekly load (hard)
            terms = [(inst.req.block, self._pres(inst, t)) for inst in insts]
            const = sum(c for c, pr in terms if pr is True)
            load_expr = const + sum(c * pr for c, pr in terms if pr is not True)
            if sum(c for c, _ in terms) > teacher.weekly_load:
                m.Add(load_expr <= teacher.weekly_load)
            loads[t] = load_expr
            # 3) daily cap (hard) and daily window (soft gaps)
            potential = sum(c for c, _ in terms)
            need_daily = potential > teacher.max_daily
            if not (need_daily or gap_w):
                continue
            for di in range(self.nd):
                ys = []
                for inst in insts:
                    dl = self._dayl(inst, di)
                    if dl is None:
                        continue
                    ys.append((inst, self._and(self._pres(inst, t), dl)))
                if not ys:
                    continue
                day_load = sum(inst.req.block * (1 if y is True else y) for inst, y in ys)
                if need_daily and sum(i.req.block for i, _ in ys) > teacher.max_daily:
                    m.Add(day_load <= teacher.max_daily)
                if gap_w and len(ys) > 1:
                    first = m.NewIntVar(di * self.ns, di * self.ns + self.ns - 1, "tfirst")
                    last = m.NewIntVar(di * self.ns, di * self.ns + self.ns - 1, "tlast")
                    for inst, y in ys:
                        if y is True:
                            m.Add(first <= inst.S)
                            m.Add(last >= inst.S + inst.req.block - 1)
                        else:
                            m.Add(first <= inst.S).OnlyEnforceIf(y)
                            m.Add(last >= inst.S + inst.req.block - 1).OnlyEnforceIf(y)
                    gap = m.NewIntVar(0, self.ns, "tgap")
                    m.Add(gap >= last - first + 1 - day_load)
                    self.terms.setdefault("teacher_gaps", []).append((gap_w, gap))
        # teacher balance: the busiest of the interchangeable teachers
        if self.W["teacher_balance"] and pool:
            mx = m.NewIntVar(0, 1000, "maxload")
            used = False
            for t in pool:
                if t in loads and not isinstance(loads[t], int):
                    m.Add(mx >= loads[t])
                    used = True
            if used:
                self.terms.setdefault("teacher_balance", []).append((self.W["teacher_balance"], mx))
        # preferred slots (only teachers who stated preferences need start-time literals)
        if pref_w:
            for t, insts in per_teacher.items():
                teacher = pb.teachers[t]
                if not teacher.preferred:
                    continue
                for inst in insts:
                    for s, lit in self._z(inst, t).items():
                        miss = sum(1 for c in self._covered(inst, s)
                                   if (self.g.days[c // self.ns], self.g.slots[c % self.ns]) not in teacher.preferred)
                        if miss:
                            self.terms.setdefault("teacher_preferred", []).append((pref_w * miss, lit))

    @staticmethod
    def _runs(cells):
        """Merge a set of cell indexes into [start, end) runs."""
        out, run = [], None
        for c in sorted(cells):
            if run and c == run[1]:
                run[1] += 1
            else:
                if run:
                    out.append(tuple(run))
                run = [c, c + 1]
        if run:
            out.append(tuple(run))
        return out

    def _rooms(self, live, rblocked):
        m = self.model
        per_room = {}
        for inst in live:
            for rid, lit in inst.r.items():
                per_room.setdefault(rid, []).append((inst, lit))
        for rid, items in per_room.items():
            ivs = [m.NewOptionalFixedSizeIntervalVar(inst.S, inst.req.block, lit, f"iv_{inst.idx}_{rid}") for inst, lit in items]
            fixed = self._runs(rblocked[rid])
            ivs += [m.NewFixedSizeIntervalVar(a, b - a, f"blk_{rid}_{a}") for a, b in fixed]
            if len(ivs) > 1:
                m.AddNoOverlap(ivs)
            elif len(ivs) == 1 and fixed:
                m.AddNoOverlap(ivs)

    def _parallel_rule(self, live):
        """No more than ceil(ratio * n) groups may have the same subject+kind at the same time (streams exempt)."""
        m, ratio = self.model, self.pb.parallel_ratio
        by_key = {}
        for inst in live:
            if not inst.req.stream:
                by_key.setdefault((inst.req.subject_id, inst.req.kind), []).append(inst)
        for insts in by_key.values():
            n_groups = len({gid for i in insts for gid in i.req.group_ids})
            if n_groups < 2:
                continue
            cap = max(1, math.ceil(ratio * n_groups))
            cells = {}
            for inst in insts:
                for s, lit in inst.x.items():
                    for c in self._covered(inst, s):
                        cells.setdefault(c, []).append(lit)
            for lits in cells.values():
                if len(lits) > cap:
                    m.Add(sum(lits) <= cap)

    def _spread(self, live):
        """A requirement's sessions use different days (hard when possible); a group sees one subject at most once a day (soft)."""
        m = self.model
        by_req = {}
        for inst in live:
            by_req.setdefault(inst.req.id, []).append(inst)
        for items in by_req.values():
            if len(items) < 2:
                continue
            days = sorted({s[0] for i in items for s in i.starts})
            cap = math.ceil(len(items) / max(1, len(days)))
            for di in days:
                exprs = [lit for i in items for s, lit in i.x.items() if s[0] == di]
                if self.pa.spread_hard and not self.relax_spread:
                    m.Add(sum(exprs) <= cap)
                else:
                    ex = m.NewIntVar(0, len(items), "rspread")
                    m.Add(ex >= sum(exprs) - cap)
                    self.terms.setdefault("req_spread", []).append((self.W["req_spread"], ex))
        w = self.W["subject_spread"]
        if w:
            by_gs = {}
            for inst in live:
                for gid in inst.req.group_ids:
                    by_gs.setdefault((gid, inst.req.subject_id), []).append(inst)
            for items in by_gs.values():
                if len(items) < 2:
                    continue
                for di in range(self.nd):
                    exprs = [lit for i in items for s, lit in i.x.items() if s[0] == di]
                    if len(exprs) > 1:
                        ex = m.NewIntVar(0, len(items), "sspread")
                        m.Add(ex >= sum(exprs) - 1)
                        self.terms.setdefault("subject_spread", []).append((w, ex))

    def _soft_simple(self, live):
        pb = self.pb
        we, wr = self.W["earliness"], self.W["room_fit"]
        for inst in live:
            if we:
                for s, lit in inst.x.items():
                    if s[1]:
                        self.terms.setdefault("earliness", []).append((we * s[1], lit))
            if wr:
                for rid, lit in inst.r.items():
                    c = room_fit_cost(pb.rooms[rid].capacity, inst.size)
                    if c:
                        self.terms.setdefault("room_fit", []).append((wr * c, lit))

    # ---- buildings / campuses
    def _transfers(self, live):
        pb, m = self.pb, self.model
        buildings = sorted({pb.rooms[r].building_id for i in live for r in i.r})
        if len(buildings) < 2:
            return
        pairs = {}
        for pos in range(self.ns - 1):
            for b1 in buildings:
                for b2 in buildings:
                    if b1 == b2:
                        continue
                    minutes = pb.transfer_minutes(b1, b2)
                    if minutes > 0:
                        pairs.setdefault(pos, []).append((b1, b2, minutes, minutes > self.g.breaks[pos]))
        if not pairs:
            return
        # building literal of a session
        bl_cache = {}

        def bld(inst, b):
            rooms_in = [rid for rid in inst.r if pb.rooms[rid].building_id == b]
            if not rooms_in:
                return False
            if len(rooms_in) == len(inst.r):
                return True
            key = (inst.idx, b)
            if key not in bl_cache:
                v = m.NewBoolVar("bl")
                m.Add(v == sum(inst.r[r] for r in rooms_in))
                bl_cache[key] = v
            return bl_cache[key]

        wsoft = self.W["transfers"]
        # Teachers: the transfer rule is only enforced as a HARD rule (it needs start-time literals per teacher, which is
        # costly); students additionally get the soft "fewer building changes" term.
        tcell = {}
        if any(h for plist in pairs.values() for *_, h in plist):
            for inst in live:
                for t in self.cands[inst.req.id]:
                    for s, lit in self._z(inst, t).items():
                        for c in self._covered(inst, s):
                            tcell.setdefault(t, {}).setdefault(c, []).append((lit, inst))
        for source, soft_ok in ((self.gcell, True), (tcell, False)):
            for ent, cells in source.items():
                ob_cache = {}

                def ob(c, b):
                    key = (c, b)
                    if key in ob_cache:
                        return ob_cache[key]
                    items = cells.get(c)
                    if not items:
                        ob_cache[key] = None
                        return None
                    var, any_possible = m.NewBoolVar("ob"), False
                    for lit, inst in items:
                        f = bld(inst, b)
                        if f is False:
                            continue
                        any_possible = True
                        if f is True:
                            m.AddImplication(lit, var)
                        else:
                            m.AddBoolOr([lit.Not(), f.Not(), var])
                    ob_cache[key] = var if any_possible else None
                    return ob_cache[key]

                for di in range(self.nd):
                    for pos, plist in pairs.items():
                        c = di * self.ns + pos
                        for b1, b2, minutes, hard in plist:
                            o1, o2 = ob(c, b1), ob(c + 1, b2)
                            if o1 is None or o2 is None:
                                continue
                            if hard:
                                m.AddBoolOr([o1.Not(), o2.Not()])
                            elif wsoft and soft_ok:
                                pen = m.NewBoolVar("tpen")
                                m.AddBoolOr([o1.Not(), o2.Not(), pen])
                                self.terms.setdefault("transfers", []).append((wsoft, pen))

    def _add_hint(self, live):
        by_key = {(p.req_id, p.index): p for p in self.pa.hint}
        for inst in live:
            p = by_key.get((inst.req.id, inst.k))
            if p is None:
                continue
            di, pos = self.wd_index.get(p.day), self.slot_pos.get(p.slot)
            for s, lit in inst.x.items():
                self.model.AddHint(lit, 1 if (di, pos) == s else 0)
            for rid, lit in inst.r.items():
                self.model.AddHint(lit, 1 if rid == p.room_id else 0)
        for req in self.pb.requirements:
            first = by_key.get((req.id, 0))
            if first is None:
                continue
            for t, lit in self.P[req.id].items():
                if lit is not True:
                    self.model.AddHint(lit, 1 if t == first.teacher_id else 0)

    def _complete_hint(self):
        """Turn the heuristic's partial hint into a COMPLETE solution: solve once with the hinted decisions fixed (everything
        else follows by propagation / trivial optimisation) and feed all variable values back as the hint. A complete,
        feasible hint makes CP-SAT start from the heuristic's quality instead of searching for a first solution."""
        solver = cp_model.CpSolver()
        sp = solver.parameters
        sp.fix_variables_to_their_hinted_value = True
        sp.max_time_in_seconds = max(2.0, min(20.0, self.pa.time_limit * 0.2))
        sp.num_workers = 1
        sp.random_seed = int(self.pa.seed)
        sp.stop_after_first_solution = True
        status = solver.Solve(self.model)
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            return "Greedy start could not be completed into a full solution; using it as a partial hint."
        values = solver.ResponseProto().solution
        self.model.ClearHints()
        for i, v in enumerate(values):
            self.model.AddHint(self.model.GetIntVarFromProtoIndex(i), int(v))
        return "Greedy start completed into a full hint."

    # ----------------------------------------------------------------------------- solve
    def solve(self) -> Result:
        t0 = _time.monotonic()
        res = Result(status="UNKNOWN")
        if self.infeasible_reason:
            res.status = "INFEASIBLE"
            res.log.append(f"Model is infeasible before solving: {self.infeasible_reason}")
            return res
        solver = cp_model.CpSolver()
        sp = solver.parameters
        sp.max_time_in_seconds = max(0.5, float(self.pa.time_limit))
        sp.num_workers = max(1, int(self.pa.workers))
        sp.random_seed = int(self.pa.seed)
        sp.relative_gap_limit = float(self.pa.relative_gap)
        sp.log_search_progress = False
        # repair_hint with SEVERAL workers trips an internal CHECK of OR-Tools 9.15 ("heuristics.fixed_search != nullptr" -> SIGABRT that kills the
        # whole process); reproduced on a 4-lesson model after ~70 solves, 0 failures in 3000 solves without it or with one worker. The greedy
        # start is completed into a full hint beforehand (_complete_hint), so repairing is only a fallback and a single worker may still use it.
        sp.repair_hint = sp.num_workers == 1

        hint_note = self._complete_hint() if self.pa.hint else None
        if hint_note:
            res.log.append(hint_note)
        collector = _Collector()
        done = threading.Event()
        cancelled = {"flag": False}

        def watch():
            try:
                while not done.wait(self.pa.monitor_interval):
                    info = {"elapsed": _time.monotonic() - t0, "best": collector.best, "solutions": collector.count}
                    try:
                        if self.pa.monitor and self.pa.monitor(info):
                            cancelled["flag"] = True
                            collector.StopSearch()
                            return
                    except Exception:  # noqa: BLE001 - a broken monitor must never kill the solve
                        pass
            finally:
                if self.pa.monitor_cleanup:
                    try:
                        self.pa.monitor_cleanup()
                    except Exception:  # noqa: BLE001
                        pass

        watcher = threading.Thread(target=watch, daemon=True) if (self.pa.monitor or self.pa.monitor_cleanup) else None
        if watcher:
            watcher.start()
        try:
            status = solver.Solve(self.model, collector)
        finally:
            done.set()
            if watcher:
                watcher.join(timeout=10)
        res.wall_time = _time.monotonic() - t0
        res.cancelled = cancelled["flag"]
        res.status = {cp_model.OPTIMAL: "OPTIMAL", cp_model.FEASIBLE: "FEASIBLE",
                      cp_model.INFEASIBLE: "INFEASIBLE"}.get(status, "UNKNOWN")
        res.stats = {"conflicts": solver.NumConflicts(), "branches": solver.NumBranches(),
                     "variables": len(self.model.Proto().variables), "constraints": len(self.model.Proto().constraints),
                     "solutions": collector.count, "sessions": len(self.insts)}
        res.log.append(f"CP-SAT {res.status} in {res.wall_time:.1f}s: {res.stats['variables']} variables, "
                       f"{res.stats['constraints']} constraints, {collector.count} solution(s)")
        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            res.objective = solver.ObjectiveValue() if self.has_objective else 0.0
            self._extract(solver, res)
        return res

    def _extract(self, solver, res):
        for inst in self.insts:
            if not inst.x or (not isinstance(inst.placed, int) and not solver.Value(inst.placed)):
                res.unplaced.append((inst.req.id, inst.k))
                continue
            start = next(s for s, lit in inst.x.items() if solver.Value(lit))
            room = next(r for r, lit in inst.r.items() if solver.Value(lit))
            teacher = next(t for t, lit in self.P[inst.req.id].items() if lit is True or solver.Value(lit))
            res.placements.append(Placement(inst.req.id, inst.k, self.g.days[start[0]], self.g.slots[start[1]],
                                            inst.req.block, room, teacher))
        for name, items in self.terms.items():
            res.breakdown[name] = int(sum(coef * (expr if isinstance(expr, int) else solver.Value(expr))
                                          for coef, expr in items))


class _Collector(cp_model.CpSolverSolutionCallback):
    def __init__(self):
        super().__init__()
        self.count, self.best = 0, None

    def on_solution_callback(self):
        self.count += 1
        self.best = self.ObjectiveValue()


def solve(problem: Problem, params: Optional[Params] = None) -> Result:
    """Solve the problem. With ``spread_hard`` (default) a requirement's sessions must use different days; when that makes
    the model INFEASIBLE it is solved once more with the rule as a heavy soft term (``Result.relaxed`` is then True)."""
    params = params or Params()
    t0 = _time.monotonic()
    if params.hint is None and not params.no_greedy:
        from .greedy import construct

        placements, left = construct(problem, seed=params.seed, max_candidates=params.max_teacher_candidates,
                                     time_budget=min(8.0, params.time_limit * 0.15))
        params = Params(**{**params.__dict__, "hint": placements or None})
        greedy_note = f"Greedy start: {len(placements)} placed, {len(left)} left ({_time.monotonic() - t0:.1f}s)"
    else:
        greedy_note = None
    builder = _Builder(problem, params)
    builder.build()
    res = builder.solve()
    if greedy_note:
        res.log.insert(0, greedy_note)
    if res.status == "INFEASIBLE" and params.spread_hard and not res.cancelled and not builder.infeasible_reason:
        left = max(1.0, params.time_limit - (_time.monotonic() - t0))
        relaxed = _Builder(problem, Params(**{**params.__dict__, "time_limit": left}), relax_spread=True)
        relaxed.build()
        r2 = relaxed.solve()
        r2.relaxed = True
        r2.log = res.log + ["Infeasible with the one-session-per-day spreading rule; retried with the rule relaxed."] + r2.log
        if r2.has_solution:
            return r2
        res.log = r2.log
    return res


# --------------------------------------------------------------------------------------- evaluation
def evaluate(problem: Problem, placements, weights=None, *, profile="balanced"):
    """Objective of a solution computed in plain python with the same terms the model minimises. Used to compare variants
    that were solved with different emphases, and to unit-test the model."""
    pa = Params(weights=weights or {}, profile=profile)
    W = effective_weights(pa)
    g = problem.grid
    ns, wd_index = g.ns, {wd: i for i, wd in enumerate(g.days)}
    reqs = {r.id: r for r in problem.requirements}
    out = {k: 0 for k in DEFAULT_WEIGHTS}

    def cells(p):
        return [wd_index[p.day] * ns + (p.slot - g.slots[0]) + q for q in range(p.span)]

    gcells, tcells, bcell_g, bcell_t = {}, {}, {}, {}
    pool = {t for r in problem.requirements if len(r.teacher_ids) > 1 for t in r.teacher_ids}
    tload = {}
    for p in placements:
        req = reqs[p.req_id]
        size = sum(problem.groups[x].size for x in req.group_ids)
        room = problem.rooms[p.room_id]
        out["earliness"] += W["earliness"] * (p.slot - g.slots[0])
        out["room_fit"] += W["room_fit"] * room_fit_cost(room.capacity, size)
        tload[p.teacher_id] = tload.get(p.teacher_id, 0) + p.span
        teacher = problem.teachers[p.teacher_id]
        if teacher.preferred:
            out["teacher_preferred"] += W["teacher_preferred"] * sum(
                1 for q in range(p.span) if (p.day, p.slot + q) not in teacher.preferred)
        for c in cells(p):
            for gid in req.group_ids:
                gcells.setdefault(gid, {})[c] = room.building_id
            tcells.setdefault(p.teacher_id, {})[c] = room.building_id

    def gaps(cellmap):
        total = 0
        for di in range(g.nd):
            occ = sorted(c % ns for c in cellmap if c // ns == di)
            if len(occ) >= 2:
                total += occ[-1] - occ[0] + 1 - len(occ)
        return total

    def transfers(cellmap):
        n = 0
        for c, b in cellmap.items():
            nb = cellmap.get(c + 1)
            if nb is not None and (c % ns) < ns - 1 and nb != b and problem.transfer_minutes(b, nb) > 0:
                n += 1
        return n

    for gid, cm in gcells.items():
        out["group_gaps"] += W["group_gaps"] * gaps(cm)
        out["transfers"] += W["transfers"] * transfers(cm)
        total = sum(r.block * r.sessions for r in problem.requirements if gid in r.group_ids)
        ndays = len([d for d in g.days if d in problem.groups[gid].days])
        cap = math.ceil(total / max(ndays, 1))
        for di in range(g.nd):
            load = sum(1 for c in cm if c // ns == di)
            out["group_balance"] += W["group_balance"] * max(0, load - cap)
    for tid, cm in tcells.items():
        out["teacher_gaps"] += W["teacher_gaps"] * gaps(cm)
    if pool:
        out["teacher_balance"] = W["teacher_balance"] * max([tload.get(t, 0) for t in pool] or [0])
    # subject spread (group, subject, day) and requirement spread
    per = {}
    for p in placements:
        req = reqs[p.req_id]
        for gid in req.group_ids:
            per.setdefault((gid, req.subject_id, p.day), set()).add((p.req_id, p.index))
    for (gid, sid, day), items in per.items():
        n_sessions_gs = sum(r.sessions for r in problem.requirements if gid in r.group_ids and r.subject_id == sid)
        if n_sessions_gs >= 2 and len(items) > 1:
            out["subject_spread"] += W["subject_spread"] * (len(items) - 1)
    return {"total": sum(out.values()), **out}

