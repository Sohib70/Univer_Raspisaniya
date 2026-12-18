"""Excel import pipeline: upload -> validate (never writes domain data) -> preview -> confirm (ONE transaction) -> history.

Rules that matter
-----------------
* ``start_job`` checks the upload (extension, size, zip safety, row limit) and every row, then stores the file under
  ``MEDIA_ROOT/imports/<random>.xlsx`` and an ``ImportJob`` in state VALIDATED. A rejected file is never stored.
* ``commit_job`` re-reads the stored file and validates it AGAIN against the current data (the university may have changed
  since the preview), then applies every valid row inside a single database transaction. Any failure rolls everything back.
  When rows have errors, the caller must say explicitly that only the valid rows should be imported (``valid_only``).
* Import needs the permission ``import.run`` AND the manage permission of the entity (``Spec.perm``). Lookups inside the
  specs honour the importing user's data scope (see ``entities.Context``).
* Everything is audited (``import.validate`` / ``import.commit`` / ``import.failed`` / ``import.delete``).

``ImportJob.errors`` holds ``{"row": n, "messages": [...], "columns": [...]}`` per bad row. A failed commit adds one entry
``{"row": 0, "fatal": True, "messages": [...]}`` that is not counted as a bad row.
"""
import logging
import os
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from io import BytesIO
from threading import Lock

from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.base import ContentFile
from django.core.paginator import Paginator
from django.db import transaction
from django.http import Http404

from apps.accounts import scope as S
from apps.accounts.permissions import LABELS, has_perm
from apps.audit.services import record
from apps.core import uploads
from apps.core.i18n import english
from apps.core.services import UserFacingError

from . import entities, parsers
from . import validators as V
from .models import ImportJob
from django.utils.translation import gettext as _

log = logging.getLogger(__name__)

PREVIEW_PAGE_SIZE = 25
JOBS_PAGE_SIZE = 10
SHOW_CHOICES = ("errors", "valid", "all")
MAX_FILENAME = 120


# ------------------------------------------------------------------------------------------------ permissions
def can_import(user, spec):
    return has_perm(user, "import.run") and has_perm(user, spec.perm)


def get_spec_for(user, key):
    """The Spec for ``key``; 404 for an unknown key, PermissionDenied without import.run + the entity's manage permission."""
    spec = entities.get_spec(key)
    if spec is None:
        raise Http404(_("Unknown import type."))
    if not can_import(user, spec):
        raise PermissionDenied(_("You are not allowed to import this kind of data."))
    return spec


def entity_cards(user):
    """Every importable entity in dependency order (the order of ``entities.SPECS``) with what the user may do with it."""
    cards = []
    for spec in entities.SPECS:
        allowed = can_import(user, spec)
        cards.append({"spec": spec, "key": spec.key, "order": spec.order, "label": spec.label, "icon": spec.icon,
                      "description": spec.description, "allowed": allowed, "needs": LABELS.get(spec.perm, spec.perm),
                      "columns": [{"header": c.header, "required": c.required, "example": c.example, "help": _(c.help) if c.help else "",
                                   "allowed": ", ".join(c.allowed)} for c in spec.columns]})
    return cards


def visible_jobs(user):
    """Jobs a user may see: their own; the University Admin sees every job of the university."""
    qs = ImportJob.objects.select_related("created_by")
    if user.is_superuser or getattr(user, "role", "") == "university_admin":
        return qs
    return qs.filter(created_by=user)


def get_job(user, pk):
    """A job the user may see and still may import with, or 404 / 403."""
    job = visible_jobs(user).filter(pk=pk).first()
    if job is None:
        raise Http404(_("Unknown import."))
    spec = entities.get_spec(job.entity)
    if spec is None or not can_import(user, spec):
        raise PermissionDenied(_("You are not allowed to import this kind of data."))
    return job


def entity_label(job):
    spec = entities.BY_KEY.get(job.entity)
    return spec.label if spec else job.entity


# ------------------------------------------------------------------------------------------------ analysis
@dataclass
class Analysis:
    total: int = 0
    valid: list = field(default_factory=list)            # [(row number, entities.Cleaned)]
    errors: list = field(default_factory=list)           # [{"row", "messages", "columns"}]
    unknown_columns: list = field(default_factory=list)


