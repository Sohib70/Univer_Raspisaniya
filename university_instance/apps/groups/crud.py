"""Study groups."""
from django import forms

from apps.core import scoping
from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin, WeekdayField
from apps.core.models import default_working_days
from apps.departments.models import Program
from apps.faculties.models import Faculty

from . import validators
from .models import Group
from django.utils.translation import gettext as _, gettext_lazy


class GroupForm(BootstrapFormMixin, forms.ModelForm):
    class_days = WeekdayField(label=gettext_lazy("Class days"), initial=default_working_days)

    class Meta:
        model = Group
        fields = ["name", "faculty", "program", "course", "semester_number", "student_count", "study_form", "language", "class_days", "is_active"]
        labels = {"semester_number": gettext_lazy("Current semester (1-12)"), "student_count": gettext_lazy("Number of students")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict("program", Program.objects.select_related("department"))
        if not self.instance.pk:
            self.fields["is_active"].initial = True
        elif self.instance.students.exists():
            self.fields["student_count"].help_text = _("Follows the enrolled active students automatically.")

    def clean_name(self):
        return self.cleaned_data["name"].strip()

    def clean_student_count(self):
        n = self.cleaned_data["student_count"]
        validators.validate_group_fits_rooms(n, _("Group %(name)s") % {"name": self.data.get("name", "")})
        return n

    def clean_semester_number(self):
        n = self.cleaned_data.get("semester_number")
        if n is not None and not 1 <= n <= 12:
            raise forms.ValidationError(_("Between 1 and 12."))
        return n

    def clean(self):
        data = super().clean()
        program, faculty, course = data.get("program"), data.get("faculty"), data.get("course")
        if program and faculty and program.department.faculty_id != faculty.pk:
            self.add_error("program", _("This programme belongs to %(name)s, not to %(name2)s.") % {"name": program.department.faculty.name, "name2": faculty.name})
        if program and course and not 1 <= course <= program.years:
            self.add_error("course", _("%(code)s lasts %(years)s years.") % {"code": program.code, "years": program.years})
        if not data.get("class_days"):
            self.add_error("class_days", _("Choose at least one class day."))
        return data


def faculty_choices(user):
    return [(f.pk, f.name) for f in scoping.faculties(user, Faculty.objects.all())]


GROUP = Crud(
    key="group", prefix="groups", model=Group, form_class=GroupForm, title=gettext_lazy("Groups"), singular=gettext_lazy("group"), icon="bi-collection",
    subtitle=gettext_lazy("A group must fit into a classroom; its size follows the enrolled students."),
    columns=[Column(gettext_lazy("Group"), "name", badge=True), Column(gettext_lazy("Faculty"), "faculty.name"), Column(gettext_lazy("Programme"), "program.code"), Column(gettext_lazy("Course"), "course"),
             Column(gettext_lazy("Semester"), lambda o: o.semester_number or "—"), Column(gettext_lazy("Students"), "student_count"), Column(gettext_lazy("Form"), "study_form"),
             Column(gettext_lazy("Language"), "language"), Column(gettext_lazy("Active"), "is_active", boolean=True)],
    search_fields=["name", "program__name", "program__code", "faculty__name"], manage_perm="group.manage",
    select_related=("faculty", "program"),
    filters=[Filter("faculty", gettext_lazy("Faculty"), "faculty_id", faculty_choices),
             Filter("course", gettext_lazy("Course"), "course", [(i, f"Course {i}") for i in range(1, 7)]),
             Filter("language", gettext_lazy("Language"), "language", Group.Language.choices),
             Filter("form", gettext_lazy("Study form"), "study_form", Group.StudyForm.choices)],
)
