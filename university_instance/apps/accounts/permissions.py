"""Permission registry + default role matrix. The live matrix is the RolePermission table."""
from django.db import transaction
from django.utils.translation import gettext_lazy

PERMISSIONS = {
    gettext_lazy("Directory"): [("directory.view", gettext_lazy("View the academic directory"))],
    gettext_lazy("Structure"): [("faculty.manage", gettext_lazy("Manage faculties")), ("department.manage", gettext_lazy("Manage departments & programs")),
                  ("building.manage", gettext_lazy("Manage campuses & buildings")), ("classroom.manage", gettext_lazy("Manage classrooms"))],
    gettext_lazy("People"): [("teacher.manage", gettext_lazy("Manage teachers")), ("student.manage", gettext_lazy("Manage students")),
               ("group.manage", gettext_lazy("Manage groups")), ("user.manage", gettext_lazy("Manage user accounts"))],
    gettext_lazy("Academics"): [("subject.manage", gettext_lazy("Manage subjects")), ("curriculum.manage", gettext_lazy("Manage curricula")),
                  ("workload.manage", gettext_lazy("Manage teaching workloads")), ("settings.manage", gettext_lazy("University settings & academic calendar"))],
    gettext_lazy("Data"): [("import.run", gettext_lazy("Import data from Excel"))],
    gettext_lazy("Timetable"): [("schedule.generate", gettext_lazy("Run the automatic generator")), ("schedule.edit", gettext_lazy("Edit schedules manually")),
                  ("schedule.approve", gettext_lazy("Approve schedules")), ("schedule.publish", gettext_lazy("Publish schedules")),
                  ("schedule.view_all", gettext_lazy("View all schedules (within own scope)")), ("schedule.view_own", gettext_lazy("View own schedule"))],
    gettext_lazy("Insight"): [("analytics.view", gettext_lazy("View analytics")), ("audit.view", gettext_lazy("View audit logs"))],
    gettext_lazy("Security"): [("permission.manage", gettext_lazy("Edit the role permission matrix")),
                 ("support.manage", gettext_lazy("Allow platform support to look at this university (time-limited, read-only, audited)"))],
}
ALL_CODES = {code for items in PERMISSIONS.values() for code, _ in items}
LABELS = {code: label for items in PERMISSIONS.values() for code, label in items}

_ACADEMIC_STAFF = {"directory.view", "building.manage", "classroom.manage", "subject.manage", "curriculum.manage",
                   "workload.manage", "group.manage", "teacher.manage", "student.manage", "department.manage", "settings.manage",
                   "import.run", "schedule.generate", "schedule.edit", "schedule.approve", "schedule.publish",
                   "schedule.view_all", "analytics.view"}
ROLE_DEFAULTS = {
    "university_admin": set(ALL_CODES),
    "rector": {"directory.view", "schedule.view_all", "schedule.approve", "analytics.view", "audit.view"},
    "pro_rector": {"directory.view", "schedule.view_all", "schedule.approve", "analytics.view"},
    "study_department": _ACADEMIC_STAFF,
    "dean": {"directory.view", "department.manage", "teacher.manage", "group.manage", "student.manage", "curriculum.manage",
             "workload.manage", "schedule.view_all", "analytics.view"},
    "department_head": {"directory.view", "teacher.manage", "workload.manage", "schedule.view_all"},
    "teacher": {"schedule.view_own"},
    "student": {"schedule.view_own"},
}
PROTECTED = {("university_admin", "permission.manage"), ("university_admin", "user.manage"), ("university_admin", "support.manage")}  # cannot lock the admin out
# A platform support engineer can LOOK, never change anything. Fixed in code on purpose: the matrix the administrator edits cannot widen it,
# and (see ``SupportSessionMiddleware``) every unsafe HTTP method is refused for them regardless of permissions.
SUPPORT_PERMISSIONS = frozenset({"directory.view", "schedule.view_all", "analytics.view", "audit.view"})


def role_permissions(role):
    from .models import RolePermission

    return set(RolePermission.objects.filter(role=role).values_list("codename", flat=True))


def user_permissions(user):
    """Permission set of a user, cached on the instance for the duration of the request."""
    if not getattr(user, "is_authenticated", False) or not user.is_active:
        return set()
    if user.is_superuser:
        return set(ALL_CODES)
    if user.role == "support":
        return set(SUPPORT_PERMISSIONS)
    cached = getattr(user, "_perm_cache", None)
    if cached is None:
        cached = user._perm_cache = role_permissions(user.role)
    return cached


def has_perm(user, code):
    return code in user_permissions(user)


@transaction.atomic
def seed_role_permissions(force=False):
    """Create the default matrix for every role that has no rows yet (admin customisations are never overwritten)."""
    from .models import RolePermission

    for role, codes in ROLE_DEFAULTS.items():
        if force or not RolePermission.objects.filter(role=role).exists():
            RolePermission.objects.filter(role=role).delete()
            RolePermission.objects.bulk_create([RolePermission(role=role, codename=c) for c in sorted(codes)])


@transaction.atomic
def save_matrix(matrix):
    """matrix: {role: set(codenames)}. Unknown codes are dropped, protected admin rights are forced on."""
    from .models import RolePermission

    for role, codes in matrix.items():
        codes = {c for c in codes if c in ALL_CODES} | {c for r, c in PROTECTED if r == role}
        RolePermission.objects.filter(role=role).exclude(codename__in=codes).delete()
        have = set(RolePermission.objects.filter(role=role).values_list("codename", flat=True))
        RolePermission.objects.bulk_create([RolePermission(role=role, codename=c) for c in codes - have])
