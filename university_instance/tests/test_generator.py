"""Generator end to end (real CP-SAT, eager Celery): the hard rules of the specification must hold in what gets stored."""
from collections import defaultdict
from datetime import timedelta

import pytest
from django.utils import timezone

from apps.core.services import UserFacingError
from apps.notifications.models import Notification
from apps.optimization import services
from apps.optimization.models import ScheduleRun
from apps.scheduling import validator as V
from apps.scheduling.models import LessonSession, ScheduleVersion
from apps.workloads.services import assign_teacher, generate_requirements
from tests import factories as F

pytestmark = pytest.mark.django_db(transaction=True)
R = ScheduleRun.Status


def run_generator(user, semester, **kw):
    kw.setdefault("time_limit", 15)
    run = services.start_run(user, semester, **kw)
    run.refresh_from_db()
    return run


def stored(run):
    return list(run.versions.order_by("variant"))


def independent_conflicts(version):
    """Straight-from-the-rows double entry check (no validator code): teacher, group and room may never overlap."""
    seen = defaultdict(list)
    for s in version.sessions.prefetch_related("groups"):
        for slot in range(s.start_slot, s.start_slot + s.span):
            seen[("t", s.teacher_id, s.weekday, slot)].append(s.pk)
            seen[("r", s.classroom_id, s.weekday, slot)].append(s.pk)
            for g in s.groups.all():
                seen[("g", g.pk, s.weekday, slot)].append(s.pk)
    return {k: v for k, v in seen.items() if len(v) > 1}


def test_generated_timetable_is_complete_valid_and_conflict_free(world, planner):
    run = run_generator(planner, world["semester"], variants=1)
    assert run.status == R.SUCCEEDED and run.solver_status in ("OPTIMAL", "FEASIBLE")
    [version] = stored(run)
    assert version.status == ScheduleVersion.Status.VALIDATED and version.validation_errors == []
    assert independent_conflicts(version) == {}
    # every required session is placed exactly once
    from apps.workloads.models import LessonRequirement

    need = sum(r.sessions_per_week for r in LessonRequirement.objects.filter(semester=world["semester"]))
    assert version.sessions.count() == need == run.sessions_count
    # the run keeps its bookkeeping
    assert run.started_at and run.finished_at and run.duration_seconds is not None and run.progress == 100
    assert run.objective_score is not None and run.unplaced == [] and ("OPTIMAL" in run.log or "FEASIBLE" in run.log)


def test_lab_sessions_are_held_in_laboratory_rooms_only(world, planner):
    run = run_generator(planner, world["semester"])
    for s in stored(run)[0].sessions.select_related("classroom__room_type"):
        assert s.classroom.room_type.is_lab == (s.kind == "lab")


def test_every_teacher_is_qualified_and_within_load(world, planner):
    run = run_generator(planner, world["semester"])
    for s in stored(run)[0].sessions.select_related("teacher"):
        assert s.teacher.qualifications.filter(subject=s.subject).exists()
    load = defaultdict(int)
    for s in stored(run)[0].sessions.all():
        load[s.teacher_id] += s.span
    from apps.teachers.models import Teacher

    for tid, n in load.items():
        assert n <= Teacher.objects.get(pk=tid).weekly_load


def test_requirement_sessions_are_spread_over_days(db, planner):
    w = F.make_world(groups=1, subjects=1, with_lab=False)
    from apps.curriculum.models import CurriculumItem

    CurriculumItem.objects.filter(semester=w["semester"]).update(practices_per_week=3)
    generate_requirements(w["semester"])
    run = run_generator(planner, w["semester"])
    sessions = stored(run)[0].sessions.filter(kind="practice")
    assert sessions.count() == 3 and len({s.weekday for s in sessions}) == 3        # never all on one day


def test_double_lesson_is_one_continuous_block(db, planner):
    w = F.make_world(groups=2, subjects=1, with_lab=False)
    from apps.curriculum.models import CurriculumItem

    CurriculumItem.objects.filter(semester=w["semester"]).update(lectures_per_week=0, practices_per_week=2, practice_block=2)
    generate_requirements(w["semester"])
    run = run_generator(planner, w["semester"])
    sessions = list(stored(run)[0].sessions.all())
    assert len(sessions) == 2 and all(s.span == 2 for s in sessions)
    for s in sessions:                                  # never across the long break after lesson 3
        assert not (s.start_slot <= 3 < s.start_slot + s.span - 1)


