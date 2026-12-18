"""Sidebar structure. Entries whose URL does not exist (module not installed) or whose permission the user lacks are hidden."""
from django.urls import NoReverseMatch, reverse

from apps.accounts.permissions import has_perm
from django.utils.translation import gettext_lazy

NAV = [
    (gettext_lazy("Overview"), [(gettext_lazy("Dashboard"), "bi-speedometer2", "home", None)]),
    (gettext_lazy("Timetable"), [
        (gettext_lazy("Generator"), "bi-cpu", "generator", ("schedule.generate",)),
        (gettext_lazy("Timetable"), "bi-calendar-week", "timetable", ("schedule.view_all", "schedule.view_own")),
        (gettext_lazy("Versions"), "bi-layers", "version_list", ("schedule.view_all", "schedule.generate", "schedule.approve")),
    ]),
    (gettext_lazy("Structure"), [
        (gettext_lazy("Faculties"), "bi-bank", "faculty_list", ("directory.view",)),
        (gettext_lazy("Departments"), "bi-diagram-3", "department_list", ("directory.view",)),
        (gettext_lazy("Programs"), "bi-mortarboard", "program_list", ("directory.view",)),
        (gettext_lazy("Campuses"), "bi-buildings", "campus_list", ("directory.view",)),
        (gettext_lazy("Buildings"), "bi-building", "building_list", ("directory.view",)),
        (gettext_lazy("Classrooms"), "bi-door-open", "classroom_list", ("directory.view",)),
    ]),
    (gettext_lazy("People"), [
        (gettext_lazy("Teachers"), "bi-person-workspace", "teacher_list", ("directory.view",)),
        (gettext_lazy("Students"), "bi-people", "student_list", ("directory.view",)),
        (gettext_lazy("Groups"), "bi-collection", "group_list", ("directory.view",)),
    ]),
    (gettext_lazy("Academics"), [
        (gettext_lazy("Subjects"), "bi-journal-bookmark", "subject_list", ("directory.view",)),
        (gettext_lazy("Curriculum"), "bi-journal-text", "curriculum_list", ("directory.view",)),
        (gettext_lazy("Requirements"), "bi-list-check", "requirement_list", ("workload.manage", "schedule.generate")),
        (gettext_lazy("Teaching load"), "bi-bar-chart-steps", "workload_report", ("workload.manage", "schedule.generate", "directory.view")),
    ]),
    (gettext_lazy("Administration"), [
        (gettext_lazy("Academic years"), "bi-calendar3", "academicyear_list", ("settings.manage",)),
        (gettext_lazy("Semesters"), "bi-calendar2-range", "semester_list", ("settings.manage",)),
        (gettext_lazy("Lesson times"), "bi-clock", "timeslot_list", ("settings.manage",)),
        (gettext_lazy("Calendar"), "bi-calendar-event", "calendarevent_list", ("settings.manage",)),
        (gettext_lazy("Settings"), "bi-sliders", "settings_page", ("settings.manage",)),
        (gettext_lazy("Import"), "bi-file-earmark-arrow-up", "import_home", ("import.run",)),
        (gettext_lazy("Users"), "bi-person-gear", "user_list", ("user.manage",)),
        (gettext_lazy("Permissions"), "bi-shield-lock", "permission_matrix", ("permission.manage",)),
        (gettext_lazy("Support access"), "bi-life-preserver", "support_manage", ("support.manage",)),
        (gettext_lazy("Audit log"), "bi-clipboard-data", "audit_list", ("audit.view",)),
    ]),
]


def build_nav(user, current_url_name=""):
    out = []
    for section, items in NAV:
        entries = []
        for label, icon, url_name, perms in items:
            if perms and not any(has_perm(user, p) for p in perms):
                continue
            try:
                url = reverse(url_name)
            except NoReverseMatch:
                continue
            entries.append({"label": label, "icon": icon, "url": url, "active": url_name == current_url_name})
        if entries:
            out.append({"section": section, "items": entries})
    return out
