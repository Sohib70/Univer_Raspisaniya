"""Performance guard for the generator on a mid-size university (not a micro benchmark: generous limits, real CP-SAT)."""
import time

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.optimization import services as opt
from apps.optimization.models import ScheduleRun
from apps.workloads.services import generate_requirements
from tests import factories as F

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def big(db):
    w = F.make_world(groups=16, subjects=6, teachers_per_subject=3, rooms=10)
    generate_requirements(w["semester"])
    return w


def test_preflight_is_fast_and_does_not_query_per_requirement(big):
    t0 = time.monotonic()
    with CaptureQueriesContext(connection) as q:
        r = opt.preflight(big["semester"])
    took = time.monotonic() - t0
    assert r["sessions"] > 100 and r["errors"] == 0
    assert took < 8, f"pre-check took {took:.1f}s"
    assert len(q) < 400, f"{len(q)} queries for {r['requirements']} requirements"


def test_a_mid_size_timetable_is_solved_within_its_budget(big, planner):
    t0 = time.monotonic()
    run = opt.start_run(planner, big["semester"], time_limit=30)
    took = time.monotonic() - t0
    run.refresh_from_db()
    assert run.status == ScheduleRun.Status.SUCCEEDED, run.log
    assert run.solver_status in ("OPTIMAL", "FEASIBLE") and run.unplaced == [], (run.solver_status, run.unplaced[:3])
    assert took < 30 + 25, f"a 30 s budget took {took:.0f}s in total (build + solve + validate + save)"
    version = run.versions.get()
    assert version.sessions.count() == run.sessions_count > 100
    assert version.status == "VALIDATED"
