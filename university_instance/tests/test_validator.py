"""Unit tests of the independent validator: pure python, one test per hard rule (a violating and a clean case)."""
from datetime import time
from types import SimpleNamespace

import pytest

from apps.scheduling import validator as V
from apps.scheduling.grid import GridInfo, derive_slots


def make_grid(days=(0, 1, 2, 3, 4), slots=6, long_after=3):
    cfg = SimpleNamespace(lesson_start_time=time(8, 30), lesson_duration_minutes=80, break_minutes=10, slots_per_day=slots,
                          long_break_after_slot=long_after, long_break_minutes=40)
    starts, ends = derive_slots(cfg)
    nums = tuple(sorted(starts))
    mins = lambda t: t.hour * 60 + t.minute  # noqa: E731
    return GridInfo(days=tuple(days), slots=nums, starts=starts, ends=ends,
                    breaks={n: mins(starts[n + 1]) - mins(ends[n]) for n in nums[:-1]})


def make_ctx(**over):
    qual = frozenset({(1, "lecture"), (1, "practice"), (1, "lab"), (2, "lecture"), (2, "practice")})
    base = dict(
        grid=make_grid(),
        teachers={10: V.VTeacher(10, "Ali", weekly_load=18, max_daily=4, days=frozenset(range(5)), qualified=qual),
                  11: V.VTeacher(11, "Vali", weekly_load=18, max_daily=4, days=frozenset(range(5)), qualified=qual)},
        rooms={20: V.VRoom(20, "A-1", 40, False, 1, building_id=1), 21: V.VRoom(21, "A-2", 40, False, 1, building_id=1),
               22: V.VRoom(22, "LAB-1", 30, True, 2, building_id=1), 23: V.VRoom(23, "B-1", 40, False, 1, building_id=2)},
        groups={30: V.VGroup(30, "G1", 25, frozenset(range(5))), 31: V.VGroup(31, "G2", 25, frozenset(range(5)))},
        subjects={1: V.VSubject(1, "MATH", "Maths", {}), 2: V.VSubject(2, "PHYS", "Physics", {})},
        requirements={}, building_campus={1: 1, 2: 2})
    base.update(over)
    return V.VContext(**base)


def S(id=1, *, subject=1, kind="lecture", teacher=10, room=20, groups=(30,), day=0, start=1, span=1, req=None):
    return V.VSession(id, req, subject, kind, teacher, room, tuple(groups), day, start, span)


def codes(report):
    return {e["code"] for e in report.errors}


def test_clean_timetable_is_valid_and_has_metrics():
    r = V.check(make_ctx(), [S(1), S(2, day=1, start=2, groups=(31,), teacher=11, room=21)])
    assert r.ok and r.errors == []
    assert r.metrics["sessions"] == 2 and r.metrics["lessons"] == 2


def test_rule1_teacher_in_two_lessons_at_once():
    r = V.check(make_ctx(), [S(1), S(2, groups=(31,), room=21)])
    assert codes(r) == {"TEACHER_CLASH"}
    assert r.errors[0]["sessions"] == [1, 2]


def test_rule2_and_10_group_in_two_lessons_at_once():
    r = V.check(make_ctx(), [S(1), S(2, teacher=11, room=21)])
    assert codes(r) == {"GROUP_CLASH"}


def test_overlap_of_a_double_block_and_a_single_lesson_is_a_clash():
    r = V.check(make_ctx(), [S(1, start=1, span=2), S(2, start=2, teacher=11, room=21)])
    assert "GROUP_CLASH" in codes(r)


def test_rule3_room_used_twice():
    r = V.check(make_ctx(), [S(1), S(2, groups=(31,), teacher=11)])
    assert codes(r) == {"ROOM_CLASH"}


def test_rule4_room_capacity():
    ctx = make_ctx(groups={30: V.VGroup(30, "G1", 45, frozenset(range(5)))})
    assert codes(V.check(ctx, [S(1)])) == {"ROOM_CAPACITY"}
    assert V.check(make_ctx(), [S(1)]).ok


def test_rule4_capacity_adds_up_all_groups_of_a_stream():
    r = V.check(make_ctx(), [S(1, groups=(30, 31))])          # 25 + 25 = 50 > 40
    assert codes(r) == {"ROOM_CAPACITY"}


def test_rule5_teacher_qualification():
    r = V.check(make_ctx(), [S(1, subject=2, kind="lab")])
    assert "TEACHER_NOT_QUALIFIED" in codes(r)
    assert V.check(make_ctx(), [S(1, subject=2, kind="lecture")]).ok


