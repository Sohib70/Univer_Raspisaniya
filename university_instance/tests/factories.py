"""Small, dependency-free builders for test data. Every helper returns a saved model instance.

Use ``make_world()`` for a complete, schedulable university; use the single builders for focused tests.
"""
import itertools
from datetime import date, time

from django.contrib.auth import get_user_model

from apps.academic_years.models import AcademicYear, Semester, TimeSlot
from apps.buildings.models import Building, Campus
from apps.classrooms.models import Classroom, RoomType
from apps.core.models import InstanceSettings, UniversityProfile
from apps.curriculum.models import CurriculumItem
from apps.departments.models import Department, Program
from apps.faculties.models import Faculty
from apps.groups.models import Group
from apps.students.models import Student
from apps.subjects.models import Subject
from apps.teachers.models import Teacher, TeacherSubject

_n = itertools.count(1)
PASSWORD = "Test-Pass-12345"


def nxt():
    return next(_n)


def make_profile():
    return UniversityProfile.objects.get_or_create(slug="test-uni", defaults={"name": "Test University"})[0]


def make_user(role="student", username=None, **kw):
    U = get_user_model()
    username = username or f"{role}{nxt()}@test.uz"
    u = U(username=username, email=kw.pop("email", username), role=role, **kw)
    u.set_password(PASSWORD)
    u.save()
    return u


def make_faculty(name=None, **kw):
    i = nxt()
    return Faculty.objects.create(name=name or f"Faculty {i}", code=kw.pop("code", f"F{i}"), **kw)


def make_department(faculty=None, name=None, **kw):
    i = nxt()
    return Department.objects.create(faculty=faculty or make_faculty(), name=name or f"Department {i}", code=kw.pop("code", f"D{i}"), **kw)


def make_program(department=None, **kw):
    i = nxt()
    return Program.objects.create(department=department or make_department(), name=kw.pop("name", f"Program {i}"),
                                  code=kw.pop("code", f"P{i}"), **kw)


def make_group(program=None, name=None, size=25, course=1, **kw):
    program = program or make_program()
    i = nxt()
    return Group.objects.create(name=name or f"G-{i}", faculty_id=program.department.faculty_id, program=program,
                                course=course, student_count=size, **kw)


def make_student(group=None, user=None, **kw):
    group = group or make_group()
    i = nxt()
    return Student.objects.create(student_id=kw.pop("student_id", f"S{i:06d}"), full_name=kw.pop("full_name", f"Student {i}"),
                                  group=group, faculty_id=group.faculty_id, program=group.program, course=group.course,
                                  user=user, **kw)


def make_subject(name=None, *, lecture=0, practice=0, lab=0, department=None, pairs=1, **kw):
    i = nxt()
    return Subject.objects.create(name=name or f"Subject {i}", code=kw.pop("code", f"SUB{i}"), department=department,
                                  lecture_hours=lecture, practice_hours=practice, lab_hours=lab, lesson_pairs=pairs, **kw)


def make_teacher(department=None, name=None, subjects=(), *, lecture=True, practice=True, lab=False, **kw):
    i = nxt()
    t = Teacher.objects.create(department=department or make_department(), full_name=name or f"Teacher {i}", **kw)
    for s in subjects:
        TeacherSubject.objects.create(teacher=t, subject=s, can_lecture=lecture, can_practice=practice, can_lab=lab)
    return t


def make_room_type(name="Lecture hall", is_lab=False):
    return RoomType.objects.get_or_create(name=name, defaults={"is_lab": is_lab})[0]


def make_campus(name=None):
    return Campus.objects.create(name=name or f"Campus {nxt()}")


def make_building(campus=None, code=None, **kw):
    i = nxt()
    return Building.objects.create(campus=campus or make_campus(), name=kw.pop("name", f"Building {i}"), code=code or f"B{i}", **kw)


def make_classroom(building=None, capacity=40, room_type=None, number=None, **kw):
    return Classroom.objects.create(building=building or make_building(), number=number or str(100 + nxt()), capacity=capacity,
                                    room_type=room_type or make_room_type(), **kw)


def make_year_and_semester(term=1):
    year, _ = AcademicYear.objects.get_or_create(name="2026-2027", defaults={
        "start_date": date(2026, 9, 1), "end_date": date(2027, 6, 30), "is_current": True})
    sem, _ = Semester.objects.get_or_create(academic_year=year, term=term, defaults={
        "start_date": date(2026, 9, 1) if term == 1 else date(2027, 2, 1),
        "end_date": date(2026, 12, 31) if term == 1 else date(2027, 6, 1), "is_current": term == 1})
    return year, sem


def make_timeslots(count=6, first=time(8, 30), minutes=80, brk=10):
    """Creates the lesson grid (also what ``InstanceSettings`` describes)."""
    from datetime import datetime, timedelta

    InstanceSettings.load()
    TimeSlot.objects.all().delete()
    cur = datetime.combine(date(2000, 1, 1), first)
    out = []
    for n in range(1, count + 1):
        end = cur + timedelta(minutes=minutes)
        out.append(TimeSlot.objects.create(number=n, start_time=cur.time(), end_time=end.time()))
        cur = end + timedelta(minutes=brk)
    return out


def make_curriculum_item(semester, program, subject, *, course=1, lectures=0, practices=0, labs=0,
                         lecture_block=1, practice_block=1, lab_block=1, stream=False, **kw):
    return CurriculumItem.objects.create(
        semester=semester, program=program, course=course, subject=subject,
        lectures_per_week=lectures, practices_per_week=practices, labs_per_week=labs,
        lecture_block=lecture_block, practice_block=practice_block, lab_block=lab_block, lecture_stream=stream, **kw)


def make_world(groups=3, subjects=3, teachers_per_subject=2, rooms=4, group_size=25, with_lab=True):
    """A small but complete university that the generator can schedule.

    Returns a dict with: faculty, department, program, groups, subjects, teachers, rooms, lab_rooms, year, semester.
    Every subject has 1 lecture + 1 practice per week (+ 1 lab for the first subject when ``with_lab``).
    """
    make_profile()
    InstanceSettings.load()
    make_timeslots()
    year, sem = make_year_and_semester()
    fac = make_faculty()
    dep = make_department(fac)
    prog = make_program(dep)
    grp = [make_group(prog, size=group_size) for _ in range(groups)]
    campus = make_campus()
    bld = make_building(campus)
    lecture_type = make_room_type("Lecture hall")
    lab_type = make_room_type("Computer lab", is_lab=True)
    room_list = [make_classroom(bld, capacity=60, room_type=lecture_type) for _ in range(rooms)]
    lab_list = [make_classroom(bld, capacity=30, room_type=lab_type) for _ in range(2)] if with_lab else []
    subs, teachers = [], []
    for k in range(subjects):
        s = make_subject(department=dep, lecture=16, practice=16, lab=16 if (with_lab and k == 0) else 0)
        subs.append(s)
        for _ in range(teachers_per_subject):
            teachers.append(make_teacher(dep, subjects=[s], lab=with_lab and k == 0))
        make_curriculum_item(sem, prog, s, lectures=1, practices=1, labs=1 if (with_lab and k == 0) else 0)
    return {"faculty": fac, "department": dep, "program": prog, "groups": grp, "subjects": subs, "teachers": teachers,
            "rooms": room_list, "lab_rooms": lab_list, "year": year, "semester": sem, "building": bld, "campus": campus}
