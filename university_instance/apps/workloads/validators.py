"""Validation rules for teaching workloads (who may teach what, and how much)."""
from django.utils.translation import gettext as _, gettext_lazy

from apps.core.services import UserFacingError

QUALIFICATION_FLAG = {"lecture": "can_lecture", "practice": "can_practice", "lab": "can_lab"}
KIND_LABEL = {"lecture": gettext_lazy("lectures"), "practice": gettext_lazy("practice classes"), "lab": gettext_lazy("laboratory sessions")}


def qualification(teacher, subject, kind):
    """The TeacherSubject row if ``teacher`` may teach ``subject`` for this kind of session, else None."""
    from apps.teachers.models import TeacherSubject

    flag = QUALIFICATION_FLAG[kind]
    return TeacherSubject.objects.filter(teacher=teacher, subject=subject, **{flag: True}).first()


def validate_teacher_for_requirement(requirement, teacher):
    """Raises UserFacingError when the teacher is inactive or not qualified for the requirement's subject + kind."""
    if not teacher.is_active:
        raise UserFacingError(_("%(full_name)s is not an active teacher.") % {"full_name": teacher.full_name})
    if qualification(teacher, requirement.subject, requirement.kind) is None:
        raise UserFacingError(
            _("%(full_name)s is not qualified to give %(item)s in %(name)s. Add the subject to the teacher's qualifications first.") % {"full_name": teacher.full_name, "item": KIND_LABEL[requirement.kind], "name": requirement.subject.name})


def locked_lessons(teacher, *, exclude_requirement=None, semester=None):
    """Lessons per week already promised to ``teacher`` by locked workloads (optionally ignoring one requirement).

    ``semester`` (id or instance) limits the count to one semester; ``None`` keeps the old "all semesters" total.
    """
    from .models import Workload

    qs = Workload.objects.filter(teacher=teacher, locked=True).select_related("requirement")
    if semester is not None:
        qs = qs.filter(requirement__semester=semester)
    if exclude_requirement is not None:
        qs = qs.exclude(requirement=exclude_requirement)
    return sum(w.requirement.lessons_per_week for w in qs)


def validate_teacher_load(requirement, teacher):
    """The teacher's weekly capacity must hold all locked lessons of THIS semester plus this requirement.

    A week belongs to one semester, so lessons locked in another semester must not count against the weekly limit."""
    after = locked_lessons(teacher, exclude_requirement=requirement, semester=requirement.semester_id) + requirement.lessons_per_week
    if after > teacher.weekly_load:
        raise UserFacingError(
            _("%(full_name)s would have %(after)s lessons per week, above the weekly limit of %(weekly_load)s.") % {"full_name": teacher.full_name, "after": after, "weekly_load": teacher.weekly_load})