def map_columns(spec, table):
    """Per-column canonical names (None = not recognised) + the list of ignored header names. Raises WorkbookError when the
    file cannot be used at all (a required column is missing, or a column appears twice)."""
    accepted = spec.header_map()
    canon = [accepted.get(h) for h in table.headers]
    seen = {}
    for index, name in enumerate(canon):
        if name is None:
            continue
        if name in seen:
            raise parsers.WorkbookError(_("The column '%(label)s' appears more than once. Keep one column per field.") % {"label": spec.col(name).display})
        seen[name] = index
    missing = [c.header for c in spec.columns if c.required and c.name not in seen]
    if missing:
        raise parsers.WorkbookError(_("Required column(s) missing: %(columns)s. Download the template to see the expected columns.")
                                    % {"columns": ", ".join(missing)})
    unknown = [h for h, c in zip(table.headers, canon) if c is None and h]
    return canon, unknown


def _restore_pending(ctx, snapshot):
    ctx.pending.clear()
    if snapshot:
        ctx.pending.update(snapshot)


def analyse(spec, user, table):
    """Check every row. Pure reading: nothing is written. Returns ``(Analysis, Context)``."""
    canon, unknown = map_columns(spec, table)
    ctx = entities.Context(user)
    out = Analysis(total=len(table.rows), unknown_columns=unknown)
    seen = {}
    for number, raw in table.rows:
        values = {name: value for name, value in zip(canon, raw) if name}
        reader = entities.Reader(spec, values)
        before = dict(ctx.pending) if ctx.pending else None
        try:
            cleaned = spec.clean(reader, ctx)
        except Exception:  # noqa: BLE001 - one broken row must not stop the report for the others
            log.exception("import %s: row %s could not be checked", spec.key, number)
            _restore_pending(ctx, before)
            out.errors.append({"row": number, "messages": [_("This row could not be checked because of an unexpected problem.")],
                               "columns": []})
            continue
        if cleaned is None or not reader.ok:
            if reader.ok:
                reader.fail_row(_("This row could not be read."))
            _restore_pending(ctx, before)
            out.errors.append({"row": number, "messages": list(reader.problems), "columns": list(reader.bad)})
            continue
        first = seen.get(cleaned.key)
        if first is not None:
            _restore_pending(ctx, before)
            out.errors.append({"row": number, "columns": [],
                               "messages": [_("Duplicate of row %(row)s: the same %(key)s appears twice in this file.") % {"row": first, "key": spec.key_label}]})
            continue
        seen[cleaned.key] = number
        out.valid.append((number, cleaned))
    return out, ctx


