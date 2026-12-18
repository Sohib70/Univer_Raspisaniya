"""Smoke test of the timetable / versions screens: every page opens for the roles that may see it and nobody else."""
import pytest
from django.test import Client
from django.urls import reverse

from apps.scheduling import services as svc
from tests import factories as F


@pytest.fixture
def version(world):
    return svc.create_version(world["semester"], [], label="smoke")


def _client(user):
    c = Client()
    c.force_login(user)
    return c


@pytest.mark.parametrize("name,needs_pk", [("timetable", False), ("version_list", False), ("version_detail", True)])
def test_planner_can_open_pages(planner, version, name, needs_pk):
    url = reverse(name, args=[version.pk]) if needs_pk else reverse(name)
    resp = _client(planner).get(url)
    assert resp.status_code == 200, resp.content[:400]


def test_timetable_partial_for_ajax(planner, version):
    resp = _client(planner).get(reverse("timetable"), {"version": version.pk, "mode": "week"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
    assert resp.status_code == 200


def test_anonymous_is_sent_to_login(version):
    for url in (reverse("timetable"), reverse("version_list"), reverse("version_detail", args=[version.pk])):
        resp = Client().get(url)
        assert resp.status_code == 302 and "/login/" in resp["Location"]


def test_student_cannot_open_version_screens(world, version):
    student = F.make_user("student")
    c = _client(student)
    assert c.get(reverse("version_list")).status_code == 403
    assert c.get(reverse("version_detail", args=[version.pk])).status_code in (403, 404)


def test_unpublished_draft_is_invisible_to_a_teacher(world, version):
    teacher = F.make_user("teacher")
    resp = _client(teacher).get(reverse("timetable"), {"version": version.pk})
    assert resp.status_code == 200
    assert b"smoke" not in resp.content          # the draft's label never leaks to non-planners
