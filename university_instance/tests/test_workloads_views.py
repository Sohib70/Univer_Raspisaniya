"""Lesson requirements and teaching-load screens: they render, filter, assign, lock, generate, export - and stay inside the user's scope."""
import csv
import io

import pytest
from django.test import Client
from django.urls import reverse
from openpyxl import load_workbook

from apps.workloads.models import LessonRequirement, Workload
from tests import factories as F

pytestmark = pytest.mark.django_db
AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


def login(user):
    c = Client()
    c.force_login(user)
    return c


@pytest.fixture
def c(world, planner):
    return login(planner)


def req_of(world, kind="lecture"):
    return LessonRequirement.objects.filter(semester=world["semester"], kind=kind).select_related("subject").first()


# ================================================================================================= requirements page
def test_the_requirements_page_lists_what_the_curriculum_asks_for(world, c):
    r = c.get(reverse("requirement_list"))
    html = r.content.decode()
    assert r.status_code == 200
    for subject in world["subjects"]:
        assert subject.name in html
    assert "data-crud" in html and reverse("requirement_table", args=[world["semester"].pk]) in html
    assert "Generate from curriculum" in html and "New requirement" in html


def test_the_table_partial_filters_and_paginates(world, c):
    url = reverse("requirement_table", args=[world["semester"].pk])
    everything = c.get(url).content.decode()
    labs = c.get(url, {"f_kind": "lab"}).content.decode()
    assert "Laboratory" in labs and "Lecture</span>" not in labs and "Lecture</span>" in everything
    assert "Nothing matches" in c.get(url, {"q": "no such thing anywhere"}).content.decode()
    assert "No qualified teacher" not in everything                        # every subject of the world has qualified teachers


def test_a_requirement_nobody_can_teach_is_flagged(world, c):
    for t in world["teachers"]:
        t.is_active = False
        t.save()
    html = c.get(reverse("requirement_table", args=[world["semester"].pk])).content.decode()
    assert "No qualified teacher" in html and "with no qualified teacher" in html


def test_without_a_semester_the_page_explains_what_to_do(db, planner):
    html = login(planner).get(reverse("requirement_list")).content.decode()
    assert "No semester yet" in html and reverse("semester_list") in html


def test_only_people_with_a_workload_permission_may_look():
    for role in ("teacher", "student"):
        u = F.make_user(role)
        assert login(u).get(reverse("requirement_list")).status_code == 403
        assert login(u).get(reverse("workload_report")).status_code == 403
    assert Client().get(reverse("requirement_list")).status_code == 302


# ================================================================================================= assigning a teacher
def test_the_assign_dialog_lists_the_qualified_teachers_with_their_load(world, c):
    req = req_of(world)
    html = c.get(reverse("requirement_assign", args=[req.pk])).content.decode()
    qualified = [t for t in world["teachers"] if t.qualifications.filter(subject=req.subject).exists()]
    assert qualified and all(t.full_name in html for t in qualified)
    assert 'name="teacher"' in html and "Lock this assignment" in html and req.subject.name in html


def test_assigning_locks_the_teacher_and_the_table_shows_it(world, c):
    req = req_of(world)
    teacher = next(t for t in world["teachers"] if t.qualifications.filter(subject=req.subject).exists())
    r = c.post(reverse("requirement_assign", args=[req.pk]), {"teacher": teacher.pk, "locked": "on"}, **AJAX)
    assert r.status_code == 200 and r.json()["ok"] and teacher.full_name in r.json()["message"]
    assert Workload.objects.get(requirement=req).locked is True
    table = c.get(reverse("requirement_table", args=[world["semester"].pk])).content.decode()
    assert teacher.full_name in table and "Locked" in table
    assert "locked teachers" in table


def test_a_teacher_who_cannot_teach_it_is_refused_and_the_dialog_is_shown_again(world, c):
    req = req_of(world)
    stranger = next(t for t in world["teachers"] if not t.qualifications.filter(subject=req.subject).exists())
    r = c.post(reverse("requirement_assign", args=[req.pk]), {"teacher": stranger.pk, "locked": "on"}, **AJAX)
    assert r.status_code == 422 and not r.json()["ok"] and "cannot be assigned" in r.json()["html"]
    assert not Workload.objects.filter(requirement=req).exists()


