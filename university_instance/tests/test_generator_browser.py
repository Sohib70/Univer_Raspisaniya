"""Real-browser check of the generator screens: group picker, pre-check, start, LIVE progress (polling) and the result page.

Screenshots go to $TT_SHOTS. The ORM is only touched outside Playwright's event loop (helper thread / fixtures).
"""
import re
import threading
import time

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from django.db import connection  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.optimization.models import ScheduleRun  # noqa: E402
from tests.browser import in_thread, launch, shot, sideways_overflow, sign_in, wait_toast_gone  # noqa: E402

pytestmark = pytest.mark.django_db(transaction=True)
R = ScheduleRun.Status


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


def test_start_card_flow(live_server, world, planner, page):
    base = live_server.url
    names = [g.name for g in world["groups"]]
    sign_in(page, base, planner)
    page.goto(f"{base}/generator/")
    page.wait_for_selector("[data-gen-form]")
    shot(page, "g01-start-card")
    assert page.is_hidden("[data-gen-picker]")

    # Selected groups: picker appears, the search narrows it, "select shown" selects only what is shown.
    page.check("input[name=scope][value=selected]")
    page.wait_for_selector("[data-gen-picker]", state="visible")
    page.click("[data-gen-check]")                                               # nothing selected -> refused with a message
    page.wait_for_selector(".swal2-toast")
    assert "Select at least one group" in page.inner_text(".swal2-toast")
    wait_toast_gone(page)
    page.fill("[data-gen-search]", names[0])
    page.wait_for_function("() => [...document.querySelectorAll('.gen-group')].filter(l => !l.hidden).length === 1")
    page.click("[data-gen-all]")
    assert page.inner_text("[data-gen-count]") == "1"
    page.fill("[data-gen-search]", "no-such-group-zzz")
    page.wait_for_selector("[data-gen-nomatch]", state="visible")
    page.fill("[data-gen-search]", "")
    page.click("[data-gen-none]")
    assert page.inner_text("[data-gen-count]") == "0"
    page.click("[data-gen-all]")
    assert page.inner_text("[data-gen-count]") == str(len(names))

    # Time presets and variants hint.
    page.click("[data-gen-preset='30']")
    assert page.input_value("[data-gen-time]") == "30"
    page.select_option("[data-gen-variants]", "3")
    assert "Three timetables" in page.inner_text("[data-gen-variant-hint]")

    # Pre-check shows real numbers; changing the form hides the (now stale) result.
    page.click("[data-gen-check]")
    page.wait_for_selector("[data-gen-preflight] .gen-pre")
    assert "lessons to place" in page.inner_text("[data-gen-preflight]")
    shot(page, "g02-precheck")
    page.fill("[data-gen-time]", "40")
    assert page.inner_html("[data-gen-preflight]").strip() == ""

    # Invalid time: refused on the spot, no run created.
    page.fill("[data-gen-time]", "2")
    page.click("[data-gen-go]")
    page.wait_for_selector(".swal2-toast")
    assert "at least 5 seconds" in page.inner_text(".swal2-toast")
    wait_toast_gone(page)

    # Start for real (all groups, 1 variant, 10 s): lands on the run page which shows the finished result.
    page.check("input[name=scope][value=all]")
    page.fill("[data-gen-time]", "10")
    page.select_option("[data-gen-variants]", "1")
    page.click("[data-gen-go]")
    page.wait_for_url(re.compile(r"/generator/runs/\d+/$"), timeout=60000)
    page.wait_for_selector(".gen-variant")
    assert page.locator(".gen-variant").count() == 1 and page.is_visible("text=Recommended")
    assert page.is_hidden("[data-gen-live]")
    shot(page, "g03-run-finished")
    with page.expect_navigation():
        page.click(".gen-variant-actions a.btn-primary")
    page.wait_for_selector(".tl-card")                                          # the generated timetable really opens
    assert not page.problems, page.problems


