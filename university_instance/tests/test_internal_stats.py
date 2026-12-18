"""``/internal/stats/``: counts for the central dashboard, only for someone who holds the instance's own key."""
import time

import pytest
from django.conf import settings
from django.test import Client

from apps.core.internal import stats_signature
from tests import factories as F

pytestmark = pytest.mark.django_db
KEY = "stats-key-" + "k" * 40


@pytest.fixture(autouse=True)
def _key(settings):
    settings.SUPPORT_SIGNING_KEY = KEY


def get(ts=None, sig=None, key=KEY, slug=None, headers=True):
    ts = int(time.time()) if ts is None else ts
    sig = sig if sig is not None else stats_signature(key, slug or settings.UNIVERSITY_SLUG, ts)
    extra = {"HTTP_X_STATS_TIME": str(ts), "HTTP_X_STATS_SIGNATURE": sig} if headers else {}
    return Client().get("/internal/stats/", **extra)


def test_counts_for_a_valid_signature(world, planner):
    F.make_user("teacher")
    r = get()
    assert r.status_code == 200 and "no-store" in r["Cache-Control"]
    d = r.json()
    assert d["university"] == settings.UNIVERSITY_SLUG and d["users"]["total"] >= 2 and d["users"]["by_role"]["study_department"] == 1
    assert d["teachers"] >= 1 and d["groups"] >= 1 and d["published_timetable"] is False
    assert set(d) == {"university", "version", "users", "teachers", "students", "groups", "published_timetable"}     # nothing else leaves


def test_no_personal_data_in_the_answer(world, planner):
    body = get().content.decode()
    assert planner.username not in body and "@" not in body


@pytest.mark.parametrize("case", ["no_headers", "wrong_key", "wrong_slug", "old", "future", "bad_sig", "bad_time"])
def test_everything_else_looks_like_a_page_that_does_not_exist(case):
    r = {"no_headers": lambda: get(headers=False), "wrong_key": lambda: get(key="x" * 40), "wrong_slug": lambda: get(slug="other-uni"),
         "old": lambda: get(ts=int(time.time()) - 300), "future": lambda: get(ts=int(time.time()) + 300), "bad_sig": lambda: get(sig="0" * 64),
         "bad_time": lambda: Client().get("/internal/stats/", HTTP_X_STATS_TIME="soon", HTTP_X_STATS_SIGNATURE="x")}[case]()
    assert r.status_code == 404


def test_off_without_a_key(settings):
    settings.SUPPORT_SIGNING_KEY = ""
    assert get(key="").status_code == 404


def test_post_is_refused_and_support_users_are_not_counted(world, planner):
    assert Client().post("/internal/stats/").status_code == 405
    before = get().json()["users"]["total"]
    F.make_user("support")
    assert get().json()["users"]["total"] == before
