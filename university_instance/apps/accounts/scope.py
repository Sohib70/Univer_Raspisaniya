"""Data scope of a user. Dean -> own faculty, Department Head -> own department, others by role.
Selectors in every app call these helpers; a dean without a faculty assigned sees nothing (safe default)."""
from .models import User

R = User.Role
GLOBAL_ROLES = {R.UNIVERSITY_ADMIN, R.RECTOR, R.PRO_RECTOR, R.STUDY_DEPARTMENT, R.SUPPORT}


def kind(user):
    if not user.is_authenticated:
        return "none"
    if user.is_superuser or user.role in GLOBAL_ROLES:
        return "all"
    return {R.DEAN: "faculty", R.DEPARTMENT_HEAD: "department", R.TEACHER: "self", R.STUDENT: "self"}.get(user.role, "none")


def faculty_id(user):
    if user.role == R.DEPARTMENT_HEAD and user.department_id:
        return user.department.faculty_id
    return user.faculty_id