def test_live_progress_and_stop(live_server, world, planner, page):
    base = live_server.url
    rid = in_thread(lambda: ScheduleRun.objects.create(semester=world["semester"], status=R.RUNNING, stage="Solving variant 1/1", progress=15,
                                                       started_at=timezone.now(), created_by=planner, log="first line\n", params={"solutions": 2},
                                                       time_limit_seconds=60).pk)
    sign_in(page, base, planner)
    page.goto(f"{base}/generator/runs/{rid}/")
    page.wait_for_selector("[data-gen-live]", state="visible")
    page.wait_for_function("() => document.querySelector('[data-gen-pct]').textContent === '15'")
    assert "Solving variant 1/1" in page.inner_text("[data-gen-stage]") and "first line" in page.inner_text("[data-gen-log]")
    shot(page, "g04-run-live")

    def advance():                                                              # plays the part of the worker
        time.sleep(1.2)
        ScheduleRun.objects.filter(pk=rid).update(progress=70, stage="Validating", log="first line\nsecond line\n")
        time.sleep(2.5)
        ScheduleRun.objects.filter(pk=rid).update(status=R.SUCCEEDED, progress=100, stage="Finished", finished_at=timezone.now(),
                                                  duration_seconds=4, sessions_count=21, solver_status="OPTIMAL")
        connection.close()

    t = threading.Thread(target=advance)
    t.start()
    page.wait_for_function("() => document.querySelector('[data-gen-pct]').textContent === '70'", timeout=15000)
    assert "Validating" in page.inner_text("[data-gen-stage]") and "second line" in page.inner_text("[data-gen-log]")
    page.wait_for_selector("text=Lessons placed", timeout=20000)                  # finished -> the page reloads itself with the result
    assert page.is_hidden("[data-gen-live]") and "Finished" in page.inner_text(".page-head")
    t.join()
    shot(page, "g05-run-done")

    # Stop button: confirm dialog, then the flag is set and the page says it is stopping.
    live = in_thread(lambda: ScheduleRun.objects.create(semester=world["semester"], status=R.RUNNING, stage="Solving variant 1/1", progress=30,
                                                        started_at=timezone.now(), created_by=planner, params={}).pk)
    page.goto(f"{base}/generator/runs/{live}/")
    page.wait_for_selector("[data-gen-cancel]", state="visible")
    page.click("[data-gen-cancel]")
    page.click(".swal2-confirm")
    page.wait_for_selector("[data-gen-stopping]", state="visible", timeout=10000)
    assert not page.problems, page.problems


def test_generator_pages_on_a_phone(live_server, world, planner, phone):
    base = live_server.url
    info = [{"variant": 1, "profile": "balanced", "profile_label": "Balanced", "status": "OPTIMAL", "objective": 5, "score": 5, "seconds": 1.0,
             "placed": 21, "unplaced": 0, "valid": True, "violations": 0, "recommended": True, "partial": False, "version_id": None,
             "version_number": None, "breakdown": {"earliness": 3, "room_fit": 2}}]
    run_id = in_thread(lambda: ScheduleRun.objects.create(semester=world["semester"], status=R.SUCCEEDED, stage="Finished", progress=100,
                                                          sessions_count=21, solver_status="OPTIMAL", started_at=timezone.now(), finished_at=timezone.now(),
                                                          created_by=planner, variants_info=info).pk)
    sign_in(phone, base, planner)
    for path, name in (("/generator/", "g06-phone-start"), (f"/generator/runs/{run_id}/", "g07-phone-run"), ("/generator/runs/", "g08-phone-runs")):
        phone.goto(base + path)
        phone.wait_for_selector("h1")
        if path == "/generator/":
            phone.check("input[name=scope][value=selected]")
            phone.wait_for_selector("[data-gen-picker]", state="visible")
        shot(phone, name)
        assert sideways_overflow(phone) <= 1, f"{path} scrolls sideways on a phone by {sideways_overflow(phone)}px"
    assert not phone.problems, phone.problems
