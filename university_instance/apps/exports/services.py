"""Timetable export: what goes into a PDF / Excel file, independent of the file format.

``build_document`` turns the timetable screen's query (the SAME parameters and the SAME selectors, so the file can never show
more than the screen: the user's data scope, the visibility of drafts and the allowed modes are all applied there) into a
``Document``: one ``Section`` per group / teacher / room / ... Rendering lives in ``pdf.py`` and ``xlsx.py``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime

from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy

from apps.accounts.permissions import has_perm
from apps.core.services import UserFacingError
from apps.scheduling import selectors
from apps.scheduling import views as screen

MAX_SECTIONS = 300                 # "export everything" of one mode: more than this is a book nobody prints
FORMATS = ("pdf", "xlsx")
MODE_NOUN = {"week": gettext_lazy("Whole timetable"), "group": gettext_lazy("Group"), "teacher": gettext_lazy("Teacher"), "room": gettext_lazy("Room"),
             "faculty": gettext_lazy("Faculty"), "department": gettext_lazy("Department")}
# Details that the section title already says are left out of the lesson cells.
OMIT_BY_MODE = {"group": {"groups"}, "teacher": {"teacher"}, "room": {"room"}}


@dataclass
class Section:
    title: str                   # "Group G-4" / "Whole timetable"
    entries: list                # selectors entry dicts
    grid: dict                   # selectors.week_grid(entries)
    omit: frozenset = frozenset()

    @property
    def count(self):
        return len(self.entries)


@dataclass
class Document:
    university: str
    title: str                   # "2026-2027 Autumn · v1 · Variant 1 · Balanced"
    status: str                  # DRAFT / VALIDATED / APPROVED / PUBLISHED / ARCHIVED
    published: bool
    generated_at: datetime
    generated_by: str
    filters: list = field(default_factory=list)      # ["Day: Monday", "Search: math"]
    mode: str = "week"
    sections: list = field(default_factory=list)
    version_id: int = 0
    version_number: int = 0
    semester_label: str = ""

    @property
    def total_lessons(self):
        return sum(s.count for s in self.sections)


STATUS_TEXT = {"DRAFT": gettext_lazy("Draft - not published"), "VALIDATED": gettext_lazy("Validated - not published"),
               "APPROVED": gettext_lazy("Approved - not published"), "PUBLISHED": gettext_lazy("Published"), "ARCHIVED": gettext_lazy("Archived")}


def status_text_of(doc):
    return str(STATUS_TEXT.get(doc.status, doc.status.title()))


def _filters(ctx, grid_days):
    out = []
    if ctx.get("day") not in ("", None):
        out.append(f'{_("Day")}: ' + dict(grid_days).get(ctx["day"], str(ctx["day"])))
    if ctx.get("kind"):
        out.append(f'{_("Type")}: ' + str(selectors.KIND_LABEL.get(ctx["kind"], ctx["kind"])))
    if ctx.get("q"):
        out.append(f"{_('Search')}: {ctx['q']}")
    return out


def _partition(entries, mode, entity):
    """Entries of one entity out of the full list - the same rule the SQL filters of ``selectors.timetable_entries`` apply."""
    if mode == "group":
        return [e for e in entries if entity in e["group_ids"]]
    if mode == "teacher":
        return [e for e in entries if e["teacher_id"] == entity]
    if mode == "room":
        return [e for e in entries if e["room_id"] == entity]
    if mode == "faculty":
        return [e for e in entries if entity in e["faculty_ids"]]
    return None


def build_document(request, *, everything=False):
    """Document for the timetable query of ``request``. Raises UserFacingError (what the person should change) when there is nothing to export."""
    user = request.user
    ctx = screen.build_context(request)
    version = ctx.get("version")
    if version is None or ctx.get("state") == "no_version":
        raise UserFacingError(_("There is no timetable to export yet."))
    mode, state = ctx["mode"], ctx["state"]
    grid_days = (ctx["data"]["grid"]["days"] if ctx.get("data") else [(d, str(selectors.WEEKDAY_NAMES[d])) for d in screen.load_grid().days])
    university = _university_name()
    doc = Document(university=university, title=_("%(item)s · %(title)s") % {"item": ctx['semester'], "title": version.title}, status=version.status,
                   published=version.status == "PUBLISHED", generated_at=timezone.localtime(), generated_by=user.display_name,
                   filters=_filters(ctx, grid_days), mode=mode, version_id=version.pk, version_number=version.number,
                   semester_label=str(ctx["semester"]))
    if everything:
        if mode == "week":
            everything = False                         # "everything" of the whole-timetable view is just the timetable
        elif not has_perm(user, "schedule.view_all"):
            raise UserFacingError(_("You can only export your own timetable."))
    if everything:
        options = ctx["options"]
        if len(options) > MAX_SECTIONS:
            raise UserFacingError(_("There are %(count)s entries to export; narrow it down (at most %(MAX_SECTIONS)s at a time).") % {"count": len(options), "MAX_SECTIONS": MAX_SECTIONS})
        full = selectors.timetable_entries(user, version, mode="week", q=ctx["q"], day=ctx["day"] if ctx["day"] != "" else None, kind=ctx["kind"] or None)
        omit = frozenset(OMIT_BY_MODE.get(mode, ()))
        for pk, label in options:
            part = _partition(full, mode, pk)
            if part is None:                            # department: the rule needs SQL (teachers of it + groups of its programmes)
                part = selectors.timetable_entries(user, version, mode=mode, entity=pk, q=ctx["q"], day=ctx["day"] if ctx["day"] != "" else None,
                                                   kind=ctx["kind"] or None)
            if part:
                part = sorted(part, key=lambda e: (e["day"], e["start"], e["subject_code"]))
                doc.sections.append(Section(f"{MODE_NOUN[mode]} {label}", part, selectors.week_grid(part), omit))
        if not doc.sections:
            raise UserFacingError(_("Nothing to export: no lesson matches."))
        return doc
    if state == "needs_entity":
        raise UserFacingError(str(screen.ENTITY_TEXT.get(mode, screen.NO_ENTITY_TEXT)["export_first"]))
    data = ctx["data"]
    if not data["entries"]:
        raise UserFacingError(_("Nothing to export: no lesson matches the current filters."))
    label = dict(ctx["options"]).get(ctx["entity"], "")
    title = f"{MODE_NOUN[mode]} {label}".strip() if mode != "week" else str(MODE_NOUN["week"])
    doc.sections.append(Section(title, data["entries"], data["grid"], frozenset(OMIT_BY_MODE.get(mode, ()))))
    return doc


def _university_name():
    from apps.core.models import UniversityProfile

    profile = UniversityProfile.objects.first()
    return (profile.name if profile else "") or "UniSchedule"


def cell_lines(entry, omit=frozenset()):
    """The text of one lesson inside a timetable cell, most important first."""
    lines = [entry["subject_name"], entry["kind_label"] + (" · " + entry["teacher_name"] if "teacher" not in omit else "")]
    tail = []
    if "room" not in omit:
        tail.append(entry["room_label"])
    if "groups" not in omit and entry["group_names"]:
        tail.append(", ".join(entry["group_names"]))
    if tail:
        lines.append(" · ".join(tail))
    return lines


def safe_filename(doc, fmt):
    base = "-".join(p for p in (doc.semester_label, f"v{doc.version_number}", doc.sections[0].title if len(doc.sections) == 1 else
                                (f"all-{doc.mode}s" if doc.mode != "week" else "timetable")) if p)
    base = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip("-.") or "timetable"
    return f"timetable-{base[:80]}.{fmt}"