def test_removing_the_teacher_empties_the_cell(world, c):
    req = req_of(world)
    teacher = next(t for t in world["teachers"] if t.qualifications.filter(subject=req.subject).exists())
    c.post(reverse("requirement_assign", args=[req.pk]), {"teacher": teacher.pk}, **AJAX)
    assert Workload.objects.filter(requirement=req, locked=False).exists()                 # unchecked box = a proposal
    r = c.post(reverse("requirement_clear", args=[req.pk]), **AJAX)
    assert r.json()["ok"] and not Workload.objects.filter(requirement=req).exists()


def test_bulk_lock_and_unlock_follow_the_selection(world, c):
    lectures = LessonRequirement.objects.filter(semester=world["semester"], kind="lecture")
    for req in lectures:
        teacher = next(t for t in world["teachers"] if t.qualifications.filter(subject=req.subject).exists())
        c.post(reverse("requirement_assign", args=[req.pk]), {"teacher": teacher.pk}, **AJAX)
    url = reverse("requirement_bulk", args=[world["semester"].pk])
    r = c.post(url, {"action": "lock", "f_kind": "lecture"}, **AJAX)
    assert r.json()["ok"] and r.json()["changed"] == lectures.count() and Workload.objects.filter(locked=True).count() == lectures.count()
    assert c.post(url, {"action": "unlock", "f_kind": "practice"}, **AJAX).json()["changed"] == 0     # other kinds untouched
    assert c.post(url, {"action": "unlock", "f_kind": "lecture"}, **AJAX).json()["changed"] == lectures.count()
    assert c.post(url, {"action": "explode"}, **AJAX).status_code == 400


# ================================================================================================= manual requirements
def test_a_manual_requirement_can_be_created_edited_and_deleted(world, c):
    sem = world["semester"]
    new = reverse("requirement_new", args=[sem.pk])
    form = c.get(new).content.decode()
    assert "New requirement" in form and 'name="groups"' in form
    data = {"subject": world["subjects"][1].pk, "kind": "practice", "groups": [world["groups"][0].pk], "sessions_per_week": 2, "block_size": 1}
    assert c.post(new, data, **AJAX).json()["ok"]
    made = LessonRequirement.objects.get(semester=sem, source="manual")
    assert made.sessions_per_week == 2 and list(made.groups.all()) == [world["groups"][0]]
    assert "Edit requirement" in c.get(reverse("requirement_edit", args=[made.pk])).content.decode()
    data["sessions_per_week"] = 3
    assert c.post(reverse("requirement_edit", args=[made.pk]), data, **AJAX).json()["ok"]
    made.refresh_from_db()
    assert made.sessions_per_week == 3
    assert c.post(reverse("requirement_delete", args=[made.pk]), **AJAX).json()["ok"]
    assert not LessonRequirement.objects.filter(pk=made.pk).exists()


def test_a_bad_manual_requirement_comes_back_as_a_form_with_the_reasons(world, c):
    data = {"subject": world["subjects"][0].pk, "kind": "lecture", "groups": [], "sessions_per_week": 0, "block_size": 1}
    r = c.post(reverse("requirement_new", args=[world["semester"].pk]), data, **AJAX)
    assert r.status_code == 422 and "field-errors" in r.json()["html"]


def test_curriculum_requirements_cannot_be_edited_or_deleted_by_hand(world, c):
    req = req_of(world)
    assert c.get(reverse("requirement_edit", args=[req.pk])).status_code == 409
    assert c.post(reverse("requirement_delete", args=[req.pk]), **AJAX).status_code == 409
    assert LessonRequirement.objects.filter(pk=req.pk).exists()


def test_generating_from_the_curriculum_is_repeatable(world, c):
    before = LessonRequirement.objects.filter(semester=world["semester"]).count()
    r = c.post(reverse("requirement_generate", args=[world["semester"].pk]), **AJAX)
    assert r.json()["ok"] and r.json()["created"] == 0 and LessonRequirement.objects.filter(semester=world["semester"]).count() == before
    LessonRequirement.objects.filter(semester=world["semester"]).delete()
    again = c.post(reverse("requirement_generate", args=[world["semester"].pk]), **AJAX).json()
    assert again["created"] == before


def test_changes_need_the_manage_permission(world):
    viewer = F.make_user("rector")                                              # may read the load, may not change it
    c = login(viewer)
    req = req_of(world)
    assert c.get(reverse("requirement_list")).status_code == 200
    html = c.get(reverse("requirement_table", args=[world["semester"].pk])).content.decode()
    assert "data-crud-edit" not in html and "requirement_assign" not in html
    assert c.get(reverse("requirement_assign", args=[req.pk])).status_code == 403
    assert c.post(reverse("requirement_generate", args=[world["semester"].pk]), **AJAX).status_code == 403
    assert c.post(reverse("requirement_bulk", args=[world["semester"].pk]), {"action": "lock"}, **AJAX).status_code == 403


