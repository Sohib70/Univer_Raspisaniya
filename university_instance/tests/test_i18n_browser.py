"""Real-browser check of the translated interface: Uzbek and Russian words are longer than English ones, so every page is opened on a phone and on
a desktop screen and must not scroll sideways, must not raise a JavaScript error and must show the language it was asked for."""
import re

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from tests.browser import in_thread, launch, shot, sideways_overflow, sign_in  # noqa: E402
from tests.test_pages_smoke import ROUTES  # noqa: E402

pytestmark = pytest.mark.django_db(transaction=True)

SCREEN = {"phone": (390, 844), "desktop": (1440, 900)}
SHOT_PAGES = {"": "home", "requirements/": "requirements", "workloads/report/": "workload-report", "groups/": "groups", "generator/": "generator"}


@pytest.fixture(autouse=True)
def media(settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path / "media"


@pytest.fixture
def pw():
    with playwright.sync_playwright() as p:
        yield p


@pytest.mark.parametrize("screen", ["phone", "desktop"])
@pytest.mark.parametrize("language", ["uz", "ru"])
def test_no_page_scrolls_sideways_or_breaks_in_a_translated_interface(live_server, world, admin_user, pw, language, screen):
    in_thread(lambda: type(admin_user).objects.filter(pk=admin_user.pk).update(language=language))
    browser, page = launch(pw, *SCREEN[screen])
    try:
        sign_in(page, live_server.url, admin_user)
        assert page.get_attribute("html", "lang") == language
        wide, broken, wrong_language = [], [], []
        for path, name in ROUTES:
            response = page.goto(f"{live_server.url}/{path}")
            if response is None or response.status != 200 or "text/html" not in (response.headers.get("content-type") or ""):
                continue                                          # downloads, JSON endpoints, redirects to a file: not a page
            page.wait_for_load_state("load")
            lang = page.get_attribute("html", "lang")
            if lang is None:
                continue                                          # a fragment for a modal / table (no <html lang>): checked inside the full pages
            if lang != language:
                wrong_language.append(name)
            over = sideways_overflow(page)
            if over > 1:
                wide.append((name, over))
            if path in SHOT_PAGES and screen == "phone":
                shot(page, f"i18n-{language}-{SHOT_PAGES[path]}")
        broken = [p for p in page.problems if "Failed to load resource" not in p]       # the 403 / 405 answers of the routes that are not pages are expected
        assert wrong_language == []
        assert wide == [], f"scrolls sideways ({language}, {screen}): {wide}"
        assert not broken, broken
    finally:
        browser.close()


def test_the_switcher_changes_the_language_of_the_page_and_remembers_it(live_server, admin_user, pw):
    browser, page = launch(pw)
    try:
        sign_in(page, live_server.url, admin_user)
        assert page.get_attribute("html", "lang") == "en"
        page.locator("button[name=language][value=ru]").first.evaluate("b => b.click()")
        page.wait_for_load_state("load")
        assert page.get_attribute("html", "lang") == "ru"
        assert re.search(r"[А-Яа-я]{4,}", page.inner_text("body"))
        page.goto(f"{live_server.url}/groups/")                                     # the choice sticks on the next page ...
        assert page.get_attribute("html", "lang") == "ru"
        assert in_thread(lambda: type(admin_user).objects.get(pk=admin_user.pk).language) == "ru"                                          # ... and is stored on the account
        assert not page.problems, page.problems
    finally:
        browser.close()
