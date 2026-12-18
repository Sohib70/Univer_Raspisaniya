"""Forms of the workloads screens: manual lesson requirements and the teacher picker.

Both forms are scope aware (``BootstrapFormMixin``): a Dean can only pick groups of their faculty, a Department Head only
groups and subjects of their department, so a row can never be created that its author could not see afterwards.
"""
from django import forms
from django.db.models import Q

from apps.accounts import scope as S
from apps.core.forms import BootstrapFormMixin
from apps.core.services import UserFacingError
from apps.groups.models import Group
from apps.scheduling.grid import load_grid
from apps.subjects.models import Subject
from apps.teachers.models import Teacher

from . import validators
from .models import LessonRequirement, Workload
from django.utils.translation import gettext_lazy, gettext as _

BLOCK_CHOICES = ((1, gettext_lazy("1 lesson")), (2, gettext_lazy("2 lessons in a row (double lesson)")))


class RequirementForm(BootstrapFormMixin, forms.ModelForm):
    """A requirement the curriculum does not produce (an elective, a consultation ...). Always ``source = manual``."""

    block_size = forms.TypedChoiceField(choices=BLOCK_CHOICES, coerce=int, initial=1, label=gettext_lazy("Session length"))
    sessions_per_week = forms.IntegerField(min_value=1, max_value=30, initial=1, label=gettext_lazy("Sessions per week"))

    class Meta:
        model = LessonRequirement
        fields = ["subject", "kind", "groups", "sessions_per_week", "block_size"]
        labels = {"subject": gettext_lazy("Subject"), "kind": gettext_lazy("Kind of session"), "groups": gettext_lazy("Groups")}
        help_texts = {"groups": gettext_lazy("Pick several groups for one joint session (a stream). Hold Ctrl / Cmd to select more than one.")}
        widgets = {"groups": forms.SelectMultiple(attrs={"size": 8})}

    def __init__(self, *args, semester=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.semester = semester or (self.instance.semester if self.instance.pk else None)
        subjects = Subject.objects.filter(is_active=True)
        groups = Group.objects.filter(is_active=True)
        if self.instance.pk:                     # keep what the row already points at selectable
            subjects = Subject.objects.filter(Q(is_active=True) | Q(pk=self.instance.subject_id))
            groups = Group.objects.filter(Q(is_active=True) | Q(requirements=self.instance))
        if self.user is not None and S.kind(self.user) == "department" and self.user.department_id:
            subjects = subjects.filter(department_id=self.user.department_id)
        self.fields["subject"].queryset = subjects.order_by("name")
        self.restrict("groups", groups.distinct().order_by("name"))
        self.fields["kind"].choices = LessonRequirement.Kind.choices

    # ------------------------------------------------------------------------------------------ rules
    def clean(self):
        data = super().clean()
        if self.errors or not data:
            return data
        try:
            grid = load_grid()
        except UserFacingError as exc:
            raise forms.ValidationError(str(exc)) from None
        sessions, block, groups = data["sessions_per_week"], data["block_size"], list(data["groups"])
        total = sessions * block
        if not any(grid.block_ok(s, block) for s in grid.slots):
            self.add_error("block_size", _("A session of this length does not fit into one day of the lesson grid "
                                         "(it may not cross the long break)."))
        if total > len(grid.days) * len(grid.slots):
            self.add_error("sessions_per_week", _("%(total)s lessons per week do not fit into the %(count)s working days x %(count2)s lessons of the week.") % {"total": total, "count": len(grid.days), "count2": len(grid.slots)})
        common = set(grid.days)
        for g in groups:
            days = set(g.class_days or []) & set(grid.days)
            if not days:
                self.add_error("groups", _("Group %(name)s has no class days among the university's working days.") % {"name": g.name})
            common &= days
        if len(groups) > 1 and not common and not self.errors.get("groups"):
            self.add_error("groups", _("These groups have no class day in common, so they cannot share one session."))
        if self.errors:
            return data
        self._check_existing_teacher(data, total)
        return data

    def _check_existing_teacher(self, data, total):
        """Changing a requirement must not break the teacher who is already assigned to it."""
        if not self.instance.pk:
            return
        workload = Workload.objects.filter(requirement=self.instance).select_related("teacher").first()
        if workload is None:
            return
        teacher = workload.teacher
        if validators.qualification(teacher, data["subject"], data["kind"]) is None:
            self.add_error("subject", _("%(full_name)s is assigned to this requirement but cannot teach this subject / kind. Remove the teacher first.") % {"full_name": teacher.full_name})
            return
        if workload.locked:
            after = validators.locked_lessons(teacher, exclude_requirement=self.instance, semester=self.semester) + total
            if after > teacher.weekly_load:
                self.add_error("sessions_per_week", _("%(full_name)s (locked) would have %(after)s lessons per week, above the weekly limit of %(weekly_load)s.") % {"full_name": teacher.full_name, "after": after, "weekly_load": teacher.weekly_load})

    def save(self, commit=True):
        obj = super().save(commit=False)
        if obj.pk is None:
            obj.semester = self.semester
            obj.source = LessonRequirement.Source.MANUAL
            obj.curriculum_item = None
        if commit:
            obj.save()
            self.save_m2m()
        return obj


class AssignForm(forms.Form):
    """Validates the teacher chosen in the assignment dialog. The candidate list is rendered by the template (it shows each
    teacher's load), so the radio inputs are written by hand; the queryset below is what makes a foreign teacher invalid."""

    teacher = forms.ModelChoiceField(queryset=Teacher.objects.none(), empty_label=None,
                                     error_messages={"required": gettext_lazy("Choose a teacher."),
                                                     "invalid_choice": gettext_lazy("This teacher cannot be assigned to this requirement.")})
    locked = forms.BooleanField(required=False, initial=True, label=gettext_lazy("Lock this assignment"),
                                widget=forms.CheckboxInput(attrs={"class": "form-check-input"}),
                                help_text=gettext_lazy("A locked teacher is kept by the generator. Unlocked = a proposal the generator may change."))

    def __init__(self, *args, teachers, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["teacher"].queryset = teachers
