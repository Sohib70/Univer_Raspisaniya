"""Regression: a CRUD list with more than one page used to crash on its FIRST page (``previous_page_number`` of page 1 raises)."""
import pytest
from django.test import Client
from django.urls import reverse

from tests import factories as F

pytestmark = pytest.mark.django_db


@pytest.mark.parametrize("key", ["faculty", "group", "teacher"])
def test_lists_with_several_pages_render_on_every_page(db, key):
    world = F.make_world(groups=3)
    if key == "faculty":
        for _ in range(24):
            F.make_faculty()
    elif key == "group":
        for _ in range(24):
            F.make_group(program=world["program"])
    else:
        for _ in range(24):
            F.make_teacher(department=world["department"])
    c = Client()
    c.force_login(F.make_user("university_admin"))
    ajax = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
    for page in (1, 2, 99):                       # first, last, and a page past the end (clamped by Paginator.get_page)
        for name in (f"{key}_list", f"{key}_table"):
            r = c.get(reverse(name), {"page": page}, **ajax)
            assert r.status_code == 200, (name, page, r.status_code)
    html = c.get(reverse(f"{key}_table"), **ajax).content.decode()
    assert 'data-page="2"' in html and "Showing 1–20 of" in html
