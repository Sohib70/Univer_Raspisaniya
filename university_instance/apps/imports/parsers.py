"""Safe reading of an uploaded .xlsx file.

An .xlsx is a zip of XML parts, so the first line of defence is to inspect the zip BEFORE any XML is parsed (zip bombs, too many
parts, macros). The workbook is then opened read-only with ``data_only=True``: formulas are never evaluated, only the values
Excel cached are read. The result is plain python: a list of headers and a list of (row number, values).
"""
import zipfile
from dataclasses import dataclass

from django.conf import settings

from apps.core.services import UserFacingError
from django.utils.translation import gettext as _

MAX_PARTS = 300
MAX_UNCOMPRESSED_BYTES = 80 * 1024 * 1024        # all parts together, once expanded
MAX_RATIO = 200                                  # one part may not expand by more than this factor
MAX_COLUMNS = 60
FORBIDDEN_PARTS = ("vbaproject.bin", "macrosheets/", "activex/", "embeddings/")


class WorkbookError(UserFacingError):
    """The file as a whole cannot be used (not a workbook, too large, no data ...)."""


@dataclass
class Table:
    headers: list            # normalised header per column ('' when the header cell is empty)
    rows: list               # [(row_number, [raw value per column])] - rows that are completely empty are dropped
    sheet: str = ""


def max_rows():
    return int(getattr(settings, "MAX_IMPORT_ROWS", 20000))


_APOSTROPHES = dict.fromkeys(map(ord, "'\u2018\u2019\u02bb\u02bc`\u00b4"), None)


def strip_apostrophes(text):
    """Uzbek spells the same word with several apostrophe characters (' ‘ ’ ʻ ʼ `): none of them matters when matching."""
    return str(text).translate(_APOSTROPHES)


def normalise_header(value):
    """'Faculty Code *' -> 'faculty_code'. Apostrophes are dropped, so "Oʻqituvchi" and "O'qituvchi" are the same header."""
    text = "" if value is None else strip_apostrophes(value).strip().lower().rstrip("*").strip()
    return "_".join(text.replace("-", " ").replace("_", " ").split())


def check_zip_safety(fileobj):
    try:
        fileobj.seek(0)
        with zipfile.ZipFile(fileobj) as zf:
            infos = zf.infolist()
            if len(infos) > MAX_PARTS:
                raise WorkbookError(_("This workbook has too many internal parts."))
            total = 0
            for info in infos:
                name = info.filename.lower()
                if any(bad in name for bad in FORBIDDEN_PARTS):
                    raise WorkbookError(_("Workbooks with macros or embedded objects are not accepted. Save a plain .xlsx."))
                if info.flag_bits & 0x1:
                    raise WorkbookError(_("Password-protected workbooks are not accepted."))
                total += info.file_size
                if total > MAX_UNCOMPRESSED_BYTES:
                    raise WorkbookError(_("This workbook expands to an unreasonable size."))
                if info.compress_size and info.file_size > 1024 * 1024 and info.file_size / info.compress_size > MAX_RATIO:
                    raise WorkbookError(_("This workbook looks like a compression bomb and was rejected."))
            if "xl/workbook.xml" not in {i.filename for i in infos}:
                raise WorkbookError(_("This is not an Excel workbook."))
    except zipfile.BadZipFile as exc:
        raise WorkbookError(_("This is not a valid .xlsx file.")) from exc
    finally:
        fileobj.seek(0)


def read_table(fileobj, *, preferred_sheet="Data"):
    """Read the header row (row 1) and every non-empty data row of the first usable sheet."""
    from openpyxl import load_workbook

    check_zip_safety(fileobj)
    try:
        wb = load_workbook(fileobj, read_only=True, data_only=True)
    except Exception as exc:  # noqa: BLE001 - openpyxl raises many types for broken files
        raise WorkbookError(_("Could not read this Excel file. Is it a valid, unprotected .xlsx?")) from exc
    try:
        names = wb.sheetnames
        if not names:
            raise WorkbookError(_("The workbook has no sheets."))
        sheet = preferred_sheet if preferred_sheet in names else names[0]
        ws = wb[sheet]
        limit = max_rows()
        raw_cap = limit * 2 + 1000         # a spoofed sheet dimension must not make us walk millions of empty rows
        headers, rows, seen = None, [], 0
        for number, values in enumerate(ws.iter_rows(values_only=True, max_col=MAX_COLUMNS + 1), start=1):
            if number > raw_cap:
                raise WorkbookError(_("The sheet is too large (more than %(limit)s rows).") % {"limit": limit})
            if headers is None:
                # read-only mode pads every row with None up to max_col, so only a filled cell beyond the limit counts
                used = len(values)
                while used and values[used - 1] is None:
                    used -= 1
                if used > MAX_COLUMNS:
                    raise WorkbookError(_("The sheet has more than %(MAX_COLUMNS)s columns.") % {"MAX_COLUMNS": MAX_COLUMNS})
                headers = [normalise_header(v) for v in values[:used]]
                while headers and not headers[-1]:
                    headers.pop()
                if not any(headers):
                    raise WorkbookError(_("The first row must contain the column names (see the template)."))
                continue
            vals = list(values[:len(headers)]) + [None] * max(0, len(headers) - len(values))
            if all(v is None or (isinstance(v, str) and not v.strip()) for v in vals):
                continue
            seen += 1
            if seen > limit:
                raise WorkbookError(_("The file has more than %(limit)s rows. Split it into smaller files.") % {"limit": limit})
            rows.append((number, vals))
        if headers is None:
            raise WorkbookError(_("The sheet is empty."))
        return Table(headers=headers, rows=rows, sheet=sheet)
    finally:
        wb.close()
