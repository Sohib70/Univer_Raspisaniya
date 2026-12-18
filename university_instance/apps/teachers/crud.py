"""Teachers: profile, qualifications (which subjects, which kinds of sessions), working time and an optional login account."""
from django import forms
from django.urls import reverse

from apps.core import scoping
from apps.core.availability import AvailabilityConfig, build_view
from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin, WeekdayField
from apps.core.models import default_working_days
from apps.departments.models import Department
from apps.scheduling.grid import load_grid
from apps.subjects.models import Subject

from .models import Teacher, TeacherSlot, TeacherSubject
from django.utils.translation import gettext as _, gettext_lazy

KINDS = (("lecture", "can_lecture"), ("practice", "can_practice"), ("lab", "can_lab"))


class TeacherForm(BootstrapFormMixin, forms.ModelForm):
    work_days = WeekdayField(label=gettext_lazy("Working days"), initial=default_working_days)
    lecture_subjects = forms.ModelMultipleChoiceField(Subject.objects.filter(is_active=True), required=False, label=gettext_lazy("Gives lectures in"),
                                                      widget=forms.SelectMultiple(attrs={"size": 6}))
    practice_subjects = forms.ModelMultipleChoiceField(Subject.objects.filter(is_active=True), required=False, label=gettext_lazy("Gives practice classes in"),
                                                       widget=forms.SelectMultiple(attrs={"size": 6}))
    lab_subjects = forms.ModelMultipleChoiceField(Subject.objects.filter(is_active=True), required=False, label=gettext_lazy("Gives laboratory sessions in"),
                                                  widget=forms.SelectMultiple(attrs={"size": 6}))
    create_account = forms.BooleanField(required=False, label=gettext_lazy("Create a sign-in account (the email becomes the username)"))

    class Meta:
        model = Teacher
        fields = ["full_name", "email", "phone", "academic_degree", "position", "department", "specialization", "weekly_load",
                  "max_daily_lessons", "work_days", "work_from_slot", "work_to_slot", "is_active"]
        labels = {"weekly_load": gettext_lazy("Weekly load (max lessons)"), "max_daily_lessons": gettext_lazy("Max lessons per day"),
                  "work_from_slot": gettext_lazy("Works from lesson"), "work_to_slot": gettext_lazy("Works until lesson")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict("department", Department.objects.select_related("faculty"))
        if self.instance.pk:
            for kind, flag in KINDS:
                self.fields[f"{kind}_subjects"].initial = list(
                    TeacherSubject.objects.filter(teacher=self.instance, **{flag: True}).values_list("subject_id", flat=True))
            if self.instance.user_id:
                del self.fields["create_account"]
        else:
            self.fields["is_active"].initial = True

    def clean(self):
        data = super().clean()
        if not data:
            return data
        ns = len(load_grid().slots)
        a, b = data.get("work_from_slot"), data.get("work_to_slot")
        for name, v in (("work_from_slot", a), ("work_to_slot", b)):
            if v is not None and not 1 <= v <= ns:
                self.add_error(name, _("Lessons are numbered 1 to %(ns)s.") % {"ns": ns})
        if a is not None and b is not None and a > b:
            self.add_error("work_to_slot", _("Cannot be before the first lesson."))
        if data.get("max_daily_lessons") is not None and not 1 <= data["max_daily_lessons"] <= ns:
            self.add_error("max_daily_lessons", _("Between 1 and %(ns)s (the number of lessons per day).") % {"ns": ns})
        if not data.get("work_days"):
            self.add_error("work_days", _("Choose at least one working day."))
        if data.get("create_account"):
            from django.contrib.auth import get_user_model

            email = (data.get("email") or "").strip().lower()
            if not email:
                self.add_error("email", _("An email is required to create an account."))
            elif get_user_model().objects.filter(username__iexact=email).exists():
                self.add_error("email", _("An account with this email already exists."))
        return data

    def save(self, commit=True):
        teacher = super().save(commit)
        if commit:
            wanted = {}
            for kind, flag in KINDS:
                for subject in self.cleaned_data.get(f"{kind}_subjects", []):
                    wanted.setdefault(subject.pk, {"can_lecture": False, "can_practice": False, "can_lab": False})[flag] = True
            TeacherSubject.objects.filter(teacher=teacher).exclude(subject_id__in=wanted).delete()
            for sid, flags in wanted.items():
                TeacherSubject.objects.update_or_create(teacher=teacher, subject_id=sid, defaults=flags)
        return teacher


def after_save(obj, created, user, form):
    """Optionally create the teacher's sign-in account; the generated password is returned ONCE to the browser."""
    if not form.cleaned_data.get("create_account") or obj.user_id:
        return None
    from apps.accounts.models import User
    from apps.accounts.services import create_user

    first, __, last = obj.full_name.partition(" ")
    account, password = create_user(username=obj.email.strip().lower(), email=obj.email.strip().lower(), first_name=first, last_name=last,
                                    phone=obj.phone, role=User.Role.TEACHER)
    obj.user = account
    obj.save(update_fields=["user"])
    return {"secret": {"title": _("Teacher account created"), "label": _("Password for %(username)s") % {"username": account.username}, "value": password,
                       "note": _("The teacher must change it at first sign-in. It will not be shown again.")}}


def department_choices(user):
    return [(d.pk, d.name) for d in scoping.departments(user, Department.objects.all())]


TEACHER = Crud(
    key="teacher", prefix="teachers", model=Teacher, form_class=TeacherForm, title=gettext_lazy("Teachers"), singular=gettext_lazy("teacher"), icon="bi-person-workspace",
    subtitle=gettext_lazy("Qualifications, weekly load and availability drive who the generator may assign."),
    columns=[Column(gettext_lazy("Name"), "full_name"), Column(gettext_lazy("Department"), "department.name"), Column(gettext_lazy("Position"), "position"),
             Column(gettext_lazy("Degree"), "academic_degree", badge=True), Column(gettext_lazy("Load / week"), "weekly_load"),
             Column(gettext_lazy("Subjects"), lambda o: len(o.qualifications.all())),
             Column(gettext_lazy("Account"), lambda o: "Yes" if o.user_id else "—"), Column(gettext_lazy("Active"), "is_active", boolean=True)],
    search_fields=["full_name", "email", "phone", "specialization", "department__name"], manage_perm="teacher.manage",
    select_related=("department", "department__faculty", "user"), prefetch=("qualifications",), after_save=after_save,
    filters=[Filter("department", gettext_lazy("Department"), "department_id", department_choices),
             Filter("active", gettext_lazy("Status"), "is_active", [("true", gettext_lazy("Active")), ("false", gettext_lazy("Inactive"))])],
    row_links=[(gettext_lazy("Busy / preferred times"), "bi-clock-history", lambda o: reverse("teacher_availability", args=[o.pk]))],
)

AVAILABILITY = AvailabilityConfig(
    key="teacher_availability", owner_model=Teacher, slot_model=TeacherSlot, owner_field="teacher", manage_perm="teacher.manage",
    title=gettext_lazy("Availability"), back_url_name="teacher_list", allow_self=True, kind_field="kind",
    kinds=(("unavailable", gettext_lazy("Busy"), "danger"), ("preferred", gettext_lazy("Preferred"), "success")),
    hint=gettext_lazy("Busy lessons are never scheduled. Preferred lessons are favoured by the generator."))
availability_view = build_view(AVAILABILITY)
