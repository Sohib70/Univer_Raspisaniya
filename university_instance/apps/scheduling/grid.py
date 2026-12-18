"""The weekly time grid (working weekdays x numbered lessons) as plain data, read once from the database.

Shared by the generator (to build its model) and by the validator (to check sessions). It holds NO constraint logic, so the
validator stays independent of the optimiser.

Assumptions (checked, with a clear error): lessons are numbered 1..N without gaps. A break of at least ``LONG_BREAK_MINUTES``
(the big lunch break) is "long": a double lesson (block of 2) may not straddle it.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from apps.core.services import UserFacingError
from django.utils.translation import gettext as _

LONG_BREAK_MINUTES = 30


@dataclass(frozen=True)
class GridInfo:
    days: tuple          # working weekday numbers, ascending (0 = Monday)
    slots: tuple         # lesson numbers 1..N
    starts: dict         # slot -> datetime.time
    ends: dict
    breaks: dict         # slot -> minutes between this lesson's end and the next lesson's start

    @property
    def first_slot(self):
        return self.slots[0]

    @property
    def last_slot(self):
        return self.slots[-1]

    def has_slot(self, n):
        return n in self.starts

    def is_long_after(self, slot):
        return self.breaks.get(slot, 0) >= LONG_BREAK_MINUTES

    def block_ok(self, start_slot, span):
        """A block is valid when all its lessons exist and no long break lies inside it."""
        if span < 1 or start_slot < self.first_slot or start_slot + span - 1 > self.last_slot:
            return False
        return not any(self.is_long_after(s) for s in range(start_slot, start_slot + span - 1))


def _minutes(t):
    return t.hour * 60 + t.minute


def derive_slots(cfg):
    """(starts, ends) dicts for lessons 1..slots_per_day from the instance settings."""
    starts, ends, cur = {}, {}, datetime.combine(date(2000, 1, 1), cfg.lesson_start_time)
    for n in range(1, cfg.slots_per_day + 1):
        end = cur + timedelta(minutes=cfg.lesson_duration_minutes)
        starts[n], ends[n] = cur.time(), end.time()
        gap = cfg.long_break_minutes if cfg.long_break_after_slot == n else cfg.break_minutes
        cur = end + timedelta(minutes=gap)
    return starts, ends


def load_grid():
    from apps.academic_years.models import TimeSlot
    from apps.core.models import InstanceSettings

    cfg = InstanceSettings.load()
    days = tuple(sorted(cfg.working_days))
    rows = list(TimeSlot.objects.order_by("number"))
    if rows:
        numbers = [r.number for r in rows]
        if numbers != list(range(1, len(rows) + 1)):
            raise UserFacingError(_("Lesson times must be numbered 1, 2, 3 ... without gaps. Fix them under Lesson times."))
        starts = {r.number: r.start_time for r in rows}
        ends = {r.number: r.end_time for r in rows}
    else:  # derive the grid from the settings (what 'Lesson times' would have created)
        starts, ends = derive_slots(cfg)
    slots = tuple(sorted(starts))
    breaks = {n: _minutes(starts[n + 1]) - _minutes(ends[n]) for n in slots[:-1]}
    return GridInfo(days=days, slots=slots, starts=starts, ends=ends, breaks=breaks)