def test_a_dean_sees_only_the_requirements_of_their_own_faculty(world):
    from apps.workloads.services import generate_requirements
    other = F.make_world()                                                       # a second faculty with its own groups
    generate_requirements(other["semester"])
    dean = F.make_user("dean", faculty=world["faculty"])
    c = login(dean)
    mine = LessonRequirement.objects.filter(groups__in=world["groups"]).distinct()
    foreign = LessonRequirement.objects.filter(groups__in=other["groups"]).exclude(pk__in=mine).first()
    assert mine.exists() and foreign is not None
    html = c.get(reverse("requirement_table", args=[world["semester"].pk])).content.decode()
    assert world["subjects"][0].name in html and other["subjects"][0].name not in html
    assert c.get(reverse("requirement_assign", args=[mine.first().pk])).status_code == 200
    assert c.get(reverse("requirement_assign", args=[foreign.pk])).status_code == 404       # indistinguishable from a missing one


# ================================================================================================= teaching-load report
def test_the_report_shows_every_teacher_with_the_load_against_the_limit(world, c):
    req = req_of(world)
    teacher = next(t for t in world["teachers"] if t.qualifications.filter(subject=req.subject).exists())
    c.post(reverse("requirement_assign", args=[req.pk]), {"teacher": teacher.pk, "locked": "on"}, **AJAX)
    r = c.get(reverse("workload_report"), {"semester": world["semester"].pk})
    html = r.content.decode()
    assert r.status_code == 200 and all(t.full_name in html for t in world["teachers"])
    assert world["department"].name in html and "chWorkload" in html and "wl-chart-data" in html
    assert "Over the weekly limit" in html and "Excel" in html


def test_an_overloaded_teacher_is_called_out(world, c):
    teacher = world["teachers"][0]
    teacher.weekly_load = 1
    teacher.save()
    for req in LessonRequirement.objects.filter(semester=world["semester"], subject__qualifications__teacher=teacher).distinct():
        Workload.objects.update_or_create(requirement=req, defaults={"teacher": teacher, "locked": False})
    html = c.get(reverse("workload_report")).content.decode()
    assert "Over limit" in html


def test_the_report_can_be_downloaded_as_excel_and_csv(world, c):
    sem = world["semester"]
    x = c.get(reverse("workload_export"), {"semester": sem.pk, "format": "xlsx"})
    assert x.status_code == 200 and "spreadsheetml" in x["Content-Type"]
    wb = load_workbook(io.BytesIO(x.content))
    names = {row[2].value for row in wb.worksheets[0].iter_rows(min_row=2)}
    assert {t.full_name for t in world["teachers"]} <= names and len(wb.sheetnames) == 3
    y = c.get(reverse("workload_export"), {"semester": sem.pk, "format": "csv"})
    rows = list(csv.reader(io.StringIO(y.content.decode("utf-8-sig"))))
    assert len(rows) == 1 + len(world["teachers"]) and y["Content-Disposition"].endswith('.csv"')
    assert c.get(reverse("workload_export"), {"format": "pdf"}).status_code == 400


def test_the_report_without_a_semester_explains_what_to_do(db, planner):
    html = login(planner).get(reverse("workload_report")).content.decode()
    assert "No semester yet" in html


@pytest.mark.parametrize("code,title,leftovers", [
    ("uz", "Oʻquv yuklamasi", ["Generate from curriculum", "New requirement", "Lock proposed", "Choose teacher", "Kind:", "Search subject"]),
    ("ru", "Учебная нагрузка", ["Generate from curriculum", "New requirement", "Lock proposed", "Choose teacher", "Kind:", "Search subject"]),
])
def test_both_screens_speak_the_viewers_language(world, planner, code, title, leftovers):
    planner.language = code
    planner.save()
    c = login(planner)
    req = req_of(world)
    pages = [c.get(reverse("requirement_list")).content.decode(), c.get(reverse("workload_report")).content.decode(),
             c.get(reverse("requirement_assign", args=[req.pk])).content.decode(),
             c.get(reverse("requirement_new", args=[world["semester"].pk])).content.decode()]
    assert f'<html lang="{code}"' in pages[0] and title in pages[1]
    for html in pages:
        for english in leftovers + ["Over the weekly limit", "Lock this assignment", "Sessions per week", "Session length"]:
            assert english not in html, (code, english)
