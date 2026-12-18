"""Excel import: file safety, row validation, preview, all-or-nothing commit, permissions, job isolation, downloads."""
import io
import zipfile

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client
from django.urls import reverse
from openpyxl import Workbook, load_workbook

from apps.audit.models import AuditLog
from apps.departments.models import Department
from apps.faculties.models import Faculty
from apps.imports import entities, parsers, services
from apps.imports.models import ImportJob
from apps.core.services import UserFacingError
from tests import factories as F

pytestmark = pytest.mark.django_db
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FACULTY_HEADERS = ["Name *", "Code *", "Description", "Active"]


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"
    return settings.MEDIA_ROOT


def sheet(headers, rows, title="Data"):
    wb = Workbook()
    ws = wb.active
    ws.title = title
    ws.append(headers)
    for r in rows:
        ws.append(r)
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            if isinstance(cell.value, str) and cell.value[:1] == "=":
                cell.data_type = "s"                     # openpyxl would store it as a formula; a user typing '=...' as text is what we test
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def upload(data, name="data.xlsx"):
    return SimpleUploadedFile(name, data, content_type=XLSX)


def faculty_file(rows=None):
    rows = rows if rows is not None else [["Faculty of Law", "LAW", "Laws", "yes"], ["Faculty of Art", "ART", "", "no"]]
    return sheet(FACULTY_HEADERS, rows)


@pytest.fixture
def admin(db):
    return F.make_user("university_admin")


def login(user):
    c = Client()
    c.force_login(user)
    return c


