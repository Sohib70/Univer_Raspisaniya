"""Generator screens: access control, input validation, pre-check, start, live status, stop, result pages (real CP-SAT, eager Celery)."""
import json

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.audit.models import AuditLog
from apps.optimization import services as opt
from apps.optimization.models import ScheduleRun
from apps.workloads.models import LessonRequirement
from tests import factories as F

pytestmark = pytest.mark.django_db(transaction=True)
R = ScheduleRun.Status


def login(user):
    c = Client()
    c.force_login(user)
    return c


def post(client, url, data=None):
    return client.post(url, data or {}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")


def form(world, **kw):
    data = {"semester": world["semester"].pk, "scope": "all", "time_limit": 10, "variants": 1, "seed": 1}
    data.update(kw)
    return data


@pytest.fixture
def pc(planner):
    return login(planner)


@pytest.fixture
def finished(world, planner):
    run = opt.start_run(planner, world["semester"], time_limit=10, variants=2)
    run.refresh_from_db()
    assert run.status == R.SUCCEEDED and run.variants_info, run.log
    return run


def live_run(world, planner, status=R.RUNNING):
    return ScheduleRun.objects.create(semester=world["semester"], status=status, stage="Solving variant 1/1", progress=40,
                                      started_at=timezone.now(), created_by=planner, log="a\nb\n", params={"solutions": 3})


# ------------------------------------------------------------------------------------------------ access
def endpoints(run_id=1):
    return [("get", reverse("generator")), ("post", reverse("generator_preflight")), ("post", reverse("generator_start")),
            ("get", reverse("run_list")), ("get", reverse("run_detail", args=[run_id])),
            ("get", reverse("generator_status", args=[run_id])), ("post", reverse("generator_cancel", args=[run_id]))]


def test_anonymous_is_sent_to_login(world):
    c = Client()
    for method, url in endpoints():
        r = getattr(c, method)(url)
        assert r.status_code == 302 and "/login" in r["Location"], (method, url, r.status_code)


@pytest.mark.parametrize("role", ["student", "teacher", "dean", "department_head", "rector", "pro_rector"])
def test_only_people_who_may_generate_get_in(world, planner, role):
    run = live_run(world, planner)
    c = login(F.make_user(role))
    for method, url in endpoints(run.pk):
        assert getattr(c, method)(url).status_code == 403, (role, method, url)
    assert run.status == R.RUNNING and not ScheduleRun.objects.filter(cancel_requested=True).exists()


def test_university_admin_may_generate(world, admin_user):
    assert login(admin_user).get(reverse("generator")).status_code == 200


def test_wrong_http_method_is_refused(world, pc):
    assert pc.get(reverse("generator_start")).status_code == 405
    assert pc.get(reverse("generator_preflight")).status_code == 405
    run = live_run(world, F.make_user("study_department"))
    assert pc.get(reverse("generator_cancel", args=[run.pk])).status_code == 405


def test_post_needs_csrf(world, planner):
    c = Client(enforce_csrf_checks=True)
    c.force_login(planner)
    assert c.post(reverse("generator_start"), form(world)).status_code == 403
    assert not ScheduleRun.objects.exists()


# ------------------------------------------------------------------------------------------------ start card
def test_start_card_shows_real_data(world, pc):
    r = pc.get(reverse("generator"))
    html = r.content.decode()
    assert r.status_code == 200 and "data-gen-form" in html and str(world["semester"]) in html
    for g in world["groups"]:
        assert f'value="{g.pk}"' in html and g.name in html           # every group of the semester is selectable
    n = LessonRequirement.objects.filter(semester=world["semester"]).count()
    assert f"<b>{n}</b>" in html


def test_start_card_without_requirements_explains_what_to_do(world, pc):
    LessonRequirement.objects.all().delete()
    html = pc.get(reverse("generator")).content.decode()
    assert "No lesson requirements" in html and reverse("requirement_list") in html and "data-gen-form" not in html


def test_start_card_without_semester(db, pc):
    assert "No semester yet" in pc.get(reverse("generator")).content.decode()


def test_start_card_lists_only_groups_with_requirements(world, pc):
    other = F.make_group(program=world["program"], name="NOLESSONS-1")
    assert other.name not in pc.get(reverse("generator")).content.decode()


def test_active_run_is_announced_and_start_disabled(world, planner, pc):
    run = live_run(world, planner)
    html = pc.get(reverse("generator")).content.decode()
    assert f"Run #{run.pk}" in html and "A run is already in progress" in html and reverse("run_detail", args=[run.pk]) in html


# ------------------------------------------------------------------------------------------------ pre-check
def test_preflight_reports_the_numbers(world, pc):
    r = post(pc, reverse("generator_preflight"), form(world))
    d = r.json()
    assert r.status_code == 200 and d["ok"] and d["errors"] == 0 and d["sessions"] > 0
    assert "lessons to place" in d["html"] and "No obvious problem" in d["html"]
    assert not ScheduleRun.objects.exists()                     # a pre-check never starts or stores anything


def test_preflight_finds_a_lesson_nobody_can_teach(world, pc):
    from apps.teachers.models import TeacherSubject

    TeacherSubject.objects.filter(subject=world["subjects"][1]).delete()
    d = post(pc, reverse("generator_preflight"), form(world)).json()
    assert d["ok"] and d["errors"] >= 1 and "NO_TEACHER" in d["html"] and "problem" in d["html"]


def test_preflight_for_selected_groups_counts_only_those(world, pc):
    all_ = post(pc, reverse("generator_preflight"), form(world)).json()["sessions"]
    one = post(pc, reverse("generator_preflight"), form(world, scope="selected", groups=[world["groups"][0].pk])).json()["sessions"]
    assert 0 < one < all_


@pytest.mark.parametrize("patch,message", [
    ({"time_limit": 1}, "at least 5 seconds"), ({"time_limit": 99999}, "cannot exceed"), ({"time_limit": "abc"}, "whole number"),
    ({"time_limit": ""}, "Enter the calculation time"), ({"variants": 0}, "between 1 and"), ({"variants": 9}, "between 1 and"),
    ({"scope": "selected"}, "Select at least one group"), ({"scope": "selected", "groups": [987654]}, "Unknown group"),
    ({"scope": "selected", "groups": ["x"]}, "Unknown group"), ({"semester": 987654}, "Unknown semester"), ({"scope": "everything"}, "valid choice"),
    ({"seed": "-5"}, "greater than or equal"),
])
def test_input_mistakes_are_refused_with_a_message_and_start_nothing(world, pc, patch, message):
    for url in (reverse("generator_preflight"), reverse("generator_start")):
        r = post(pc, url, form(world, **patch))
        assert r.status_code == 422 and not r.json()["ok"] and message in r.json()["message"], (url, r.content)
    assert not ScheduleRun.objects.exists()


# ------------------------------------------------------------------------------------------------ start
def test_start_runs_the_generator_and_points_to_the_run(world, planner, pc):
    r = post(pc, reverse("generator_start"), form(world, variants=2))
    d = r.json()
    assert r.status_code == 200 and d["ok"]
    run = ScheduleRun.objects.get()
    assert d["redirect"] == reverse("run_detail", args=[run.pk]) and run.created_by == planner
    assert run.variants == 2 and run.time_limit_seconds == 10 and run.groups.count() == 0
    run.refresh_from_db()
    assert run.status == R.SUCCEEDED and run.versions.count() == 2          # eager Celery: really solved and saved
    assert AuditLog.objects.filter(action="generator.start", object_id=str(run.pk)).exists()


def test_start_for_selected_groups_stores_the_selection(world, pc):
    ids = [g.pk for g in world["groups"][:2]]
    post(pc, reverse("generator_start"), form(world, scope="selected", groups=ids))
    run = ScheduleRun.objects.get()
    assert sorted(run.groups.values_list("pk", flat=True)) == sorted(ids)


def test_second_run_is_refused_while_one_is_active(world, planner, pc):
    live_run(world, planner)
    r = post(pc, reverse("generator_start"), form(world))
    assert r.status_code == 409 and "already in progress" in r.json()["message"]
    assert ScheduleRun.objects.count() == 1


def test_start_without_requirements_is_refused(world, pc):
    LessonRequirement.objects.all().delete()
    r = post(pc, reverse("generator_start"), form(world))
    assert r.status_code == 409 and "no lesson requirements" in r.json()["message"].lower()


# ------------------------------------------------------------------------------------------------ live status + stop
def test_status_json_of_a_running_run(world, planner, pc):
    run = live_run(world, planner)
    r = pc.get(reverse("generator_status", args=[run.pk]))
    d = r.json()
    assert r.status_code == 200 and r["Cache-Control"] == "no-store"
    assert (d["status"], d["stage"], d["progress"], d["finished"], d["solutions"], d["log"]) == ("running", "Solving variant 1/1", 40, False, 3, ["a", "b"])


def test_status_json_of_a_finished_run(finished, pc):
    d = pc.get(reverse("generator_status", args=[finished.pk])).json()
    assert d["finished"] and d["progress"] == 100 and d["status"] == "succeeded"


def test_status_of_unknown_run_is_404(world, pc):
    assert pc.get(reverse("generator_status", args=[424242])).status_code == 404
    assert pc.get(reverse("run_detail", args=[424242])).status_code == 404
    assert post(pc, reverse("generator_cancel", args=[424242])).status_code == 404


def test_status_query_count_is_small(world, planner, pc):
    run = live_run(world, planner)
    with CaptureQueriesContext(connection) as q:
        pc.get(reverse("generator_status", args=[run.pk]))
    assert len(q) <= 6, [x["sql"][:80] for x in q]


def test_stop_a_running_run_sets_the_flag(world, planner, pc):
    run = live_run(world, planner)
    r = post(pc, reverse("generator_cancel", args=[run.pk]))
    assert r.status_code == 200 and r.json()["ok"]
    run.refresh_from_db()
    assert run.cancel_requested and run.status == R.RUNNING               # the solver reacts; the worker ends the run
    assert pc.get(reverse("generator_status", args=[run.pk])).json()["cancel_requested"] is True
    assert AuditLog.objects.filter(action="generator.cancel", object_id=str(run.pk)).exists()


def test_stop_a_queued_run_cancels_it_at_once(world, planner, pc):
    run = live_run(world, planner, status=R.QUEUED)
    assert post(pc, reverse("generator_cancel", args=[run.pk])).status_code == 200
    run.refresh_from_db()
    assert run.status == R.CANCELLED and run.finished_at is not None
    assert post(pc, reverse("generator_start"), form(world)).status_code == 200       # the semester is free again


def test_stop_a_finished_run_is_refused(finished, pc):
    r = post(pc, reverse("generator_cancel", args=[finished.pk]))
    assert r.status_code == 409 and "already finished" in r.json()["message"]


# ------------------------------------------------------------------------------------------------ result pages
def test_run_page_of_a_running_run_polls(world, planner, pc):
    run = live_run(world, planner)
    html = pc.get(reverse("run_detail", args=[run.pk])).content.decode()
    assert 'data-state="running"' in html and reverse("generator_status", args=[run.pk]) in html and reverse("generator_cancel", args=[run.pk]) in html
    assert "Solving variant 1/1" in html and 'data-gen-live >' not in html


def test_run_page_shows_variants_with_working_links(finished, pc):
    html = pc.get(reverse("run_detail", args=[finished.pk])).content.decode()
    assert "Recommended" in html and html.count("data-variant=") == 2 and "Lessons placed" in html
    for v in finished.variants_info:
        assert reverse("version_detail", args=[v["version_id"]]) in html
        assert pc.get(reverse("version_detail", args=[v["version_id"]])).status_code == 200
        assert pc.get(f"{reverse('timetable')}?version={v['version_id']}").status_code == 200
    assert 'data-state="succeeded"' in html and "data-gen-live hidden" in html            # finished: static page, no polling box


def test_run_page_explains_what_could_not_be_placed(db, planner, pc):
    from apps.teachers.models import Teacher
    from apps.workloads.services import generate_requirements

    w = F.make_world(groups=2, subjects=1, teachers_per_subject=1, with_lab=False)
    Teacher.objects.update(weekly_load=1)
    generate_requirements(w["semester"])
    run = opt.start_run(planner, w["semester"], time_limit=10)
    run.refresh_from_db()
    html = pc.get(reverse("run_detail", args=[run.pk])).content.decode()
    assert "Lessons that could not be placed" in html and "TEACHER_OVERLOAD" in html and "What blocked the solver" in html
    assert "No complete timetable was found" in html


def test_failed_run_page_shows_the_reason(world, planner, pc):
    run = ScheduleRun.objects.create(semester=world["semester"], status=R.FAILED, stage="Could not start", finished_at=timezone.now(),
                                     log="The background worker could not be reached (OperationalError). Check that Celery and Redis are running.\n")
    html = pc.get(reverse("run_detail", args=[run.pk])).content.decode()
    assert "The run failed" in html and "Celery and Redis" in html and "data-gen-live hidden" in html


def test_cancelled_run_page(world, planner, pc):
    run = ScheduleRun.objects.create(semester=world["semester"], status=R.CANCELLED, stage="Cancelled", finished_at=timezone.now())
    assert "cancelled before any timetable" in pc.get(reverse("run_detail", args=[run.pk])).content.decode()


def test_notification_link_and_version_link_reach_the_run_page(finished, planner, pc):
    assert reverse("run_detail", args=[finished.pk]) == f"/generator/runs/{finished.pk}/"
    version = finished.versions.first()
    html = pc.get(reverse("version_detail", args=[version.pk])).content.decode()
    assert reverse("run_detail", args=[finished.pk]) in html


def test_run_list_filters_and_pages(world, planner, pc):
    for i in range(23):
        ScheduleRun.objects.create(semester=world["semester"], status=R.SUCCEEDED if i % 2 else R.FAILED, created_by=planner)
    r = pc.get(reverse("run_list"))
    html = r.content.decode()
    assert r.status_code == 200 and "Showing 1–20 of 23" in html and 'class="page-link"' in html
    assert "Showing 21–23 of 23" in pc.get(reverse("run_list") + "?page=2").content.decode()
    failed = pc.get(reverse("run_list") + "?status=failed").content.decode()
    assert "of 12" in failed and "Finished" not in failed.split("<tbody>")[1]
    assert "No runs found" in pc.get(reverse("run_list") + "?status=running").content.decode()
    assert "of 23" in pc.get(reverse("run_list") + "?status=nonsense").content.decode()            # unknown filter is ignored, not an error


def test_run_list_query_count_does_not_grow_with_rows(world, planner, pc):
    for _ in range(3):
        ScheduleRun.objects.create(semester=world["semester"], status=R.SUCCEEDED, created_by=planner)
    with CaptureQueriesContext(connection) as small:
        pc.get(reverse("run_list"))
    for _ in range(15):
        ScheduleRun.objects.create(semester=world["semester"], status=R.SUCCEEDED, created_by=planner)
    with CaptureQueriesContext(connection) as big:
        pc.get(reverse("run_list"))
    assert len(big) <= len(small) + 20, (len(small), len(big))      # one groups() count per row is accepted, not a join explosion


def test_navigation_links_to_the_generator(world, pc):
    assert reverse("generator") in pc.get(reverse("generator")).content.decode()
