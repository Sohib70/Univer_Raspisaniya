"""Timetable / versions / manual-edit screens against a REAL generated timetable (CP-SAT, eager Celery).

Covers: scope isolation per role (teacher, student, dean), draft invisibility, the status workflow endpoints and their
permissions, publish-archives-previous, manual edit (form, conflict refusal, success, delete, add back) and the AJAX partial.
"""
import json
from types import SimpleNamespace

import pytest
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.optimization import services as opt
from apps.scheduling import services as sched
from apps.scheduling.grid import load_grid
from apps.scheduling.models import LessonSession, ScheduleChange, ScheduleVersion
from tests import factories as F

pytestmark = pytest.mark.django_db(transaction=True)
S = ScheduleVersion.Status


def login(user):
    c = Client()
    c.force_login(user)
    return c


def post(client, url, data=None):
    return client.post(url, data or {}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")


@pytest.fixture
def uni(world, planner):
    run = opt.start_run(planner, world["semester"], time_limit=10)
    run.refresh_from_db()
    version = run.versions.order_by("variant").first()
    assert version is not None and version.sessions.count() > 0, "the generator produced nothing to test with"
    return SimpleNamespace(world=world, planner=planner, version=version, c=login(planner))


def publish(uni, version=None):
    version = version or uni.version
    assert version.status == S.VALIDATED, f"generator result must be valid, got {version.status}: {version.validation_errors}"
    sched.approve(version, uni.planner)
    published, _ = sched.publish(version, uni.planner)
    return published


def entries(resp):
    return resp.context["data"]["entries"] if resp.context["data"] else []


# ------------------------------------------------------------------------------------------------ the page
def test_planner_sees_the_generated_lessons(uni):
    resp = uni.c.get(reverse("timetable"), {"version": uni.version.pk})
    assert resp.status_code == 200
    assert resp.context["state"] == "ok"
    names = {s.subject.name for s in uni.version.sessions.select_related("subject")}
    body = resp.content.decode()
    assert all(n in body for n in names)                     # every subject of the version is drawn on the week grid
    assert len(entries(resp)) == uni.version.sessions.count()


def test_group_mode_shows_only_that_group(uni):
    group = uni.world["groups"][0]
    resp = uni.c.get(reverse("timetable"), {"version": uni.version.pk, "mode": "group", "entity": group.pk})
    assert resp.status_code == 200 and entries(resp)
    assert all(group.pk in e["group_ids"] for e in entries(resp))


def test_teacher_and_room_modes_filter(uni):
    s = uni.version.sessions.first()
    r = uni.c.get(reverse("timetable"), {"version": uni.version.pk, "mode": "teacher", "entity": s.teacher_id})
    assert entries(r) and all(e["teacher_id"] == s.teacher_id for e in entries(r))
    r = uni.c.get(reverse("timetable"), {"version": uni.version.pk, "mode": "room", "entity": s.classroom_id})
    assert entries(r) and all(e["room_id"] == s.classroom_id for e in entries(r))


def test_tampered_entity_is_never_queried(uni):
    resp = uni.c.get(reverse("timetable"), {"version": uni.version.pk, "mode": "teacher", "entity": 987654})
    assert resp.status_code == 200 and resp.context["state"] == "needs_entity" and resp.context["data"] is None


def test_search_day_and_kind_filters(uni):
    first = uni.version.sessions.select_related("subject").first()
    r = uni.c.get(reverse("timetable"), {"version": uni.version.pk, "q": first.subject.code})
    assert entries(r) and all(first.subject.code in e["subject_code"] for e in entries(r))
    r = uni.c.get(reverse("timetable"), {"version": uni.version.pk, "q": "no-such-thing-xyz"})
    assert r.context["state"] == "no_match" and not entries(r)
    r = uni.c.get(reverse("timetable"), {"version": uni.version.pk, "kind": "lab"})
    assert all(e["kind"] == "lab" for e in entries(r))
    r = uni.c.get(reverse("timetable"), {"version": uni.version.pk, "day": first.weekday})
    assert all(e["day"] == first.weekday for e in entries(r))


def test_ajax_returns_only_the_result_block(uni):
    resp = uni.c.get(reverse("timetable"), {"version": uni.version.pk}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    names = [t.name for t in resp.templates]
    assert "timetable/_result.html" in names and "timetable/index.html" not in names
    assert "X-Requested-With" in resp["Vary"] and "no-store" in resp["Cache-Control"]


def test_timetable_page_has_no_n_plus_one(uni):
    with CaptureQueriesContext(connection) as q:
        assert uni.c.get(reverse("timetable"), {"version": uni.version.pk}).status_code == 200
    assert len(q) < 70, f"{len(q)} queries for one timetable page"


# ------------------------------------------------------------------------------------------------ scope per role
def test_teacher_sees_only_own_lessons_and_only_when_published(uni):
    s = uni.version.sessions.select_related("teacher").first()
    user = F.make_user("teacher")
    s.teacher.user = user
    s.teacher.save(update_fields=["user"])
    c = login(user)
    draft = c.get(reverse("timetable"), {"version": uni.version.pk})
    assert draft.status_code == 200 and draft.context["version"] is None          # unpublished: invisible
    publish(uni)
    resp = c.get(reverse("timetable"), {"mode": "teacher", "entity": uni.version.sessions.exclude(teacher=s.teacher).first().teacher_id}
                 if uni.version.sessions.exclude(teacher=s.teacher).exists() else {})
    assert entries(resp) and all(e["teacher_id"] == s.teacher_id for e in entries(resp))
    assert resp.context["mode"] == "week"                                         # modes other than "week" are not offered


def test_student_sees_only_the_own_group(uni):
    group = uni.world["groups"][0]
    user = F.make_user("student")
    F.make_student(group=group, user=user)
    publish(uni)
    resp = login(user).get(reverse("timetable"))
    assert entries(resp) and all(group.pk in e["group_ids"] for e in entries(resp))
    other = uni.world["groups"][1]
    tamper = login(user).get(reverse("timetable"), {"mode": "group", "entity": other.pk})
    assert all(group.pk in e["group_ids"] for e in entries(tamper))


def test_dean_of_another_faculty_sees_nothing(uni):
    publish(uni)
    own = F.make_user("dean", faculty=uni.world["faculty"])
    other = F.make_user("dean", faculty=F.make_faculty())
    assert entries(login(own).get(reverse("timetable")))
    assert not entries(login(other).get(reverse("timetable")))


def test_anonymous_and_student_are_kept_out_of_planner_screens(uni):
    detail = reverse("version_detail", args=[uni.version.pk])
    assert Client().get(detail).status_code == 302
    student = login(F.make_user("student"))
    assert student.get(reverse("version_list")).status_code == 403
    assert student.get(detail).status_code == 403
    dean = login(F.make_user("dean", faculty=uni.world["faculty"]))
    assert dean.get(detail).status_code == 403            # the detail report names the whole university's lessons


# ------------------------------------------------------------------------------------------------ versions + workflow
def test_version_list_and_detail_render(uni):
    resp = uni.c.get(reverse("version_list"), {"semester": uni.world["semester"].pk})
    assert resp.status_code == 200 and uni.version.title.split(" ")[0] in resp.content.decode()
    detail = uni.c.get(reverse("version_detail", args=[uni.version.pk]))
    assert detail.status_code == 200 and "history" in detail.context


def test_status_workflow_and_permissions(uni):
    v = uni.version
    assert post(uni.c, reverse("version_validate", args=[v.pk])).json()["ok"]
    assert uni.c.get(reverse("version_approve", args=[v.pk])).status_code == 405          # POST only
    rector = login(F.make_user("rector"))
    assert post(rector, reverse("version_publish", args=[v.pk])).status_code == 403        # rector may approve, not publish
    assert post(login(F.make_user("student")), reverse("version_approve", args=[v.pk])).status_code == 403
    r = post(uni.c, reverse("version_publish", args=[v.pk]))
    assert r.status_code == 409 and not r.json()["ok"]                                       # cannot skip approval
    assert post(rector, reverse("version_approve", args=[v.pk])).json()["ok"]
    v.refresh_from_db()
    assert v.status == S.APPROVED
    assert post(rector, reverse("version_revoke", args=[v.pk])).json()["ok"]
    assert post(rector, reverse("version_approve", args=[v.pk])).json()["ok"]
    out = post(uni.c, reverse("version_publish", args=[v.pk])).json()
    assert out["ok"] and out["status"] == "PUBLISHED"
    assert post(uni.c, reverse("version_archive", args=[v.pk])).status_code == 409           # a published version is replaced, not archived


def test_publishing_a_new_version_archives_but_never_deletes_the_old_one(uni):
    first = publish(uni)
    clone = post(uni.c, reverse("version_clone", args=[first.pk])).json()
    assert clone["ok"] and "redirect" in clone
    second = ScheduleVersion.objects.exclude(pk=first.pk).get()
    assert second.status == S.VALIDATED and second.based_on_id == first.pk
    sched.approve(second, uni.planner)
    assert post(uni.c, reverse("version_publish", args=[second.pk])).json()["ok"]
    first.refresh_from_db()
    assert first.status == S.ARCHIVED and first.sessions.exists()                            # kept, with its lessons
    assert ScheduleVersion.objects.filter(status=S.PUBLISHED).count() == 1
    assert ScheduleChange.objects.filter(version=first, action="archived").exists()


def test_compare_partial(uni):
    clone = sched.clone_version(uni.version, uni.planner)
    ok = uni.c.get(reverse("version_compare", args=[clone.pk]), {"with": uni.version.pk})
    assert ok.status_code == 200
    bad = uni.c.get(reverse("version_compare", args=[clone.pk]), {"with": 987654})
    assert bad.status_code == 400
    assert uni.c.get(reverse("version_detail", args=[clone.pk]), {"compare": uni.version.pk}).status_code == 200


# ------------------------------------------------------------------------------------------------ manual edit
def _free_move(uni, session):
    """Try every day/lesson until the server accepts the move (a legal one always exists in this small world)."""
    grid = load_grid()
    url = reverse("session_edit", args=[uni.version.pk, session.pk])
    for day in grid.days:
        for slot in grid.slots:
            if (day, slot) == (session.weekday, session.start_slot):
                continue
            r = post(uni.c, url, {"weekday": day, "start_slot": slot})
            if r.status_code == 200:
                return day, slot, r.json()
    return None


def test_edit_form_renders_with_choices(uni):
    s = uni.version.sessions.first()
    resp = uni.c.get(reverse("session_form", args=[uni.version.pk, s.pk]))
    html = resp.content.decode()
    assert resp.status_code == 200 and "data-tt-edit-form" in html and "data-tt-delete" in html and 'name="weekday"' in html
    assert f'value="{s.classroom_id}" selected' in html and f'value="{s.teacher_id}" selected' in html


def test_edit_refuses_a_move_that_breaks_a_rule_and_saves_nothing(uni):
    sessions = list(uni.version.sessions.prefetch_related("groups"))
    a = sessions[0]
    b = next(s for s in sessions[1:] if set(g.pk for g in s.groups.all()) & set(g.pk for g in a.groups.all())
             and (s.weekday, s.start_slot) != (a.weekday, a.start_slot))
    r = post(uni.c, reverse("session_edit", args=[uni.version.pk, a.pk]), {"weekday": b.weekday, "start_slot": b.start_slot})
    body = r.json()
    assert r.status_code == 409 and body["conflict"] and body["errors"] and not body["ok"]
    a.refresh_from_db()
    assert (a.weekday, a.start_slot) != (b.weekday, b.start_slot)                       # nothing was saved


def test_edit_success_is_logged_and_revalidated(uni):
    s = uni.version.sessions.first()
    moved = _free_move(uni, s)
    assert moved is not None, "no legal move found"
    day, slot, body = moved
    s.refresh_from_db()
    assert (s.weekday, s.start_slot) == (day, slot) and body["status"] in ("VALIDATED", "DRAFT")
    assert ScheduleChange.objects.filter(version=uni.version, action="session_edited", session_id=s.pk).exists()


def test_edit_validates_input(uni):
    s = uni.version.sessions.first()
    url = reverse("session_edit", args=[uni.version.pk, s.pk])
    assert post(uni.c, url, {"weekday": 6, "start_slot": 1}).status_code == 400          # Sunday is not a working day
    assert post(uni.c, url, {"weekday": 0, "start_slot": 99}).status_code == 400
    assert post(uni.c, url, {"weekday": "x", "start_slot": 1}).status_code == 400
    assert post(uni.c, url, {"weekday": s.weekday, "start_slot": s.start_slot, "classroom": 987654}).status_code == 400


def test_delete_then_add_the_lesson_back(uni):
    s = uni.version.sessions.first()
    orig = dict(weekday=s.weekday, start_slot=s.start_slot, classroom=s.classroom_id, teacher=s.teacher_id)
    req_id = s.requirement_id
    before = uni.version.sessions.count()
    r = post(uni.c, reverse("session_delete", args=[uni.version.pk, s.pk])).json()
    assert r["ok"] and uni.version.sessions.count() == before - 1
    listing = uni.c.get(reverse("session_add", args=[uni.version.pk]))
    assert listing.status_code == 200 and "data-tt-place" in listing.content.decode()
    form = uni.c.get(reverse("session_add", args=[uni.version.pk]), {"requirement": req_id})
    assert form.status_code == 200 and "data-tt-add-form" in form.content.decode()
    r = post(uni.c, reverse("session_add", args=[uni.version.pk]), {"requirement": req_id, "weekday": orig["weekday"],
                                                                     "start_slot": orig["start_slot"], "classroom": orig["classroom"],
                                                                     "teacher": orig["teacher"]})
    assert r.status_code == 200 and r.json()["ok"], r.content
    assert uni.version.sessions.count() == before
    uni.version.refresh_from_db()
    assert uni.version.status == S.VALIDATED                                              # back to a complete, valid timetable


def test_add_rejects_an_unknown_or_complete_requirement(uni):
    url = reverse("session_add", args=[uni.version.pk])
    assert post(uni.c, url, {"requirement": 987654, "weekday": 0, "start_slot": 1}).status_code == 400
    assert uni.c.get(url, {"requirement": uni.version.sessions.first().requirement_id}).status_code == 404   # nothing missing there


def test_locked_versions_cannot_be_edited(uni):
    s = uni.version.sessions.first()
    sched.approve(uni.version, uni.planner)
    assert uni.c.get(reverse("session_form", args=[uni.version.pk, s.pk])).status_code == 409
    r = post(uni.c, reverse("session_edit", args=[uni.version.pk, s.pk]), {"weekday": s.weekday, "start_slot": s.start_slot})
    assert r.status_code == 409 and "locked" in r.json()["message"]
    assert post(uni.c, reverse("session_delete", args=[uni.version.pk, s.pk])).status_code == 409
    assert LessonSession.objects.filter(pk=s.pk).exists()


def test_only_schedule_editors_may_edit(uni):
    s = uni.version.sessions.first()
    for user in (F.make_user("teacher"), F.make_user("student"), F.make_user("dean", faculty=uni.world["faculty"]),
                 F.make_user("department_head")):
        c = login(user)
        assert c.get(reverse("session_form", args=[uni.version.pk, s.pk])).status_code == 403
        assert post(c, reverse("session_edit", args=[uni.version.pk, s.pk]), {"weekday": 0, "start_slot": 1}).status_code == 403
        assert post(c, reverse("session_delete", args=[uni.version.pk, s.pk])).status_code == 403
    assert LessonSession.objects.filter(pk=s.pk).exists()


def test_a_lesson_of_another_version_is_a_404(uni):
    other = sched.clone_version(uni.version, uni.planner)
    foreign = other.sessions.first()
    r = uni.c.get(reverse("session_form", args=[uni.version.pk, foreign.pk]))
    assert r.status_code == 404


def test_edit_endpoints_answer_json_conflict_shape(uni):
    """The front end relies on this exact shape to show the rule list."""
    sessions = list(uni.version.sessions.prefetch_related("groups"))
    a = sessions[0]
    b = next(s for s in sessions[1:] if set(g.pk for g in s.groups.all()) & set(g.pk for g in a.groups.all()))
    r = post(uni.c, reverse("session_edit", args=[uni.version.pk, a.pk]), {"weekday": b.weekday, "start_slot": b.start_slot})
    body = json.loads(r.content)
    assert set(body) >= {"ok", "conflict", "message", "errors"} and {"code", "title", "message"} <= set(body["errors"][0])
