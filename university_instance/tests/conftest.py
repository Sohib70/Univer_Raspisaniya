import pytest

from tests import factories as F


@pytest.fixture(autouse=True)
def _default_language():
    """A request leaves its language active in the thread (the next request sets its own); code that runs outside a request must not inherit it."""
    from django.utils import translation

    translation.deactivate()
    yield
    translation.deactivate()


@pytest.fixture
def world(db):
    """Small complete university with generated lesson requirements."""
    from apps.workloads.services import generate_requirements

    w = F.make_world()
    generate_requirements(w["semester"])
    return w


@pytest.fixture
def planner(db):
    return F.make_user("study_department")


@pytest.fixture
def admin_user(db):
    return F.make_user("university_admin")
