"""Shared helpers of the Playwright (real browser) tests."""
import os
import tempfile
from pathlib import Path

import pytest

from tests import factories as F

SHOTS = Path(os.environ.get("TT_SHOTS") or tempfile.mkdtemp(prefix="tt-shots-"))


def launch(playwright, width=1440, height=900, **kw):
    """Context manager-less helper: returns (playwright_cm, browser, page) pieces via the fixture below."""
    browser = playwright.chromium.launch()
    ctx = browser.new_context(viewport={"width": width, "height": height}, device_scale_factor=1, **kw)
    page = ctx.new_page()
    page.problems = []
    page.on("pageerror", lambda e: page.problems.append(f"pageerror: {e}"))
    page.on("console", lambda m: page.problems.append(f"console.{m.type}: {m.text}") if m.type == "error" else None)
    return browser, page


def sign_in(page, base, user):
    page.goto(f"{base}/login/")
    page.fill("#id_username", user.username)
    page.fill("#id_password", F.PASSWORD)
    page.click("form:has(#id_password) button[type=submit]")          # not the language switcher's buttons
    page.wait_for_url(lambda u: "/login/" not in u)


def shot(page, name):
    SHOTS.mkdir(parents=True, exist_ok=True)
    page.screenshot(path=str(SHOTS / f"{name}.png"), full_page=True)


def sideways_overflow(page):
    return page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")


def wait_toast_gone(page):
    page.wait_for_selector(".swal2-toast", state="detached", timeout=10000)


def in_thread(fn, *args, **kw):
    """Run ORM code outside Playwright's running event loop (Django refuses ORM calls from it) and return its result.

    ``transaction=True`` tests write to the real database, so the live server and the browser see the rows at once.
    """
    from concurrent.futures import ThreadPoolExecutor

    from django.db import connection

    def call():
        try:
            return fn(*args, **kw)
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=1) as ex:
        return ex.submit(call).result()