# ------------------------------------------------------------------------------------------------ files
def read_upload(upload):
    """Bytes of an acceptable upload. Raises UserFacingError for a missing, wrong-type, empty or oversized file."""
    if upload is None:
        raise UserFacingError(_("Choose an Excel (.xlsx) file to upload."))
    limit = settings.MAX_UPLOAD_BYTES
    try:
        uploads.validate_excel(upload)
    except DjangoValidationError as exc:
        raise UserFacingError(exc.messages[0]) from exc
    upload.seek(0)
    data = upload.read(limit + 1)
    if len(data) > limit:
        raise UserFacingError(_("The file is larger than %(value)s MB.") % {"value": limit // (1024 * 1024)})
    return data


def safe_filename(name):
    base = os.path.basename(str(name or "import.xlsx")).replace("\x00", "")
    cleaned = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"/\\|?*').strip() or "import.xlsx"
    return cleaned[:MAX_FILENAME]


_TABLE_CACHE = OrderedDict()
_TABLE_LOCK = Lock()
_TABLE_CACHE_SIZE = 4


def job_table(job):
    """The parsed workbook of a job (small in-process cache: the preview pages and the export read it repeatedly)."""
    try:
        path = job.file.path
        stat = os.stat(path)
    except (ValueError, OSError):
        raise UserFacingError(_("The uploaded file is no longer available. Upload it again.")) from None
    key = (path, stat.st_size, stat.st_mtime_ns)
    with _TABLE_LOCK:
        if key in _TABLE_CACHE:
            _TABLE_CACHE.move_to_end(key)
            return _TABLE_CACHE[key]
    with open(path, "rb") as fh:
        table = parsers.read_table(BytesIO(fh.read()))
    with _TABLE_LOCK:
        _TABLE_CACHE[key] = table
        while len(_TABLE_CACHE) > _TABLE_CACHE_SIZE:
            _TABLE_CACHE.popitem(last=False)
    return table


def job_row_errors(job):
    return [e for e in (job.errors or []) if not e.get("fatal")]


def job_failure(job):
    for entry in job.errors or []:
        if entry.get("fatal"):
            return "; ".join(entry.get("messages", []))
    return ""


def display_value(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    text = str(value)
    return text if len(text) <= 300 else text[:297] + "..."


# ------------------------------------------------------------------------------------------------ jobs
def start_job(user, key, upload):
    """Validate an upload and keep it for confirmation. Nothing but the ImportJob (and its file) is written."""
    spec = get_spec_for(user, key)
    data = read_upload(upload)
    table = parsers.read_table(BytesIO(data))          # WorkbookError (a UserFacingError) for unusable files
    if not table.rows:
        raise parsers.WorkbookError(_("The file has a header row but no data rows. Fill in the 'Data' sheet and upload it again."))
    analysis, __ = analyse(spec, user, table)
    job = ImportJob(entity=spec.key, filename=safe_filename(getattr(upload, "name", "")), status=ImportJob.Status.VALIDATED,
                    total_rows=analysis.total, valid_rows=len(analysis.valid), error_rows=len(analysis.errors),
                    errors=analysis.errors, created_by=user)
    stored = None
    try:
        with transaction.atomic():
            job.file.save(f"{uuid.uuid4().hex}.xlsx", ContentFile(data), save=False)
            stored = job.file.name
            job.save()
            record("import.validate", job, user=user, repr_=f"Import {english(spec.label)}: {job.filename}",
                   changes={"entity": spec.key, "total": job.total_rows, "valid": job.valid_rows, "errors": job.error_rows})
    except Exception:
        if stored:
            job.file.storage.delete(stored)
        raise
    return job


def commit_job(user, job, *, valid_only=False):
    """Apply the valid rows of a validated job in ONE transaction. Returns the updated job."""
    spec = get_spec_for(user, job.entity)
    failure = None
    with transaction.atomic():
        locked = ImportJob.objects.select_for_update().get(pk=job.pk)
        if locked.status != ImportJob.Status.VALIDATED:
            raise UserFacingError(_("This import was already processed."))
        table = job_table(locked)
        analysis, ctx = analyse(spec, user, table)
        if len(analysis.errors) != locked.error_rows or len(analysis.valid) != locked.valid_rows:
            locked.total_rows, locked.valid_rows = analysis.total, len(analysis.valid)
            locked.error_rows, locked.errors = len(analysis.errors), analysis.errors
            locked.save(update_fields=["total_rows", "valid_rows", "error_rows", "errors"])
            if analysis.errors and not valid_only:
                raise UserFacingError(_("The data changed since this file was checked. Review the result below and confirm again."))
        if analysis.errors and not valid_only:
            raise UserFacingError(_("Some rows have errors. Fix the file and upload it again, or choose "
                                  "'Import valid rows only' to skip them."))
        if not analysis.valid:
            raise UserFacingError(_("There are no valid rows to import."))
        created = updated = 0
        current_row = None
        try:
            with transaction.atomic():                       # savepoint: a failure undoes every row of the job
                for current_row, cleaned in analysis.valid:
                    __, was_created = spec.apply(cleaned, ctx)
                    created += int(was_created)
                    updated += int(not was_created)
        except Exception as exc:  # noqa: BLE001
            log.exception("import job %s failed at row %s", locked.pk, current_row)
            locked.status = ImportJob.Status.FAILED
            locked.created_count = locked.updated_count = 0
            if current_row:
                message = _("Row %(row)s: the record could not be saved (%(error)s). Nothing was imported; the whole file was rolled back.") % {
                    "row": current_row, "error": type(exc).__name__}
            else:
                message = _("The record could not be saved (%(error)s). Nothing was imported; the whole file was rolled back.") % {
                    "error": type(exc).__name__}
            locked.errors = list(job_row_errors(locked)) + [{"row": 0, "fatal": True, "messages": [message]}]
            locked.save(update_fields=["status", "created_count", "updated_count", "errors"])
            record("import.failed", locked, user=user, repr_=f"Import {english(spec.label)}: {locked.filename}",
                   changes={"entity": spec.key, "row": current_row, "error": type(exc).__name__})
            failure = message
        else:
            locked.status = ImportJob.Status.IMPORTED
            locked.created_count, locked.updated_count = created, updated
            locked.total_rows, locked.valid_rows = analysis.total, len(analysis.valid)
            locked.error_rows, locked.errors = len(analysis.errors), analysis.errors
            locked.save(update_fields=["status", "created_count", "updated_count", "total_rows", "valid_rows",
                                       "error_rows", "errors"])
            record("import.commit", locked, user=user, repr_=f"Import {english(spec.label)}: {locked.filename}",
                   changes={"entity": spec.key, "created": created, "updated": updated, "skipped_rows": len(analysis.errors)})
    if failure:
        raise UserFacingError(failure)
    return locked


def delete_job(user, job):
    """Discard a validated job or remove a finished one from the history. Imported data is never touched."""
    spec = get_spec_for(user, job.entity)
    snapshot = {"entity": job.entity, "status": job.status, "filename": job.filename}
    stored = job.file.name if job.file else None
    storage = job.file.storage
    pk = job.pk
    with transaction.atomic():
        job.delete()
        record("import.delete", None, user=user, model="imports.ImportJob", object_id=str(pk),
               repr_=f"Import {english(spec.label)}: {snapshot['filename']}", changes=snapshot)
    if stored:
        try:
            storage.delete(stored)
        except OSError:
            log.warning("could not delete import file %s", stored)


# ------------------------------------------------------------------------------------------------ preview rows
def column_labels(spec, table):
    """Display label per file column: the spec's label for a known column, the file's own header otherwise."""
    accepted = spec.header_map()
    labels = []
    for h in table.headers:
        name = accepted.get(h)
        labels.append(spec.col(name).display if name else (h or _("(no header)")))
    return labels


def rows_page(job, show="", page=1):
    """One page of the preview table: ``show`` = errors | valid | all (default: errors when there are any, else all)."""
    spec = entities.get_spec(job.entity)
    table = job_table(job)
    errs = {e["row"]: e for e in job_row_errors(job)}
    if show not in SHOW_CHOICES:
        show = "errors" if errs else "all"
    items = []
    for number, values in table.rows:
        entry = errs.get(number)
        if (show == "errors" and entry is None) or (show == "valid" and entry is not None):
            continue
        items.append({"row": number, "ok": entry is None, "messages": entry["messages"] if entry else [],
                      "bad_columns": set(entry.get("columns", [])) if entry else set(),
                      "cells": [display_value(v) for v in values]})
    paginator = Paginator(items, PREVIEW_PAGE_SIZE)
    return {"show": show, "page": paginator.get_page(page), "headers": column_labels(spec, table),
            "canon": [spec.header_map().get(h) for h in table.headers], "count": paginator.count}


def jobs_page(user, status="", page=1):
    qs = visible_jobs(user)
    if status in dict(ImportJob.Status.choices):
        qs = qs.filter(status=status)
    paginator = Paginator(qs, JOBS_PAGE_SIZE)
    current = paginator.get_page(page)
    for job in current.object_list:
        job.entity_label = entity_label(job)
        job.entity_icon = entities.BY_KEY[job.entity].icon if job.entity in entities.BY_KEY else "bi-table"
    return current


def page_window(page, span=2):
    total, cur = page.paginator.num_pages, page.number
    wanted = sorted({1, total, *range(max(1, cur - span), min(total, cur + span) + 1)})
    out, prev = [], 0
    for n in wanted:
        if n - prev > 1:
            out.append("…")
        out.append(n)
        prev = n
    return out


# ------------------------------------------------------------------------------------------------ error export
def error_workbook(job):
    """.xlsx of the rows that had errors: the original cells + an 'Errors' column. Sheet name 'Data' and canonical headers,
    so the corrected file can be uploaded again as it is. Every text cell is written through ``escape_formula``."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    spec = entities.get_spec(job.entity)
    table = job_table(job)
    errs = {e["row"]: e for e in job_row_errors(job)}
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    labels = column_labels(spec, table)
    accepted = spec.header_map()
    headers = [spec.col(accepted[h]).header if accepted.get(h) else (h or "") for h in table.headers] + [_("Errors")]
    ws.append([V.escape_formula(h) for h in headers])
    for cell in ws[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="B91C1C" if cell.column == len(headers) else "4F46E5")
    text_cols = {i + 1 for i, h in enumerate(table.headers) if accepted.get(h) and spec.col(accepted[h]).as_text}
    for number, values in table.rows:
        entry = errs.get(number)
        if entry is None:
            continue
        row = [V.escape_formula(v) if isinstance(v, str) else v for v in values]
        row.append(V.escape_formula("; ".join(entry["messages"])))
        ws.append(row)
        for col in text_cols:
            ws.cell(row=ws.max_row, column=col).number_format = "@"
        ws.cell(row=ws.max_row, column=len(headers)).alignment = Alignment(wrap_text=True, vertical="top")
    for index, label in enumerate(labels + [_("Errors")], start=1):
        ws.column_dimensions[ws.cell(row=1, column=index).column_letter].width = 70 if label == "Errors" else max(14, min(36, len(label) + 4))
    ws.freeze_panes = "A2"
    out = BytesIO()
    wb.save(out)
    return out.getvalue()


def summary(job):
    spec = entities.BY_KEY.get(job.entity)
    return {"spec": spec, "entity_label": entity_label(job), "failure": job_failure(job),
            "can_commit": job.status == ImportJob.Status.VALIDATED and job.valid_rows > 0,
            "unfinished": job.status == ImportJob.Status.VALIDATED, "dean_scope": S is not None}


# ------------------------------------------------------------------------------------------------ template
TEMPLATE_ROWS = 2000            # rows pre-formatted as text / with drop-downs; the importer itself accepts up to MAX_IMPORT_ROWS


def template_filename(spec):
    return f"unischedule-{spec.key}-template.xlsx"


def template_workbook(spec):
    """Empty import template of an entity: sheet 'Data' (headers only - an example row would be imported by mistake when the
    template is uploaded as it is) and sheet 'Help' (what every column means, whether it is required, an example, allowed values).

    Required columns are marked with ``*`` (the importer ignores the star). Code / ID columns are formatted as text so Excel keeps
    leading zeros, and yes/no style columns get a drop-down.
    """
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.datavalidation import DataValidation

    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append([c.header for c in spec.columns])
    for index, col in enumerate(spec.columns, start=1):
        cell = ws.cell(row=1, column=index)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="4F46E5" if col.required else "6B7280")
        cell.alignment = Alignment(vertical="center", wrap_text=True)
        letter = get_column_letter(index)
        ws.column_dimensions[letter].width = max(16, min(40, len(col.header) + 6))
        if col.as_text:
            for r in range(2, TEMPLATE_ROWS + 2):
                ws.cell(row=r, column=index).number_format = "@"
        options = ",".join(col.allowed)
        if col.allowed and len(options) <= 250:
            dv = DataValidation(type="list", formula1=f'"{options}"', allow_blank=not col.required, showErrorMessage=False)
            dv.add(f"{letter}2:{letter}{TEMPLATE_ROWS + 1}")
            ws.add_data_validation(dv)
    ws.row_dimensions[1].height = 30
    ws.freeze_panes = "A2"

    help_ws = wb.create_sheet("Help")
    help_ws.append([_("%(label)s: columns") % {"label": spec.label}, "", "", "", ""])
    help_ws["A1"].font = Font(bold=True, size=13)
    help_ws.append([V.escape_formula(str(spec.description))])
    help_ws.append([])
    help_ws.append([_("Column"), _("Required"), _("Example"), _("Allowed values"), _("Notes")])
    for cell in help_ws[4]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="4F46E5")
    for col in spec.columns:
        help_ws.append([col.display, _("yes") if col.required else _("no"), V.escape_formula(col.example), ", ".join(col.allowed),
                    V.escape_formula(_(col.help) if col.help else "")])
    for letter, width in zip("ABCDE", (26, 10, 34, 28, 60)):
        help_ws.column_dimensions[letter].width = width
    help_ws.append([])
    help_ws.append([_("Fill in the 'Data' sheet, one record per row. Columns marked * must not be empty. Existing records with the same "
                      "%(key)s are updated, new ones are created.") % {"key": spec.key_label}])
    out = BytesIO()
    wb.save(out)
    return out.getvalue()
