"""Students."""
from django import forms

from apps.core import scoping
from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin
from apps.departments.models import Program
from apps.faculties.models import Faculty
from apps.groups import validators as group_validators
from apps.groups.models import Group

from .models import Student
from django.utils.translation import gettext as _, gettext_lazy


class StudentForm(BootstrapFormMixin, forms.ModelForm):
    create_account = forms.BooleanField(required=False, label=gettext_lazy("Create a sign-in account (the student ID becomes the username)"))

    class Meta:
        model = Student
        fields = ["student_id", "full_name", "faculty", "program", "group", "course", "study_form", "language", "status"]
        labels = {"student_id": gettext_lazy("Student ID")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict("program", Program.objects.select_related("department"))
        self.restrict("group", Group.objects.filter(is_active=True))
        if self.instance.pk and self.instance.user_id:
            del self.fields["create_account"]

    def clean_student_id(self):
        return self.cleaned_data["student_id"].strip()

    def clean(self):
        data = super().clean()
        faculty, program, group = data.get("faculty"), data.get("program"), data.get("group")
        if program and faculty and program.department.faculty_id != faculty.pk:
            self.add_error("program", _("This programme belongs to %(name)s.") % {"name": program.department.faculty.name})
        if group:
            if faculty and group.faculty_id != faculty.pk:
                self.add_error("group", _("This group belongs to another faculty."))
            elif program and group.program_id != program.pk:
                self.add_error("group", _("This group studies another programme."))
            else:
                data["course"] = group.course            # the group decides the course
                if data.get("status", Student.Status.ACTIVE) == Student.Status.ACTIVE:
                    n = group.students.filter(status=Student.Status.ACTIVE).exclude(pk=self.instance.pk).count() + 1
                    try:
                        group_validators.validate_group_fits_rooms(n, _("Group %(name)s") % {"name": group.name})
                    except forms.ValidationError as e:
                        self.add_error("group", e)
        if data.get("create_account"):
            from django.contrib.auth import get_user_model

            if data.get("student_id") and get_user_model().objects.filter(username__iexact=data["student_id"]).exists():
                self.add_error("student_id", _("An account with this username already exists."))
        return data


def after_save(obj, created, user, form):
    if not form.cleaned_data.get("create_account") or obj.user_id:
        return None
    from apps.accounts.models import User
    from apps.accounts.services import create_user

    first, __, last = obj.full_name.partition(" ")
    account, password = create_user(username=obj.student_id, first_name=first, last_name=last, role=User.Role.STUDENT)
    obj.user = account
    obj.save(update_fields=["user"])
    return {"secret": {"title": _("Student account created"), "label": _("Password for %(username)s") % {"username": account.username}, "value": password,
                       "note": _("The student must change it at first sign-in. It will not be shown again.")}}


def faculty_choices(user):
    return [(f.pk, f.name) for f in scoping.faculties(user, Faculty.objects.all())]


def group_choices(user):
    return [(g.pk, g.name) for g in scoping.groups(user, Group.objects.all())]


STUDENT = Crud(
    key="student", prefix="students", model=Student, form_class=StudentForm, title=gettext_lazy("Students"), singular=gettext_lazy("student"), icon="bi-people",
    subtitle=gettext_lazy("Enrolments set each group's size. Bulk-load students from Excel under Import."),
    columns=[Column(gettext_lazy("Student ID"), "student_id", badge=True), Column(gettext_lazy("Name"), "full_name"), Column(gettext_lazy("Faculty"), "faculty.name"),
             Column(gettext_lazy("Programme"), "program.code"), Column(gettext_lazy("Group"), lambda o: o.group.name if o.group else "—"), Column(gettext_lazy("Course"), "course"),
             Column(gettext_lazy("Form"), "study_form"), Column(gettext_lazy("Language"), "language"), Column(gettext_lazy("Status"), "status")],
    search_fields=["full_name", "student_id", "group__name", "program__code"], manage_perm="student.manage",
    select_related=("faculty", "program", "group", "user"), ordering=("full_name",),
    filters=[Filter("faculty", gettext_lazy("Faculty"), "faculty_id", faculty_choices), Filter("group", gettext_lazy("Group"), "group_id", group_choices),
             Filter("status", gettext_lazy("Status"), "status", Student.Status.choices), Filter("course", gettext_lazy("Course"), "course", [(i, f"Course {i}") for i in range(1, 7)])],
    after_save=after_save,
)