def test_rule6_lab_needs_a_laboratory_room_and_lectures_may_not_use_one():
    assert codes(V.check(make_ctx(), [S(1, kind="lab", room=20)])) == {"ROOM_TYPE"}
    assert V.check(make_ctx(), [S(1, kind="lab", room=22)]).ok
    assert codes(V.check(make_ctx(), [S(1, kind="lecture", room=22)])) == {"ROOM_TYPE"}


def test_rule6_subject_room_type_overrides_the_default():
    ctx = make_ctx(subjects={1: V.VSubject(1, "MATH", "Maths", {"lecture": 2})})
    assert codes(V.check(ctx, [S(1, room=20)])) == {"ROOM_TYPE"}      # room 20 has type 1, subject wants type 2
    assert V.check(ctx, [S(1, room=22)]).ok


def test_rule7_duration_must_match_the_requirement():
    req = V.VReq(5, "MATH lecture", 1, "lecture", (30,), sessions=1, block=2)
    r = V.check(make_ctx(requirements={5: req}), [S(1, span=1, req=5)])
    assert "BLOCK_INVALID" in codes(r)
    assert V.check(make_ctx(requirements={5: req}), [S(1, span=2, req=5)]).ok


def test_rule7_a_block_may_not_straddle_the_long_break():
    assert "BLOCK_INVALID" in codes(V.check(make_ctx(), [S(1, start=3, span=2)]))     # long break after lesson 3
    assert V.check(make_ctx(), [S(1, start=2, span=2)]).ok


def test_lesson_outside_the_grid():
    assert "SLOT_INVALID" in codes(V.check(make_ctx(), [S(1, start=6, span=2)]))
    assert "SLOT_INVALID" in codes(V.check(make_ctx(), [S(1, day=6)]))


def test_rule8_teacher_availability_days_hours_and_busy_slots():
    t = V.VTeacher(10, "Ali", 18, 4, days=frozenset({0, 1}), from_slot=2, to_slot=4, unavailable=frozenset({(0, 3)}),
                   qualified=frozenset({(1, "lecture")}))
    ctx = make_ctx(teachers={10: t})
    assert "TEACHER_UNAVAILABLE" in codes(V.check(ctx, [S(1, day=2, start=2)]))      # day off
    assert "TEACHER_UNAVAILABLE" in codes(V.check(ctx, [S(1, day=0, start=1)]))      # before working hours
    assert "TEACHER_UNAVAILABLE" in codes(V.check(ctx, [S(1, day=0, start=5)]))      # after working hours
    assert "TEACHER_UNAVAILABLE" in codes(V.check(ctx, [S(1, day=0, start=3)]))      # busy slot
    assert V.check(ctx, [S(1, day=0, start=2)]).ok


def test_rule9_weekly_and_daily_limits():
    ctx = make_ctx(teachers={10: V.VTeacher(10, "Ali", 3, 2, days=frozenset(range(5)), qualified=frozenset({(1, "lecture")}))})
    daily = [S(i, start=i, groups=(30 + i % 2,), room=20 + i % 2) for i in (1, 2, 3)]    # 3 lessons on one day, limit 2
    assert "TEACHER_DAILY_LOAD" in codes(V.check(ctx, daily))
    weekly = [S(i, day=i % 4, start=1, groups=(30,), room=20) for i in range(1, 5)]      # 4 lessons, weekly limit 3
    assert "TEACHER_WEEKLY_LOAD" in codes(V.check(ctx, weekly))


def test_group_daily_limit_and_study_days():
    ctx = make_ctx(max_group_daily=2, groups={30: V.VGroup(30, "G1", 25, frozenset({0, 1}))})
    sessions = [S(1, start=1), S(2, start=2, teacher=11, room=21), S(3, start=4, teacher=10, room=20)]
    assert "GROUP_DAILY_LOAD" in codes(V.check(ctx, sessions))
    assert "GROUP_DAY_OFF" in codes(V.check(ctx, [S(1, day=3)]))


def test_rule11_changing_building_needs_time():
    # A-1 (building 1) -> B-1 (building 2, other campus: 30 min) with only a 10 minute break -> impossible
    tight = V.check(make_ctx(), [S(1, start=1, room=20), S(2, start=2, room=23, teacher=11)])
    assert codes(tight) == {"TRANSFER_TIME"}
    # across the long break (40 min) it works
    assert V.check(make_ctx(), [S(1, start=3, room=20), S(2, start=4, room=23, teacher=11)]).ok
    # same building: no travel time
    assert V.check(make_ctx(), [S(1, start=1, room=20), S(2, start=2, room=21, teacher=11)]).ok


