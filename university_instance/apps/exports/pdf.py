"""PDF rendering of a ``services.Document`` (reportlab, A4 landscape, one weekly grid per section).

* Fonts: DejaVu Sans is bundled in ``fonts/`` (Uzbek Latin ʻ, Cyrillic, №, dashes) - the standard PDF fonts cannot show them.
* Every piece of text coming from the database goes through ``escape`` before it enters a Paragraph (reportlab parses a mini-XML).
* A timetable that is not PUBLISHED carries a diagonal DRAFT watermark and a status line, so a printed draft is never mistaken
  for the official one.
"""
from __future__ import annotations

import io
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import services
from django.utils.dateformat import format as date_format
from django.utils.translation import gettext as _

FONT_DIR = Path(__file__).resolve().parent / "fonts"
REGULAR, BOLD, ITALIC = "DejaVuSans", "DejaVuSans-Bold", "DejaVuSans-Oblique"
KIND_FILL = {"lecture": "#E0E7FF", "practice": "#D1FAE5", "lab": "#FEF3C7"}
KIND_EDGE = {"lecture": "#6366F1", "practice": "#10B981", "lab": "#F59E0B"}
_registered = False


def register_fonts():
    global _registered
    if _registered:
        return
    for name, file in ((REGULAR, "DejaVuSans.ttf"), (BOLD, "DejaVuSans-Bold.ttf"), (ITALIC, "DejaVuSans-Oblique.ttf")):
        pdfmetrics.registerFont(TTFont(name, str(FONT_DIR / file)))
    pdfmetrics.registerFontFamily(REGULAR, normal=REGULAR, bold=BOLD, italic=ITALIC, boldItalic=BOLD)
    _registered = True


def _styles():
    return {
        "title": ParagraphStyle("t", fontName=BOLD, fontSize=14, leading=17, spaceAfter=1),
        "sub": ParagraphStyle("s", fontName=REGULAR, fontSize=8, leading=10, textColor=colors.HexColor("#475569")),
        "head": ParagraphStyle("h", fontName=BOLD, fontSize=8, leading=10, alignment=TA_CENTER, textColor=colors.white),
        "time": ParagraphStyle("tm", fontName=REGULAR, fontSize=7, leading=8.5, alignment=TA_CENTER, textColor=colors.HexColor("#334155")),
        "num": ParagraphStyle("n", fontName=BOLD, fontSize=10, leading=11, alignment=TA_CENTER),
        "name": ParagraphStyle("nm", fontName=BOLD, fontSize=7.2, leading=8.6),
        "line": ParagraphStyle("l", fontName=REGULAR, fontSize=6.4, leading=7.7, textColor=colors.HexColor("#334155")),
    }


def _entry_box(entry, width, st, omit):
    lines = services.cell_lines(entry, omit)
    parts = [Paragraph(escape(lines[0]), st["name"])] + [Paragraph(escape(t), st["line"]) for t in lines[1:]]
    span = entry["span"]
    if span > 1:
        parts.insert(0, Paragraph(_("%(n)s lessons in a row") % {"n": span}, st["line"]))
    box = Table([[parts]], colWidths=[width])
    box.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), colors.HexColor(KIND_FILL.get(entry["kind"], "#F1F5F9"))),
                             ("LINEBEFORE", (0, 0), (0, -1), 1.6, colors.HexColor(KIND_EDGE.get(entry["kind"], "#94A3B8"))),
                             ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 2),
                             ("TOPPADDING", (0, 0), (-1, -1), 1.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5)]))
    return box


