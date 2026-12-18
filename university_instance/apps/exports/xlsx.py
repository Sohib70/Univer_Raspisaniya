"""Excel rendering of a ``services.Document`` (openpyxl).

Sheets: one weekly grid per section (named after the section), then a flat "Lessons" list of everything exported (sortable /
filterable in Excel). Every text that comes from the database is written through ``escape_formula``: a subject called
``=HYPERLINK(...)`` must stay text in the file (formula injection).
"""
from __future__ import annotations

from django.utils.dateformat import format as date_format
from django.utils.translation import gettext as _

import io
import re

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from apps.imports.validators import escape_formula

from . import services

KIND_FILL = {"lecture": "E0E7FF", "practice": "D1FAE5", "lab": "FEF3C7"}
THIN = Side(style="thin", color="CBD5E1")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="4F46E5")
_BAD_SHEET_CHARS = re.compile(r"[\[\]\*\?/\\:]")


def sheet_title(text, used):
    base = _BAD_SHEET_CHARS.sub(" ", text).strip().strip("'") or "Sheet"
    title, n = base[:31], 1
    while title.lower() in used:
        n += 1
        suffix = f" ({n})"
        title = base[:31 - len(suffix)] + suffix
    used.add(title.lower())
    return title


def _header(ws, doc, section, ncols):
    ws.cell(row=1, column=1, value=escape_formula(section.title)).font = Font(bold=True, size=14)
    sub = " · ".join([doc.title, services.status_text_of(doc)] + doc.filters)
    ws.cell(row=2, column=1, value=escape_formula(sub)).font = Font(size=9, color="475569")
    ws.cell(row=3, column=1, value=escape_formula(_("%(university)s · generated %(when)s by %(who)s") % {"university": doc.university, "when": date_format(doc.generated_at, "j E Y H:i"), "who": doc.generated_by})).font = Font(size=8, color="64748B")
    if not doc.published:
        ws.cell(row=4, column=1, value=_("NOT PUBLISHED - this is not the official timetable")).font = Font(bold=True, color="DC2626")


def _grid_sheet(wb, doc, section, times, used):
    ws = wb.create_sheet(sheet_title(section.title, used))
    days = section.grid["days"]
    _header(ws, doc, section, len(days) + 1)
    top = 6
    ws.cell(row=top, column=1, value=_("Lesson"))
    for j, (__, name) in enumerate(days, start=2):
        ws.cell(row=top, column=j, value=name)
    for cell in ws[top]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = BORDER
    merges = []
    index = {row["slot"]: i for i, row in enumerate(section.grid["rows"])}
    for i, row in enumerate(section.grid["rows"], start=top + 1):
        start, end = times[row["slot"]]
        c = ws.cell(row=i, column=1, value=f"{row['slot']}\n{start:%H:%M}-{end:%H:%M}")
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.font = Font(bold=True)
        c.border = BORDER
        longest = 1
        for j, cell in enumerate(row["cells"], start=2):
            target = ws.cell(row=i, column=j)
            target.border = BORDER
            target.alignment = Alignment(vertical="top", wrap_text=True)
            if cell["covered"]:
                target.fill = PatternFill("solid", fgColor="F1F5F9")
            if not cell["entries"]:
                continue
            blocks = ["\n".join(services.cell_lines(e, section.omit)) for e in cell["entries"]]
            target.value = escape_formula("\n\n".join(blocks))
            target.fill = PatternFill("solid", fgColor=KIND_FILL.get(cell["entries"][0]["kind"], "F1F5F9"))
            longest = max(longest, sum(len(b.splitlines()) for b in blocks) + len(blocks) - 1)
            if len(cell["entries"]) == 1 and cell["entries"][0]["span"] > 1:
                span = cell["entries"][0]["span"]
                below = [section.grid["rows"][index[row["slot"] + k]]["cells"][j - 2]["entries"] for k in range(1, span) if row["slot"] + k in index]
                if not any(below):
                    merges.append((i, j, min(top + len(section.grid["rows"]), i + span - 1)))
        ws.row_dimensions[i].height = max(34, 12.5 * longest + 4)
    for i, j, last in merges:
        if last > i:
            ws.merge_cells(start_row=i, start_column=j, end_row=last, end_column=j)
    ws.column_dimensions["A"].width = 12
    for j in range(2, len(days) + 2):
        ws.column_dimensions[get_column_letter(j)].width = 30
    ws.freeze_panes = ws.cell(row=top + 1, column=2)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = f"{top}:{top}"
    return ws


def _list_sheet(wb, doc, times, used):
    ws = wb.create_sheet(sheet_title(_("Lessons"), used))
    headers = [_("Section"), _("Day"), _("Lesson"), _("From"), _("To"), _("Subject code"), _("Subject"), _("Type"), _("Teacher"), _("Room"), _("Building"), _("Groups")]
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = HEAD_FILL
        cell.alignment = Alignment(vertical="center")
    for section in doc.sections:
        for e in section.entries:
            start, end = times[e["start"]][0], times[e["end"]][1]
            lessons = str(e["start"]) if e["span"] == 1 else f"{e['start']}-{e['end']}"
            ws.append([escape_formula(v) for v in (section.title, e["day_name"], lessons, start.strftime("%H:%M"), end.strftime("%H:%M"), e["subject_code"],
                                                    e["subject_name"], e["kind_label"], e["teacher_name"], e["room_label"], e["building"],
                                                    ", ".join(e["group_names"]))])
    for letter, width in zip("ABCDEFGHIJKL", (26, 12, 8, 8, 8, 14, 34, 12, 28, 18, 22, 24)):
        ws.column_dimensions[letter].width = width
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    return ws


def render(doc):
    """.xlsx bytes of the document."""
    from apps.scheduling.grid import load_grid

    grid = load_grid()
    times = {n: (grid.starts[n], grid.ends[n]) for n in grid.slots}
    wb = Workbook()
    wb.remove(wb.active)
    used = set()
    for section in doc.sections:
        _grid_sheet(wb, doc, section, times, used)
    _list_sheet(wb, doc, times, used)
    wb.properties.title = f"{doc.university}: {doc.title}"
    wb.properties.creator = "UniSchedule"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