def test_rule11_explicit_transfer_time_wins_over_defaults():
    ctx = make_ctx(transfers={frozenset({1, 2}): 5})
    assert V.check(ctx, [S(1, start=1, room=20), S(2, start=2, room=23, teacher=11)]).ok


def test_rule12_required_lessons_missing_and_extra():
    req = V.VReq(5, "MATH lecture", 1, "lecture", (30,), sessions=2, block=1)
    ctx = make_ctx(requirements={5: req})
    assert codes(V.check(ctx, [S(1, req=5)])) == {"SESSIONS_MISSING"}
    assert codes(V.check(ctx, [])) == {"SESSIONS_MISSING"}
    assert V.check(ctx, [S(1, req=5), S(2, day=1, req=5)]).ok
    assert "SESSIONS_EXTRA" in codes(V.check(ctx, [S(1, req=5), S(2, day=1, req=5), S(3, day=2, req=5)]))


def test_locked_teacher_must_teach():
    req = V.VReq(5, "MATH lecture", 1, "lecture", (30,), sessions=1, block=1, locked_teacher_id=10)
    assert codes(V.check(make_ctx(requirements={5: req}), [S(1, teacher=11, req=5)])) == {"TEACHER_LOCKED_MISMATCH"}


def test_lesson_for_other_groups_than_the_requirement():
    req = V.VReq(5, "MATH lecture", 1, "lecture", (30,), sessions=1, block=1)
    assert "GROUP_MISMATCH" in codes(V.check(make_ctx(requirements={5: req}), [S(1, groups=(31,), req=5)]))


def test_parallel_limit_nine_groups_are_not_all_scheduled_at_once():
    groups = {100 + i: V.VGroup(100 + i, f"G{i}", 20, frozenset(range(5))) for i in range(9)}
    rooms = {200 + i: V.VRoom(200 + i, f"R{i}", 40, False, 1, 1) for i in range(9)}
    teachers = {300 + i: V.VTeacher(300 + i, f"T{i}", 18, 4, frozenset(range(5)), qualified=frozenset({(1, "practice")})) for i in range(9)}
    reqs = {i: V.VReq(i, f"MATH practice G{i}", 1, "practice", (100 + i,), 1, 1) for i in range(9)}
    ctx = make_ctx(groups=groups, rooms=rooms, teachers=teachers, requirements=reqs, parallel_ratio=0.5)
    all_at_once = [S(i, kind="practice", groups=(100 + i,), room=200 + i, teacher=300 + i, req=i) for i in range(9)]
    assert "PARALLEL_LIMIT" in codes(V.check(ctx, all_at_once))
    spread = [S(i, kind="practice", groups=(100 + i,), room=200 + i, teacher=300 + i, req=i, day=i % 5, start=1 + i // 5) for i in range(9)]
    assert "PARALLEL_LIMIT" not in codes(V.check(ctx, spread))      # at most 2 per cell, cap is ceil(0.5 * 9) = 5


def test_streams_are_exempt_from_the_parallel_limit():
    req = V.VReq(5, "MATH lecture", 1, "lecture", (30, 31), 1, 1)
    ctx = make_ctx(requirements={5: req}, rooms={20: V.VRoom(20, "A-1", 100, False, 1, 1)})
    assert V.check(ctx, [S(1, groups=(30, 31), req=5)]).ok


def test_warnings_do_not_block():
    req = V.VReq(5, "MATH lecture", 1, "lecture", (30,), sessions=2, block=1)
    r = V.check(make_ctx(requirements={5: req}), [S(1, start=1, req=5), S(2, start=3, req=5)])
    assert r.ok and {w["code"] for w in r.warnings} == {"REQ_SAME_DAY"}


def test_metrics_count_gaps():
    r = V.check(make_ctx(), [S(1, start=1), S(2, start=4, teacher=11, room=21)])
    assert r.metrics["group_gaps"] == 2 and r.metrics["teacher_gaps"] == 0


def test_signature_ignores_the_session_list_of_missing_lessons():
    a = {"code": "SESSIONS_MISSING", "sessions": [1], "key": "5"}
    b = {"code": "SESSIONS_MISSING", "sessions": [1, 2], "key": "5"}
    assert V.signature(a) == V.signature(b)
    assert V.signature({"code": "GROUP_CLASH", "sessions": [1, 2], "key": "1"}) != V.signature({"code": "GROUP_CLASH", "sessions": [1, 3], "key": "1"})