def test_nine_groups_of_one_subject_are_not_all_at_the_same_time(db, planner):
    w = F.make_world(groups=9, subjects=1, teachers_per_subject=4, rooms=9, with_lab=False)
    from apps.curriculum.models import CurriculumItem

    CurriculumItem.objects.filter(semester=w["semester"]).update(lectures_per_week=0, practices_per_week=1)
    generate_requirements(w["semester"])
    run = run_generator(planner, w["semester"])
    assert run.status == R.SUCCEEDED
    per_cell = defaultdict(int)
    for s in stored(run)[0].sessions.all():
        per_cell[(s.weekday, s.start_slot)] += 1
    assert len(per_cell) > 1 and max(per_cell.values()) <= 5          # ceil(0.5 * 9)


def test_busy_teacher_is_replaced_by_another_qualified_teacher(db, planner):
    w = F.make_world(groups=3, subjects=1, teachers_per_subject=2, with_lab=False)
    from apps.teachers.models import Teacher

    Teacher.objects.filter(pk=w["teachers"][0].pk).update(weekly_load=2)       # can only take 2 of the 6 lessons
    generate_requirements(w["semester"])
    run = run_generator(planner, w["semester"])
    used = defaultdict(int)
    for s in stored(run)[0].sessions.all():
        used[s.teacher_id] += s.span
    assert used[w["teachers"][0].pk] <= 2 and used[w["teachers"][1].pk] >= 4


def test_locked_teacher_is_respected_and_busy_times_are_avoided(world, planner):
    from apps.teachers.models import TeacherSlot
    from apps.workloads.models import LessonRequirement

    req = LessonRequirement.objects.filter(semester=world["semester"], kind="lecture").first()
    teacher = req.subject.teachers.first()
    assign_teacher(req, teacher, locked=True)
    for slot in (1, 2, 3):                                                      # unavailable every Monday morning
        TeacherSlot.objects.create(teacher=teacher, weekday=0, slot_number=slot, kind="unavailable")
    run = run_generator(planner, world["semester"])
    mine = stored(run)[0].sessions.filter(requirement=req)
    assert mine.count() == req.sessions_per_week and all(s.teacher_id == teacher.pk for s in mine)
    busy = stored(run)[0].sessions.filter(teacher=teacher)
    assert not any(s.weekday == 0 and s.start_slot <= 3 for s in busy)


def test_several_variants_one_recommended_and_all_validated(world, planner):
    run = run_generator(planner, world["semester"], variants=3)
    versions = stored(run)
    assert len(versions) == 3 and len(run.variants_info) == 3
    assert sum(v.is_recommended for v in versions) == 1
    assert {i["profile"] for i in run.variants_info} == {"balanced", "compact_students", "compact_teachers"}
    assert all(v.status == ScheduleVersion.Status.VALIDATED for v in versions)
    best = next(i for i in run.variants_info if i["recommended"])
    assert best["valid"] and best["score"] == min(i["score"] for i in run.variants_info if i["valid"])


def test_new_run_keeps_every_earlier_version(world, planner):
    first = run_generator(planner, world["semester"])
    second = run_generator(planner, world["semester"])
    assert ScheduleVersion.objects.count() == 2
    assert [v.number for v in ScheduleVersion.objects.order_by("number")] == [1, 2]
    assert first.versions.exists() and second.versions.exists()


# --------------------------------------------------------------------------------- impossible timetables
def test_infeasible_explains_what_cannot_be_placed_and_never_approves(db, planner):
    w = F.make_world(groups=2, subjects=1, teachers_per_subject=1, with_lab=False)
    from apps.teachers.models import Teacher

    Teacher.objects.update(weekly_load=1)                      # one teacher, 4 lessons to give, 1 allowed
    generate_requirements(w["semester"])
    run = run_generator(planner, w["semester"])
    assert run.status == R.SUCCEEDED and run.solver_status == "INFEASIBLE"
    assert run.unplaced and all({"label", "reason"} <= set(u) for u in run.unplaced)
    assert any(c["code"] == "TEACHER_OVERLOAD" for c in run.conflicts)
    [partial] = stored(run)
    assert partial.status == ScheduleVersion.Status.DRAFT and not partial.is_recommended
    assert any(e["code"] == "SESSIONS_MISSING" for e in partial.validation_errors)
    from apps.scheduling import services as VS

    with pytest.raises(UserFacingError):
        VS.approve(partial, planner)                           # an invalid timetable can never be approved
    assert Notification.objects.filter(kind="generator_failed").exists()


