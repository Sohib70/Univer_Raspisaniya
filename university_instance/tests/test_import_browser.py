"""Real-browser check of the import screens: file chooser, client-side refusal, validation preview (tabs, AJAX), confirm, phone."""
import io
import re

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from openpyxl import Workbook  # noqa: E402

from apps.faculties.models import Faculty  # noqa: E402
from apps.imports.models import ImportJob  # noqa: E402
from tests.browser import in_thread, launch, shot, sideways_overflow, sign_in, wait_toast_gone  # noqa: E402

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture
def pw():
    with playwright.sync_playwright() as p:
        yield p


@pytest.fixture
def page(pw):
    browser, page = launch(pw)
    yield page
    browser.close()


@pytest.fixture
def phone(pw):
    browser, page = launch(pw, 390, 844)
    yield page
    browser.close()


def workbook(tmp_path, rows, name="faculties.xlsx"):
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Name *", "Code *", "Description", "Active"])
    for r in rows:
        ws.append(r)
    path = tmp_path / name
    path.write_bytes(_bytes(wb))
    return str(path)


def _bytes(wb):
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


ROWS = [["Faculty of Law", "LAW", "Laws", "yes"], ["", "NONAME", "", "yes"], ["Faculty of Art", "ART", "", "maybe"], ["Faculty of Music", "MUS", "", "no"]]


def test_upload_preview_and_confirm(live_server, admin_user, page, tmp_path):
    base = live_server.url
    sign_in(page, base, admin_user)
    page.goto(f"{base}/import/")
    page.wait_for_selector(".imp-card")
    shot(page, "i01-home")
    page.click(".imp-card[data-entity=faculty] >> text=Upload file")
    page.wait_for_selector("[data-imp-upload]")
    assert page.is_disabled("[data-imp-go]")

    # A wrong file type is refused in the browser, before any upload.
    bad = tmp_path / "list.csv"
    bad.write_text("a,b\n1,2\n")
    page.set_input_files("[data-imp-file]", str(bad))
    page.wait_for_selector(".swal2-toast")
    assert "Upload an Excel .xlsx file" in page.inner_text(".swal2-toast")
    assert page.is_disabled("[data-imp-go]")
    wait_toast_gone(page)

    page.set_input_files("[data-imp-file]", workbook(tmp_path, ROWS))
    assert "faculties.xlsx" in page.inner_text("[data-imp-name]") and page.is_enabled("[data-imp-go]")
    shot(page, "i02-upload")
    page.click("[data-imp-go]")
    page.wait_for_url(re.compile(r"/import/jobs/\d+/$"), timeout=30000)
    assert page.locator(".imp-tiles .card-soft").nth(1).inner_text().split("\n")[-1] == "2"          # 2 valid
    assert "2 rows need fixing" in page.inner_text(".imp-alert")
    assert not in_thread(lambda: Faculty.objects.exists())                                              # nothing saved yet

    # Default tab = rows with errors, the bad cell is highlighted and the reason is shown.
    page.wait_for_selector(".imp-rows tr.is-bad")
    assert page.locator(".imp-rows tbody tr").count() == 2 and page.locator("td.is-bad-cell").count() >= 2
    assert "Name: is required." in page.inner_text(".imp-rows") and "Active: must be yes or no." in page.inner_text(".imp-rows")
    shot(page, "i03-preview-errors")
    page.click("[data-imp-show=valid]")
    page.wait_for_function("() => document.querySelectorAll('.imp-rows tbody tr').length === 2 && !document.querySelector('.imp-rows tr.is-bad')")
    assert "Faculty of Law" in page.inner_text(".imp-rows") and "Faculty of Music" in page.inner_text(".imp-rows")
    page.click("[data-imp-show=all]")
    page.wait_for_function("() => document.querySelectorAll('.imp-rows tbody tr').length === 4")
    shot(page, "i04-preview-all")

    # Confirm (valid rows only): SweetAlert dialog, then the page flips to "Import finished".
    page.click("[data-imp-commit]")
    page.wait_for_selector(".swal2-popup .swal2-confirm")
    assert "skip 2" in page.inner_text(".swal2-popup")
    page.click(".swal2-confirm")
    page.wait_for_selector("text=Import finished", timeout=30000)
    assert page.locator("[data-imp-commit]").count() == 0                                        # an imported job cannot be imported again
    assert sorted(in_thread(lambda: list(Faculty.objects.values_list("code", flat=True)))) == ["LAW", "MUS"]
    shot(page, "i05-done")

    page.goto(f"{base}/import/history/")
    assert "Imported" in page.inner_text(".imp-table") and "faculties.xlsx" in page.inner_text(".imp-table")
    assert not page.problems, page.problems


def test_discard_and_error_download(live_server, admin_user, page, tmp_path):
    base = live_server.url
    sign_in(page, base, admin_user)
    page.goto(f"{base}/import/faculty/")
    page.set_input_files("[data-imp-file]", workbook(tmp_path, ROWS))
    page.click("[data-imp-go]")
    page.wait_for_url(re.compile(r"/import/jobs/\d+/$"), timeout=30000)
    with page.expect_download() as dl:
        page.click("text=Download rows with errors")
    assert dl.value.suggested_filename.endswith("-errors.xlsx")
    page.click("[data-post][data-confirm]")
    page.wait_for_selector(".swal2-confirm")
    page.click(".swal2-confirm")
    page.wait_for_url(re.compile(r"/import/$"), timeout=15000)
    assert in_thread(lambda: ImportJob.objects.count()) == 0 and not in_thread(lambda: Faculty.objects.exists())
    assert not page.problems, page.problems


def test_import_pages_on_a_phone(live_server, admin_user, phone, tmp_path):
    base = live_server.url
    sign_in(phone, base, admin_user)
    phone.goto(f"{base}/import/faculty/")
    phone.set_input_files("[data-imp-file]", workbook(tmp_path, ROWS))
    phone.click("[data-imp-go]")
    phone.wait_for_url(re.compile(r"/import/jobs/\d+/$"), timeout=30000)
    phone.wait_for_selector(".imp-rows")
    job_url = phone.url
    for url, name in ((f"{base}/import/", "i06-phone-home"), (f"{base}/import/faculty/", "i07-phone-upload"), (job_url, "i08-phone-job"),
                      (f"{base}/import/history/", "i09-phone-history")):
        phone.goto(url)
        phone.wait_for_selector("h1")
        shot(phone, name)
        assert sideways_overflow(phone) <= 1, f"{url} scrolls sideways on a phone by {sideways_overflow(phone)}px"
    assert not phone.problems, phone.problems