def ajax(client, url, data=None):
    return client.post(url, data or {}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")


def post_file(client, key, data, name="data.xlsx"):
    return client.post(reverse("import_upload", args=[key]), {"file": upload(data, name)}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")


# ================================================================================================= templates
@pytest.mark.parametrize("spec", entities.SPECS, ids=lambda s: s.key)
def test_every_template_is_readable_by_the_importer_and_has_no_rows(spec):
    """Regression: read-only openpyxl pads rows to max_col, which made EVERY upload look like it had more than 60 columns."""
    data = services.template_workbook(spec())
    table = parsers.read_table(io.BytesIO(data))
    canon, unknown = services.map_columns(spec, table)
    assert table.rows == [] and unknown == [] and len([c for c in canon if c]) == len(spec.columns)
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Data", "Help"]
    assert [c.value for c in wb["Data"][1]] == [c.header for c in spec.columns]


def test_template_marks_required_columns_and_keeps_code_columns_as_text():
    wb = load_workbook(io.BytesIO(services.template_workbook(entities.FacultySpec())))
    assert wb["Data"]["A1"].value == "Name *" and wb["Data"]["C1"].value == "Description"
    assert wb["Data"]["B5"].number_format == "@"                              # leading zeros survive in Excel
    help_rows = [[c.value for c in r] for r in wb["Help"].iter_rows(min_row=5, max_row=8)]
    assert help_rows[0][:2] == ["Name", "yes"] and help_rows[2][1] == "no"


# ================================================================================================= upload + validation
def test_upload_checks_but_never_writes_domain_data(admin, media):
    job = services.start_job(admin, "faculty", upload(faculty_file()))
    assert (job.status, job.total_rows, job.valid_rows, job.error_rows) == ("validated", 2, 2, 0)
    assert not Faculty.objects.exists()                                       # a preview never writes
    assert job.file.name.startswith("imports/") and job.file.name.endswith(".xlsx") and "data" not in job.file.name
    assert (media / job.file.name).exists()
    assert AuditLog.objects.filter(action="import.validate", object_id=str(job.pk)).exists()


def test_row_errors_name_the_row_and_the_column(admin):
    rows = [["Faculty of Law", "LAW", "", "yes"], ["", "BAD CODE!", "", "maybe"], ["Dup", "LAW", "", ""], ["Faculty of Art", "ART", "", "no"]]
    job = services.start_job(admin, "faculty", upload(faculty_file(rows)))
    by_row = {e["row"]: e for e in job.errors}
    assert (job.total_rows, job.valid_rows, job.error_rows) == (4, 2, 2) and set(by_row) == {3, 4}
    assert "name" in by_row[3]["columns"] and "active" in by_row[3]["columns"] and "code" not in by_row[4]["columns"]
    assert "Duplicate of row 2" in by_row[4]["messages"][0]


def test_unknown_columns_are_ignored_and_aliases_work(admin):
    data = sheet(["name", "CODE *", "Notes from me"], [["Faculty of Law", "law", "ignore me"]])
    job = services.start_job(admin, "faculty", upload(data))
    assert job.valid_rows == 1 and not job.errors


@pytest.mark.parametrize("data,message", [
    (sheet(["Name *"], [["x"]]), "Required column"),
    (sheet(["Name *", "Name", "Code *"], [["x", "y", "z"]]), "appears more than once"),
    (sheet(FACULTY_HEADERS, []), "no data rows"),
    (sheet([], []), "first row|empty"),
], ids=["missing-column", "duplicate-column", "no-rows", "empty-sheet"])
def test_unusable_files_are_refused_with_a_reason_and_store_nothing(admin, media, data, message):
    with pytest.raises(UserFacingError) as exc:
        services.start_job(admin, "faculty", upload(data))
    import re
    assert re.search(message, str(exc.value), re.I), str(exc.value)
    assert not ImportJob.objects.exists() and not list(media.rglob("*.xlsx"))


@pytest.mark.parametrize("name,content", [
    ("data.xls", b"\xd0\xcf\x11\xe0 old excel"), ("data.csv", b"Name,Code\nx,y"), ("data.xlsx", b"PK\x03\x04 not really a zip"),
    ("data.xlsx", b"plain text pretending"), ("evil.exe.xlsx", b"MZ\x90\x00"), ("data.xlsx", b""),
], ids=["xls", "csv", "fake-zip", "text", "exe", "empty"])
def test_wrong_files_are_refused(admin, media, name, content):
    with pytest.raises(UserFacingError):
        services.start_job(admin, "faculty", SimpleUploadedFile(name, content))
    assert not ImportJob.objects.exists() and not list(media.rglob("*"))


def test_macro_workbook_is_refused(admin):
    raw = zipfile.ZipFile(io.BytesIO(faculty_file()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for item in raw.infolist():
            z.writestr(item, raw.read(item.filename))
        z.writestr("xl/vbaProject.bin", b"macro")
    with pytest.raises(UserFacingError, match="macros"):
        services.start_job(admin, "faculty", upload(out.getvalue()))


def test_zip_bomb_is_refused(admin):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", "<workbook/>")
        z.writestr("xl/worksheets/sheet1.xml", b"0" * (60 * 1024 * 1024))
    with pytest.raises(UserFacingError, match="bomb|unreasonable"):
        services.start_job(admin, "faculty", upload(out.getvalue()))


def test_too_many_rows_or_too_large_files_are_refused(admin, settings):
    settings.MAX_IMPORT_ROWS = 3
    with pytest.raises(UserFacingError, match="more than 3 rows"):
        services.start_job(admin, "faculty", upload(faculty_file([[f"F{i}", f"C{i}", "", ""] for i in range(5)])))
    settings.MAX_UPLOAD_BYTES = 200
    with pytest.raises(UserFacingError, match="larger than"):
        services.read_upload(upload(faculty_file()))


def test_too_many_columns_are_refused_but_sixty_are_fine(admin):
    with pytest.raises(UserFacingError, match="more than 60 columns"):
        parsers.read_table(io.BytesIO(sheet(FACULTY_HEADERS + [f"x{i}" for i in range(70)], [["a"] * 74])))
    parsers.read_table(io.BytesIO(sheet(FACULTY_HEADERS + [f"x{i}" for i in range(56)], [["a"] * 60])))


def test_cross_references_resolve_inside_the_file_data(admin):
    F.make_world()                                                            # has a faculty with a known code
    code = Faculty.objects.first().code
    data = sheet(["Name *", "Code *", "Faculty code *"], [["Finance X", "FINX", code], ["Ghost", "GHO", "NOPE"]])
    job = services.start_job(admin, "department", upload(data))
    assert job.valid_rows == 1 and job.errors[0]["row"] == 3 and "faculty_code" in job.errors[0]["columns"]


# ================================================================================================= commit
def test_commit_creates_then_updates_and_records_the_result(admin):
    job = services.commit_job(admin, services.start_job(admin, "faculty", upload(faculty_file())))
    assert (job.status, job.created_count, job.updated_count) == ("imported", 2, 0)
    assert Faculty.objects.get(code="LAW").name == "Faculty of Law" and Faculty.objects.get(code="ART").is_active is False
    again = services.start_job(admin, "faculty", upload(faculty_file([["Faculty of Law (renamed)", "LAW", "New text", "yes"]])))
    done = services.commit_job(admin, again)
    assert (done.created_count, done.updated_count) == (0, 1) and Faculty.objects.count() == 2
    assert Faculty.objects.get(code="LAW").name == "Faculty of Law (renamed)"
    assert Faculty.objects.get(code="ART").is_active is False                 # untouched columns/rows stay as they were
    assert AuditLog.objects.filter(action="import.commit").count() == 2


def test_a_job_cannot_be_imported_twice(admin):
    job = services.start_job(admin, "faculty", upload(faculty_file()))
    services.commit_job(admin, job)
    with pytest.raises(UserFacingError, match="already processed"):
        services.commit_job(admin, job)
    assert Faculty.objects.count() == 2


def test_rows_with_errors_need_an_explicit_valid_only(admin):
    job = services.start_job(admin, "faculty", upload(faculty_file([["Faculty of Law", "LAW", "", ""], ["", "C2", "", ""], ["x", "", "", ""]])))
    assert job.valid_rows == 1 and job.error_rows == 2
    with pytest.raises(UserFacingError, match="Some rows have errors"):
        services.commit_job(admin, job)
    assert not Faculty.objects.exists()
    done = services.commit_job(admin, job, valid_only=True)
    assert done.created_count == 1 and done.error_rows == 2 and list(Faculty.objects.values_list("code", flat=True)) == ["LAW"]


def test_nothing_valid_means_nothing_to_import(admin):
    job = services.start_job(admin, "faculty", upload(faculty_file([["", "C2", "", ""], ["x", "", "", ""]])))
    with pytest.raises(UserFacingError, match="no valid rows"):
        services.commit_job(admin, job, valid_only=True)


def test_a_failure_in_the_middle_rolls_everything_back(admin, monkeypatch):
    job = services.start_job(admin, "faculty", upload(faculty_file([[f"Faculty {i}", f"F{i}", "", ""] for i in range(5)])))
    real = entities.FacultySpec.apply
    calls = {"n": 0}

    def flaky(self, c, ctx):
        calls["n"] += 1
        if calls["n"] == 4:
            raise RuntimeError("disk full")
        return real(self, c, ctx)

    monkeypatch.setattr(entities.FacultySpec, "apply", flaky)
    with pytest.raises(UserFacingError, match="rolled back"):
        services.commit_job(admin, job)
    job.refresh_from_db()
    assert job.status == "failed" and not Faculty.objects.exists()            # the 3 rows applied before the failure are gone
    assert "Row 5" in services.job_failure(job) and "disk full" not in services.job_failure(job)   # no internals leak
    assert AuditLog.objects.filter(action="import.failed").exists()


def test_data_that_changed_since_the_preview_is_rechecked_at_commit(admin):
    job = services.start_job(admin, "faculty", upload(faculty_file()))
    Faculty.objects.create(name="Faculty of Law", code="OTHER")               # now the name clashes
    with pytest.raises(UserFacingError, match="changed|errors"):
        services.commit_job(admin, job)
    assert Faculty.objects.count() == 1


def test_discard_removes_the_file_and_never_the_imported_data(admin, media):
    pending = services.start_job(admin, "faculty", upload(faculty_file()))
    stored = media / pending.file.name
    services.delete_job(admin, pending)
    assert not ImportJob.objects.exists() and not stored.exists()
    done = services.commit_job(admin, services.start_job(admin, "faculty", upload(faculty_file())))
    services.delete_job(admin, done)
    assert Faculty.objects.count() == 2 and AuditLog.objects.filter(action="import.delete").count() == 2


# ================================================================================================= error report
def test_error_workbook_is_reusable_and_formula_safe(admin):
    rows = [["Faculty of Law", "LAW", "", ""], ["=HYPERLINK(\"http://evil\")", "", "", ""], ["+cmd", "BAD CODE!", "@SUM(1)", "maybe"]]
    job = services.start_job(admin, "faculty", upload(faculty_file(rows)))
    wb = load_workbook(io.BytesIO(services.error_workbook(job)))
    ws = wb["Data"]
    assert [c.value for c in ws[1]][-1] == "Errors" and ws.max_row == 3        # header + the 2 bad rows only
    values = [c.value for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    assert all(not v.startswith(("=", "+", "@")) for v in values)              # no cell is a formula
    assert "'=HYPERLINK(\"http://evil\")" in values
    again = parsers.read_table(io.BytesIO(services.error_workbook(job)))       # the corrected file can be uploaded as it is
    assert len(again.rows) == 2 and services.map_columns(entities.FacultySpec, again)


def test_preview_pages_and_filters(admin):
    rows = [[f"Faculty {i}", f"C{i}", "", ""] for i in range(30)] + [["", "NOCODE-NAME", "", ""]] * 2
    job = services.start_job(admin, "faculty", upload(faculty_file(rows)))
    errors = services.rows_page(job)                                          # default: the errors first
    assert errors["show"] == "errors" and errors["count"] == 2
    allr = services.rows_page(job, "all", 2)
    assert allr["count"] == 32 and allr["page"].number == 2 and len(allr["page"].object_list) == 7
    assert services.rows_page(job, "valid")["count"] == 30 and services.rows_page(job, "nonsense")["show"] == "errors"
    assert errors["headers"][:2] == ["Name", "Code"]


# ================================================================================================= permissions + isolation
@pytest.mark.parametrize("role", ["student", "teacher", "dean", "department_head", "rector", "pro_rector"])
def test_roles_without_import_permission_are_refused_everywhere(role):
    c = login(F.make_user(role))
    for url in (reverse("import_home"), reverse("import_history"), reverse("import_entity", args=["faculty"]), reverse("import_template", args=["faculty"])):
        assert c.get(url).status_code == 403, (role, url)
    assert post_file(c, "faculty", faculty_file()).status_code == 403
    assert not ImportJob.objects.exists()


def test_study_department_may_import_what_it_manages_only():
    planner = F.make_user("study_department")
    c = login(planner)
    assert c.get(reverse("import_entity", args=["department"])).status_code == 200
    assert c.get(reverse("import_entity", args=["faculty"])).status_code == 403          # needs faculty.manage
    assert c.get(reverse("import_template", args=["faculty"])).status_code == 403
    assert post_file(c, "faculty", faculty_file()).status_code == 403
    cards = {k["key"]: k for k in services.entity_cards(planner)}
    assert cards["department"]["allowed"] and not cards["faculty"]["allowed"]
    html = c.get(reverse("import_home")).content.decode()
    assert "Needs" in html and reverse("import_entity", args=["department"]) in html and reverse("import_entity", args=["faculty"]) not in html


def test_unknown_entity_is_404(admin):
    c = login(admin)
    assert c.get(reverse("import_entity", args=["nothing"])).status_code == 404
    assert post_file(c, "nothing", faculty_file()).status_code == 404


def test_jobs_are_private_except_for_the_university_admin(admin):
    owner, other = F.make_user("study_department"), F.make_user("study_department")
    F.make_world()
    data = sheet(["Name *", "Code *", "Faculty code *"], [["Finance X", "FINX", Faculty.objects.first().code]])
    job = services.start_job(owner, "department", upload(data))
    for who, status in ((owner, 200), (other, 404), (admin, 200)):
        c = login(who)
        assert c.get(reverse("import_job", args=[job.pk])).status_code == status, who.role
        assert c.get(reverse("import_rows", args=[job.pk])).status_code == status
    c = login(other)
    assert ajax(c, reverse("import_commit", args=[job.pk])).status_code == 404
    assert ajax(c, reverse("import_delete", args=[job.pk])).status_code == 404
    assert not Department.objects.filter(code="FINX").exists() and ImportJob.objects.filter(pk=job.pk).exists()
    assert job.pk not in [j.pk for j in services.visible_jobs(other)] and job.pk in [j.pk for j in services.visible_jobs(admin)]


# ================================================================================================= HTTP layer
def test_anonymous_is_sent_to_login():
    c = Client()
    for url in (reverse("import_home"), reverse("import_history"), reverse("import_job", args=[1]), reverse("import_template", args=["faculty"])):
        r = c.get(url)
        assert r.status_code == 302 and "/login" in r["Location"]
    assert c.post(reverse("import_upload", args=["faculty"]), HTTP_X_REQUESTED_WITH="XMLHttpRequest").status_code == 401


def test_post_endpoints_need_csrf_and_the_right_method(admin):
    c = Client(enforce_csrf_checks=True)
    c.force_login(admin)
    assert c.post(reverse("import_upload", args=["faculty"]), {"file": upload(faculty_file())}).status_code == 403
    c = login(admin)
    assert c.get(reverse("import_upload", args=["faculty"])).status_code == 405
    assert c.get(reverse("import_commit", args=[1])).status_code == 405 and c.get(reverse("import_delete", args=[1])).status_code == 405
    assert c.post(reverse("import_template", args=["faculty"])).status_code == 405


def test_pages_render(admin):
    c = login(admin)
    html = c.get(reverse("import_home")).content.decode()
    assert all(str(spec.label) in html for spec in entities.SPECS) and "No imports yet" in html
    page = c.get(reverse("import_entity", args=["faculty"])).content.decode()
    assert "data-imp-upload" in page and "Code *" in page and reverse("import_template", args=["faculty"]) in page
    assert "No imports found" in c.get(reverse("import_history")).content.decode()


def test_template_download(admin):
    r = login(admin).get(reverse("import_template", args=["classroom"]))
    assert r.status_code == 200 and r["Content-Type"] == XLSX and r["X-Content-Type-Options"] == "nosniff"
    assert "unischedule-classroom-template.xlsx" in r["Content-Disposition"] and "attachment" in r["Content-Disposition"]
    assert parsers.read_table(io.BytesIO(r.content)).rows == []


def test_full_flow_over_http(admin):
    c = login(admin)
    r = post_file(c, "faculty", faculty_file([["Faculty of Law", "LAW", "", ""], ["No code", "", "", ""]]))
    d = r.json()
    assert r.status_code == 200 and d["ok"] and "1 valid, 1 with errors" in d["message"]
    job = ImportJob.objects.get()
    assert d["redirect"] == reverse("import_job", args=[job.pk])
    page = c.get(d["redirect"]).content.decode()
    assert "1 row need" in page and "Download rows with errors" in page and "data-imp-commit" in page and "Row" in page
    rows = c.get(reverse("import_rows", args=[job.pk]) + "?show=valid").content.decode()
    assert "Faculty of Law" in rows and "OK" in rows
    err = c.get(reverse("import_errors", args=[job.pk]))
    assert err.status_code == 200 and err["Content-Type"] == XLSX and err["X-Content-Type-Options"] == "nosniff"
    refused = ajax(c, reverse("import_commit", args=[job.pk]))                              # errors present, no valid_only
    assert refused.status_code == 422 and "Some rows have errors" in refused.json()["message"] and not Faculty.objects.exists()
    done = ajax(c, reverse("import_commit", args=[job.pk]), {"valid_only": "1"})
    assert done.status_code == 200 and "1 created" in done.json()["message"] and "1 row skipped" in done.json()["message"]
    assert Faculty.objects.get().code == "LAW"
    after = c.get(reverse("import_job", args=[job.pk])).content.decode()
    assert "Import finished" in after and "data-imp-commit" not in after
    assert "1 new" in c.get(reverse("import_history")).content.decode()
    gone = ajax(c, reverse("import_delete", args=[job.pk]))
    assert gone.status_code == 200 and gone.json()["redirect"] == reverse("import_home") and Faculty.objects.count() == 1


def test_upload_errors_are_json_not_html(admin):
    c = login(admin)
    for name, content, status in (("data.csv", b"a,b", 422), ("data.xlsx", b"PK\x03\x04junk", 422)):
        r = c.post(reverse("import_upload", args=["faculty"]), {"file": SimpleUploadedFile(name, content)}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        assert r.status_code == status and not r.json()["ok"] and r.json()["message"], (name, r.content)
    r = c.post(reverse("import_upload", args=["faculty"]), {}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    assert r.status_code == 422 and "Choose an Excel" in r.json()["message"]
    assert not ImportJob.objects.exists()


def test_errors_download_only_exists_when_there_are_errors(admin):
    c = login(admin)
    job = services.start_job(admin, "faculty", upload(faculty_file()))
    assert c.get(reverse("import_errors", args=[job.pk])).status_code == 404


def test_history_filter_and_pagination(admin):
    for i in range(12):
        services.start_job(admin, "faculty", upload(faculty_file([[f"F{i}", f"C{i}", "", ""]])))
    done = services.commit_job(admin, ImportJob.objects.first())
    c = login(admin)
    html = c.get(reverse("import_history")).content.decode()
    assert "Showing 1–10 of 12" in html and 'class="page-link"' in html
    assert "Showing 11–12 of 12" in c.get(reverse("import_history") + "?page=2").content.decode()
    only = c.get(reverse("import_history") + "?status=imported").content.decode()
    assert "of 1" in only and reverse("import_job", args=[done.pk]) in only
    assert "of 12" in c.get(reverse("import_history") + "?status=bogus").content.decode()


def test_vanished_file_is_reported_not_crashed(admin, media):
    job = services.start_job(admin, "faculty", upload(faculty_file()))
    (media / job.file.name).unlink()
    c = login(admin)
    r = c.get(reverse("import_job", args=[job.pk]))
    assert r.status_code == 200 and "no longer available" in r.content.decode()
    assert "no longer available" in c.get(reverse("import_rows", args=[job.pk])).content.decode()
    gone = ajax(c, reverse("import_commit", args=[job.pk]))
    assert gone.status_code == 422 and "no longer available" in gone.json()["message"]