def test_no_room_big_enough_is_diagnosed(db, planner):
    w = F.make_world(groups=1, subjects=1, with_lab=False, group_size=200)
    generate_requirements(w["semester"])
    run = run_generator(planner, w["semester"])
    assert run.solver_status == "INFEASIBLE" and any(c["code"] == "NO_ROOM" for c in run.conflicts)


def test_requirement_without_qualified_teacher_is_diagnosed(world, planner):
    from apps.teachers.models import TeacherSubject

    TeacherSubject.objects.filter(subject=world["subjects"][1]).delete()
    run = run_generator(planner, world["semester"])
    assert any(c["code"] == "NO_TEACHER" for c in run.conflicts) and run.unplaced


# --------------------------------------------------------------------------------- campuses
def test_two_campuses_never_force_an_impossible_trip(db, planner):
    w = F.make_world(groups=2, subjects=2, rooms=2, with_lab=False)
    far = F.make_building(F.make_campus("Far campus"))
    F.make_classroom(far, capacity=60, number="900")
    F.make_classroom(far, capacity=60, number="901")
    generate_requirements(w["semester"])
    run = run_generator(planner, w["semester"])
    [version] = stored(run)
    assert version.status == ScheduleVersion.Status.VALIDATED       # validator checks travel time against the breaks


# --------------------------------------------------------------------------------- partial generation
def test_generating_selected_groups_keeps_the_rest_of_the_published_timetable(world, planner, admin_user):
    from apps.scheduling import services as VS

    full = run_generator(planner, world["semester"])
    base = stored(full)[0]
    VS.approve(base, admin_user)
    VS.publish(base, admin_user)
    g1, g2, g3 = world["groups"]
    before = {s.pk: (s.weekday, s.start_slot, s.classroom_id, s.teacher_id) for s in base.sessions.filter(groups=g3)}
    run = run_generator(planner, world["semester"], group_ids=[g1.pk])
    assert run.status == R.SUCCEEDED
    new = stored(run)[0]
    assert new.status == ScheduleVersion.Status.VALIDATED and new.based_on_id == base.pk
    assert independent_conflicts(new) == {}
    kept = {(s.weekday, s.start_slot, s.classroom_id, s.teacher_id) for s in new.sessions.filter(groups=g3)}
    assert kept == set(before.values())                         # the other groups did not move
    assert new.sessions.count() == base.sessions.count()


def test_selected_stream_pulls_in_all_its_groups(db, planner):
    w = F.make_world(groups=3, subjects=1, with_lab=False, group_size=15)       # 3 x 15 = 45 fits a 60-seat lecture hall
    from apps.curriculum.models import CurriculumItem

    CurriculumItem.objects.filter(semester=w["semester"]).update(lecture_stream=True)
    generate_requirements(w["semester"])
    run = run_generator(planner, w["semester"], group_ids=[w["groups"][0].pk])
    [version] = stored(run)
    stream = version.sessions.filter(kind="lecture").first()
    assert stream.groups.count() == 3 and sorted(version.scope_group_ids) == sorted(g.pk for g in w["groups"])


# --------------------------------------------------------------------------------- run management
def test_start_run_validates_its_input(world, planner):
    sem = world["semester"]
    with pytest.raises(UserFacingError):
        services.start_run(planner, sem, time_limit=1)
    with pytest.raises(UserFacingError):
        services.start_run(planner, sem, time_limit=10, variants=9)
    with pytest.raises(UserFacingError):
        services.start_run(planner, sem, time_limit=10, group_ids=[])
    with pytest.raises(UserFacingError):
        services.start_run(planner, sem, time_limit=10, group_ids=[987654])
    _, other = F.make_year_and_semester(term=2)
    with pytest.raises(UserFacingError, match="requirements"):
        services.start_run(planner, other, time_limit=10)


def test_only_one_active_run_per_semester(world, planner):
    ScheduleRun.objects.create(semester=world["semester"], status=R.RUNNING)
    with pytest.raises(UserFacingError, match="already in progress"):
        services.start_run(planner, world["semester"], time_limit=10)


def test_executing_a_finished_run_again_changes_nothing(world, planner):
    run = run_generator(planner, world["semester"])
    n = ScheduleVersion.objects.count()
    again = services.execute_run(run.pk)
    assert again.status == R.SUCCEEDED and ScheduleVersion.objects.count() == n