def _section_table(section, grid_times, width, st):
    days = section.grid["days"]
    first_w = 20 * mm
    col_w = (width - first_w) / max(1, len(days))
    data = [[Paragraph("", st["head"])] + [Paragraph(escape(name), st["head"]) for _, name in days]]
    rows = section.grid["rows"]
    style = [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#4F46E5")), ("VALIGN", (0, 0), (-1, -1), "TOP"),
             ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")), ("VALIGN", (0, 1), (0, -1), "MIDDLE"),
             ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2), ("TOPPADDING", (0, 0), (-1, -1), 2),
             ("BOTTOMPADDING", (0, 0), (-1, -1), 2)]
    index = {row["slot"]: i for i, row in enumerate(rows)}
    for i, row in enumerate(rows, start=1):
        start, end = grid_times[row["slot"]]
        data.append([[Paragraph(str(row["slot"]), st["num"]), Paragraph(f"{start:%H:%M}<br/>{end:%H:%M}", st["time"])]] + [[] for _ in days])
        for j, cell in enumerate(row["cells"], start=1):
            if cell["covered"]:
                style.append(("BACKGROUND", (j, i), (j, i), colors.HexColor("#F1F5F9")))
            data[i][j] = [_entry_box(e, col_w - 4, st, section.omit) for e in cell["entries"]]
            # a single block of several lessons spans its rows when nothing else starts underneath
            if len(cell["entries"]) == 1 and cell["entries"][0]["span"] > 1:
                span = cell["entries"][0]["span"]
                below = [rows[index[row["slot"] + k]]["cells"][j - 1]["entries"] for k in range(1, span) if row["slot"] + k in index]
                if not any(below):
                    style.append(("SPAN", (j, i), (j, min(len(rows), i + span - 1))))
    table = Table(data, colWidths=[first_w] + [col_w] * len(days), repeatRows=1)
    table.setStyle(TableStyle(style))
    return table


class _Canvas:
    """Page footer with 'Page x of y' and the DRAFT watermark."""

    @staticmethod
    def make(doc):
        from reportlab.pdfgen import canvas

        class Numbered(canvas.Canvas):
            def __init__(self, *a, **kw):
                super().__init__(*a, **kw)
                self._saved = []

            def showPage(self):
                self._saved.append(dict(self.__dict__))
                self._startPage()

            def save(self):
                total = len(self._saved)
                for state in self._saved:
                    self.__dict__.update(state)
                    self._decorate(total)
                    super().showPage()
                super().save()

            def _decorate(self, total):
                w, h = self._pagesize
                if not doc.published:
                    self.saveState()
                    self.setFillColor(colors.Color(0.86, 0.15, 0.15, alpha=0.08))
                    self.setFont(BOLD, 96)
                    self.translate(w / 2, h / 2)
                    self.rotate(30)
                    self.drawCentredString(0, 0, _("NOT PUBLISHED"))
                    self.restoreState()
                self.saveState()
                self.setFont(REGULAR, 6.5)
                self.setFillColor(colors.HexColor("#64748B"))
                self.drawString(10 * mm, 6 * mm, f"UniSchedule · {doc.university} · {date_format(doc.generated_at, 'j E Y H:i')} · {doc.generated_by}")
                self.drawRightString(w - 10 * mm, 6 * mm, _("Page %(n)s of %(total)s") % {"n": self._pageNumber, "total": total})
                self.restoreState()

        return Numbered


def render(doc):
    """PDF bytes of the document."""
    register_fonts()
    st = _styles()
    from apps.scheduling.grid import load_grid

    grid = load_grid()
    times = {n: (grid.starts[n], grid.ends[n]) for n in grid.slots}
    buf = io.BytesIO()
    page = landscape(A4)
    margin = 10 * mm
    pdf = SimpleDocTemplate(buf, pagesize=page, leftMargin=margin, rightMargin=margin, topMargin=9 * mm, bottomMargin=12 * mm,
                            title=_("%(university)s: %(title)s") % {"university": doc.university, "title": doc.title}, author="UniSchedule", subject="Timetable")
    width = page[0] - 2 * margin
    flow = []
    for n, section in enumerate(doc.sections):
        if n:
            flow.append(PageBreak())
        sub = [doc.title, services.status_text_of(doc)] + doc.filters
        flow += [Paragraph(escape(section.title), st["title"]), Paragraph(escape(" · ".join(sub)), st["sub"]), Spacer(1, 3 * mm),
                 _section_table(section, times, width, st)]
        flow += [Spacer(1, 2 * mm), Paragraph(f"{section.count} lesson{'s' if section.count != 1 else ''}", st["sub"])]
    pdf.build(flow, canvasmaker=_Canvas.make(doc))
    return buf.getvalue()
