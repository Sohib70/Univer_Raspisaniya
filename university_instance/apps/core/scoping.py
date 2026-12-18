"""Row-level scope per model: Dean -> own faculty, Department Head -> own department, Student/Teacher -> own record.
Used by CRUD lists, forms (choice fields) and selectors so a scoped user can neither see nor pick foreign rows."""
from apps.accounts import scope as S


def _by(user, qs, all_=None, faculty=None, department=None, own=None):
    k = S.kind(user)
    if k == "all":
        return qs
    if k == "faculty" and faculty:
        fid = S.faculty_id(user)
        return qs.filter(**{faculty: fid}) if fid else qs.none()
    if k == "department" and department:
        return qs.filter(**{department: user.department_id}) if user.department_id else qs.none()
    if k == "self" and own:
        return own(user, qs)
    return qs.none()


def faculties(user, qs):
    k = S.kind(user)
    if k in ("faculty", "department"):
        fid = S.faculty_id(user)
        return qs.filter(pk=fid) if fid else qs.none()
    return qs if k == "all" else qs.none()


def departments(user, qs):
    return _by(user, qs, faculty="faculty_id", department="pk")


def programs(user, qs):
    return _by(user, qs, faculty="department__faculty_id", department="department_id")


def teachers(user, qs):
    return _by(user, qs, faculty="department__faculty_id", department="department_id", own=lambda u, q: q.filter(user=u))


def groups(user, qs):
    return _by(user, qs, faculty="faculty_id", department="program__department_id",
               own=lambda u, q: q.filter(pk=u.student_profile.group_id) if hasattr(u, "student_profile") and u.student_profile.group_id else q.none())


def students(user, qs):
    return _by(user, qs, faculty="faculty_id", department="program__department_id",
               own=lambda u, q: q.filter(user=u))


def curriculum(user, qs):
    return _by(user, qs, faculty="program__department__faculty_id", department="program__department_id")


def registry():
    from apps.curriculum.models import CurriculumItem
    from apps.departments.models import Department, Program
    from apps.faculties.models import Faculty
    from apps.groups.models import Group
    from apps.students.models import Student
    from apps.teachers.models import Teacher

    return {Faculty: faculties, Department: departments, Program: programs, Teacher: teachers, Group: groups,
            Student: students, CurriculumItem: curriculum}


def scoped(user, qs):
    fn = registry().get(qs.model)
    return fn(user, qs) if fn else qs