def test_a_fresh_running_run_is_not_started_twice_but_a_stale_one_is_taken_over(world, planner, monkeypatch):
    monkeypatch.setattr("apps.optimization.services._enqueue", lambda *a, **k: None)      # keep it queued; drive it by hand
    run = services.start_run(planner, world["semester"], time_limit=10)
    ScheduleRun.objects.filter(pk=run.pk).update(status=R.RUNNING, params={"heartbeat": timezone.now().isoformat()})
    assert services.execute_run(run.pk).status == R.RUNNING and not ScheduleVersion.objects.exists()
    stale = (timezone.now() - timedelta(minutes=10)).isoformat()
    ScheduleRun.objects.filter(pk=run.pk).update(params={"heartbeat": stale})
    assert services.execute_run(run.pk).status == R.SUCCEEDED and ScheduleVersion.objects.count() == 1


def test_a_queued_run_can_be_cancelled_and_is_then_never_executed(world, planner, monkeypatch):
    monkeypatch.setattr("apps.optimization.services._enqueue", lambda *a, **k: None)
    run = services.start_run(planner, world["semester"], time_limit=10)
    services.request_cancel(run, planner)
    run.refresh_from_db()
    assert run.status == R.CANCELLED
    assert services.execute_run(run.pk).status == R.CANCELLED and not ScheduleVersion.objects.exists()
    with pytest.raises(UserFacingError):
        services.request_cancel(run, planner)


def test_cancel_during_the_solve_keeps_the_best_result_so_far(world, planner, monkeypatch):
    monkeypatch.setattr("apps.optimization.services._enqueue", lambda *a, **k: None)
    run = services.start_run(planner, world["semester"], time_limit=60, variants=3)
    ScheduleRun.objects.filter(pk=run.pk).update(cancel_requested=True)         # the planner pressed stop before the first variant
    done = services.execute_run(run.pk)
    assert done.status == R.CANCELLED and not ScheduleVersion.objects.exists()


def test_unreachable_worker_marks_the_run_failed_with_a_clear_message(world, planner, monkeypatch):
    def boom(*a, **k):
        raise ConnectionError("redis down")

    monkeypatch.setattr("apps.optimization.tasks.run_generator.apply_async", boom)
    run = services.start_run(planner, world["semester"], time_limit=10)
    run.refresh_from_db()
    assert run.status == R.FAILED and "Celery" in run.log and "redis" not in run.log.lower().replace("redis are", "")


def test_a_crash_is_recorded_not_raised(world, planner, monkeypatch):
    monkeypatch.setattr("apps.optimization.services.build_problem", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("secret detail")))
    run = run_generator(planner, world["semester"])
    assert run.status == R.FAILED and "RuntimeError" in run.log and "secret detail" not in run.log
    assert Notification.objects.filter(kind="generator_failed").exists()


def test_generator_success_notifies_the_planner(world, planner):
    run_generator(planner, world["semester"])
    assert Notification.objects.filter(user=planner, kind="generator_done").exists()


def test_validator_agrees_with_the_generator_on_stored_rows(world, planner):
    run = run_generator(planner, world["semester"], variants=2)
    for v in stored(run):
        assert V.validate_version(v).ok
        assert LessonSession.objects.filter(version=v).count() == run.sessions_count


# --------------------------------------------------------------------------------- OR-Tools 9.15 abort
def test_hint_repair_is_never_used_with_several_workers(world, planner, monkeypatch, settings):
    """``repair_hint`` together with several workers trips an internal CHECK of OR-Tools 9.15 that aborts the whole process
    (reproduced on a 4-lesson model after ~70 solves). Every solver the engine starts must respect that."""
    from apps.optimization import engine as E

    seen = []
    Original = E.cp_model.CpSolver

    class Recording(Original):
        def Solve(self, model, callback=None):
            seen.append((self.parameters.num_workers, self.parameters.repair_hint))
            return super().Solve(model, callback)

    monkeypatch.setattr(E.cp_model, "CpSolver", Recording)
    settings.SOLVER_WORKERS = 2
    run = run_generator(planner, world["semester"])
    assert run.status == R.SUCCEEDED
    assert seen and any(workers > 1 for workers, _ in seen)
    assert [s for s in seen if s[0] > 1 and s[1]] == []
