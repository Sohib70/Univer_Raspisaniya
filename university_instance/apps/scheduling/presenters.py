"""Turns plain timetable entries into what the templates draw: day columns with overlap lanes, and an agenda.

Pure functions (no database): ``lay_out_day`` is unit-tested on its own. Entries are the dicts produced by
``selectors.entry``; nothing here widens what a user may see - it only arranges rows ``selectors`` already scoped.
"""
from __future__ import annotations

from apps.core.models import WEEKDAY_NAMES

MAX_LANES = 3          # more than this many overlapping lessons in one block are collapsed into a "stack" card

KIND_SHORT = {"lecture": "Lec", "practice": "Pra", "lab": "Lab"}


def lay_out_day(entries, max_lanes=MAX_LANES):
    """Arrange the lessons of ONE weekday.

    Lessons that overlap in time form a cluster; inside a cluster every lesson gets a lane (a vertical strip), so a lesson
    spanning two rows stays ONE card. A cluster needing more than ``max_lanes`` lanes becomes a single "stack" (all its
    lessons are listed in a popup). Returns ``(cards, stacks)``: cards carry ``lane`` / ``lanes``; stacks carry
    ``start`` / ``end`` / ``items``.
    """
    ordered = sorted(entries, key=lambda e: (e["start"], -e["span"], e["subject_code"], e["id"]))
    clusters, current, reach = [], [], 0
    for e in ordered:
        if current and e["start"] > reach:
            clusters.append(current)
            current, reach = [], 0
        current.append(e)
        reach = max(reach, e["end"])
    if current:
        clusters.append(current)

    cards, stacks = [], []
    for cluster in clusters:
        lane_ends: list[int] = []
        placed = []
        for e in cluster:
            for i, end in enumerate(lane_ends):
                if end < e["start"]:
                    lane_ends[i] = e["end"]
                    placed.append((e, i))
                    break
            else:
                lane_ends.append(e["end"])
                placed.append((e, len(lane_ends) - 1))
        lanes = len(lane_ends)
        if lanes > max_lanes:
            stacks.append({"start": min(e["start"] for e in cluster), "end": max(e["end"] for e in cluster),
                           "items": cluster, "count": len(cluster)})
            continue
        for e, lane in placed:
            cards.append({**e, "lane": lane, "lanes": lanes})
    return cards, stacks


def _time_range(times, start, end):
    a, b = times.get(start), times.get(end)
    if not a or not b:
        return ""
    return f"{a[0]:%H:%M}–{b[1]:%H:%M}"


def build_board(entries, grid, *, day=None, conflicts=frozenset(), focus=None, long_after=()):
    """Everything ``_grid.html`` / ``_agenda.html`` need. ``grid`` is ``selectors.week_grid``'s dict (days + timed rows)."""
    times = {r["slot"]: (r["start"], r["end"]) for r in grid["rows"]}
    days = [(d, name) for d, name in grid["days"] if day is None or d == day]
    by_day: dict[int, list] = {d: [] for d, _ in days}
    for e in entries:
        if e["day"] in by_day:
            by_day[e["day"]].append({**e, "time": _time_range(times, e["start"], e["end"]), "conflict": e["id"] in conflicts,
                                     "focus": focus is not None and e["id"] == focus, "kind_short": KIND_SHORT.get(e["kind"], e["kind"][:3])})
    columns = []
    for d, name in days:
        rows = by_day[d]
        cards, stacks = lay_out_day(rows)
        for s in stacks:
            s["time"] = _time_range(times, s["start"], s["end"])
            s["rows"] = s["end"] - s["start"] + 1
            s["has_conflict"] = any(i["conflict"] for i in s["items"])
        columns.append({"day": d, "name": name, "short": name[:3], "count": len(rows), "cards": cards, "stacks": stacks,
                        "agenda": sorted(rows, key=lambda e: (e["start"], e["subject_code"], e["id"]))})
    slots = [{"slot": r["slot"], "start": r["start"], "end": r["end"],
              "long_break": r["slot"] in long_after} for r in grid["rows"]]
    return {"columns": columns, "slots": slots, "slot_count": len(slots), "empty": not entries,
            "day_names": {d: n for d, n in grid["days"]}, "weekday_names": {d: str(n) for d, n in WEEKDAY_NAMES.items()}}
