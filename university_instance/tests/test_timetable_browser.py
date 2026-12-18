"""Real-browser check of the timetable screens (Chromium via Playwright + the pytest-django live server).

Verifies what the Django test client cannot: the JS layer (AJAX filters, edit modal, theme switch), no console errors, and
that the pages are usable on a phone. Screenshots land in $TT_SHOTS (default: a temp dir) so a human can look at them.
"""
import os
import tempfile
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from apps.optimization import services as opt  # noqa: E402
from tests import factories as F  # noqa: E402

pytestmark = pytest.mark.django_db(transaction=True)
SHOTS = Path(os.environ.get("TT_SHOTS") or tempfile.mkdtemp(prefix="tt-shots-"))


@pytest.fixture
def browser_page():
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1)
        page = ctx.new_page()
        page.problems = []
        page.on("pageerror", lambda e: page.problems.append(f"pageerror: {e}"))
        page.on("console", lambda m: page.problems.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
        yield page
        browser.close()


@pytest.fixture
def uni(world, planner):
    run = opt.start_run(planner, world["semester"], time_limit=10)
    run.refresh_from_db()
    version = run.versions.order_by("variant").first()
    version.n = version.sessions.count()        # the ORM must not be touched while Playwright's event loop runs
    return version, planner


def sign_in(page, base, user):
    page.goto(f"{base}/login/")
    page.fill("#id_username", user.username)
    page.fill("#id_password", F.PASSWORD)
    page.click("form:has(#id_password) button[type=submit]")          # not the language switcher's buttons
    page.wait_for_url(lambda u: "/login/" not in u)


def shot(page, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def test_timetable_js_flows(live_server, uni, browser_page):
    version, planner = uni
    page, base = browser_page, live_server.url
    sign_in(page, base, planner)
    page.goto(f"{base}/timetable/?version={version.pk}")
    page.wait_for_selector(".tl-card")
    cards = page.locator(".tl-card")
    assert cards.count() == version.n
    shot(page, "01-week-light")

    # AJAX search: narrows the grid without a full page load, and the URL follows.
    first_title = cards.first.locator(".tl-title").inner_text()
    page.fill("[data-tt-search], input[name=q]", first_title)
    page.wait_for_function("(n) => document.querySelectorAll('.tl-card').length < n", arg=cards.count())
    assert 0 < page.locator(".tl-card").count() < version.n
    assert "q=" in page.url
    shot(page, "02-search")
    page.click("[data-tt-reset]")
    page.wait_for_function("(n) => document.querySelectorAll('.tl-card').length === n", arg=version.n)

    # Edit modal: opens from a card, shows the real form, "no change" is reported instead of saved.
    page.locator(".tl-card").first.click()
    try:
        page.wait_for_selector("#ttEditModal [data-tt-edit-form]", timeout=8000)
    except Exception:  # noqa: BLE001 - show what the page actually did
        pytest.fail("edit modal did not open. problems=%s | modal class=%s | frame=%s | toast=%s" % (
            page.problems, page.get_attribute("#ttEditModal", "class"), page.inner_html("#ttEditModal [data-tt-modal-frame]")[:300],
            page.locator(".swal2-toast").all_inner_texts()))
    shot(page, "03-edit-modal")
    page.click("#ttEditModal button[type=submit]")
    page.wait_for_selector(".swal2-toast")
    assert "Nothing changed" in page.inner_text(".swal2-toast")
    page.keyboard.press("Escape")
    page.wait_for_selector("#ttEditModal", state="hidden", timeout=10000)
    page.wait_for_selector(".swal2-toast", state="detached", timeout=10000)

    # Add-lesson modal: nothing is missing in a complete timetable.
    page.click("[data-add-session]")
    page.wait_for_selector("#ttAddModal .empty-state")
    page.wait_for_timeout(600)  # Bootstrap ignores Escape while the fade animation is running
    page.keyboard.press("Escape")
    page.wait_for_selector("#ttAddModal", state="hidden", timeout=10000)

    # Dark mode.
    page.click("[data-theme-toggle]")
    page.wait_for_selector("html[data-bs-theme=dark]")
    shot(page, "04-week-dark")
    page.click("[data-theme-toggle]")

    # Versions screens.
    page.goto(f"{base}/versions/")
    page.wait_for_selector("table, .tl-version, .card-soft")
    shot(page, "05-versions")
    page.goto(f"{base}/versions/{version.pk}/")
    page.wait_for_selector("h1, h2")
    shot(page, "06-version-detail")
    assert not page.problems, page.problems


def test_timetable_on_a_phone(live_server, uni, browser_page):
    version, planner = uni
    page, base = browser_page, live_server.url
    page.set_viewport_size({"width": 390, "height": 844})
    sign_in(page, base, planner)
    page.goto(f"{base}/timetable/?version={version.pk}")
    page.wait_for_selector(".tl-ag-item")
    shot(page, "07-phone")
    overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert overflow <= 1, f"the page scrolls sideways on a phone by {overflow}px"
    for path, name in ((f"/versions/", "08-phone-versions"), (f"/versions/{version.pk}/", "09-phone-version-detail")):
        page.goto(base + path)
        page.wait_for_selector("h1")
        shot(page, name)
        overflow = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert overflow <= 1, f"{path} scrolls sideways on a phone by {overflow}px"
    assert not page.problems, page.problems


def test_export_buttons_download_real_files(live_server, uni, browser_page):
    import io

    from openpyxl import load_workbook
    from pypdf import PdfReader

    version, planner = uni
    page, base = browser_page, live_server.url
    sign_in(page, base, planner)
    page.goto(f"{base}/timetable/?version={version.pk}")
    page.wait_for_selector(".tl-card")
    assert page.locator("[data-tt-export-all]").is_hidden()                     # whole-timetable view: nothing "per group" to offer

    with page.expect_download() as d:
        page.click("[data-tt-export=pdf]:not([data-all])")
    pdf_bytes = open(d.value.path(), "rb").read()
    assert d.value.suggested_filename.endswith(".pdf") and len(PdfReader(io.BytesIO(pdf_bytes)).pages) >= 1

    # Group view: the "all groups" menu appears and downloads one sheet per group.
    page.click("[data-tt-modes] a[data-mode=group]")
    page.wait_for_selector("[data-tt-export-all]:not([hidden])")
    assert "groups" in page.inner_text("[data-tt-export-all] button")
    page.click("[data-tt-export-all] button")
    with page.expect_download() as d:
        page.click("[data-tt-export-all] [data-tt-export=xlsx]")
    assert d.value.suggested_filename.endswith(".xlsx")
    wb = load_workbook(io.BytesIO(open(d.value.path(), "rb").read()))
    assert len(wb.sheetnames) >= 3 and wb.sheetnames[-1] == "Lessons"
    shot(page, "07-export-all-menu")
    assert not page.problems, page.problems
