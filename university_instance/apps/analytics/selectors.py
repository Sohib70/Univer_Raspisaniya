"""Numbers for the dashboard. Everything is scoped: a Dean sees the figures of their own faculty only."""
from django.db.models import Count, Q, Sum

from apps.accounts import scope as S
from apps.core import scoping


def overview(user):
    from apps.classrooms.models import Classroom
    from apps.faculties.models import Faculty
    from apps.groups.models import Group
    from apps.students.models import Student
    from apps.subjects.models import Subject
    from apps.teachers.models import Teacher

    teachers = scoping.scoped(user, Teacher.objects.filter(is_active=True))
    groups = scoping.scoped(user, Group.objects.filter(is_active=True))
    students = scoping.scoped(user, Student.objects.filter(status="active"))
    faculties = scoping.scoped(user, Faculty.objects.filter(is_active=True))
    return {
        "teachers": teachers.count(), "groups": groups.count(), "students": students.count(), "faculties": faculties.count(),
        "classrooms": Classroom.objects.filter(status="active").count(), "subjects": Subject.objects.filter(is_active=True).count(),
    }


def students_by_faculty(user):
    from apps.faculties.models import Faculty

    qs = scoping.scoped(user, Faculty.objects.filter(is_active=True)).annotate(
        n=Count("students", filter=Q(students__status="active"))).order_by("-n", "name")[:12]
    return [{"label": f.code, "full": f.name, "value": f.n} for f in qs]


def seats_by_room_type():
    from apps.classrooms.models import RoomType

    qs = RoomType.objects.annotate(rooms=Count("classrooms", filter=Q(classrooms__status="active")),
                                   seats=Sum("classrooms__capacity", filter=Q(classrooms__status="active"))).order_by("name")
    return [{"label": t.name, "rooms": t.rooms, "seats": t.seats or 0} for t in qs if t.rooms]


def teacher_load(user, limit=10):
    """Lessons per week promised by locked workloads vs. each teacher's weekly limit (busiest first)."""
    from apps.teachers.models import Teacher
    from apps.workloads.models import Workload

    teachers = list(scoping.scoped(user, Teacher.objects.filter(is_active=True)))
    load = {}
    for w in Workload.objects.filter(teacher__in=teachers).select_related("requirement"):
        load[w.teacher_id] = load.get(w.teacher_id, 0) + w.requirement.lessons_per_week
    rows = [{"label": t.full_name, "load": load.get(t.pk, 0), "limit": t.weekly_load} for t in teachers if load.get(t.pk)]
    return sorted(rows, key=lambda r: -r["load"] / max(r["limit"], 1))[:limit]


def timetable_status(user):
    """Latest version of the current semester (what the dashboard headline shows) and the last generator run."""
    from apps.academic_years.models import Semester
    from apps.optimization.models import ScheduleRun
    from apps.scheduling.models import ScheduleVersion

    sem = Semester.objects.filter(is_current=True).select_related("academic_year").first()
    version = (ScheduleVersion.objects.filter(schedule__semester=sem).exclude(status="ARCHIVED").order_by("-number").first() if sem else None)
    published = (ScheduleVersion.objects.filter(schedule__semester=sem, status="PUBLISHED").first() if sem else None)
    run = ScheduleRun.objects.filter(semester=sem).first() if sem else None
    return {"semester": sem, "version": version, "published": published, "run": run}
