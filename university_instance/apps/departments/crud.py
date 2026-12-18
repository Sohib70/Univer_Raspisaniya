"""Departments (kafedra) and study programmes (yo'nalish)."""
from django import forms

from apps.core import scoping
from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin
from apps.faculties.models import Faculty

from .models import Department, Program
from django.utils.translation import gettext as _, gettext_lazy


def faculty_choices(user):
    return [(f.pk, f.name) for f in scoping.faculties(user, Faculty.objects.all())]


def department_choices(user):
    return [(d.pk, d.name) for d in scoping.departments(user, Department.objects.select_related("faculty"))]


class DepartmentForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Department
        fields = ["name", "code", "faculty", "head", "is_active"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.teachers.models import Teacher

        qs = Teacher.objects.filter(department=self.instance, is_active=True) if self.instance.pk else Teacher.objects.none()
        self.restrict("head", qs)
        self.fields["head"].help_text = _("Chosen among this department's teachers (available once teachers are added).")
        if not self.instance.pk:
            self.fields["is_active"].initial = True

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()


class ProgramForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Program
        fields = ["name", "code", "department", "level", "years", "is_active"]

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()

    def clean_years(self):
        y = self.cleaned_data["years"]
        if not 1 <= y <= 6:
            raise forms.ValidationError(_("A programme lasts between 1 and 6 years."))
        return y


DEPARTMENT = Crud(
    key="department", prefix="departments", model=Department, form_class=DepartmentForm, title=gettext_lazy("Departments"), singular=gettext_lazy("department"),
    icon="bi-diagram-3", subtitle=gettext_lazy("Kafedras, grouped by faculty."),
    columns=[Column(gettext_lazy("Name"), "name"), Column(gettext_lazy("Code"), "code", badge=True), Column(gettext_lazy("Faculty"), "faculty.name"),
             Column(gettext_lazy("Head"), lambda o: o.head.full_name if o.head else "—"), Column(gettext_lazy("Teachers"), lambda o: len(o.teachers.all())),
             Column(gettext_lazy("Active"), "is_active", boolean=True)],
    search_fields=["name", "code", "faculty__name"], manage_perm="department.manage", select_related=("faculty", "head"), prefetch=("teachers",),
    filters=[Filter("faculty", gettext_lazy("Faculty"), "faculty_id", faculty_choices)],
)

PROGRAM = Crud(
    key="program", prefix="programs", model=Program, form_class=ProgramForm, title=gettext_lazy("Programmes"), singular=gettext_lazy("programme"), icon="bi-mortarboard",
    subtitle=gettext_lazy("Study programmes (yo'nalish) offered by each department."),
    columns=[Column(gettext_lazy("Code"), "code", badge=True), Column(gettext_lazy("Name"), "name"), Column(gettext_lazy("Department"), "department.name"),
             Column(gettext_lazy("Level"), "level"), Column(gettext_lazy("Years"), "years"), Column(gettext_lazy("Active"), "is_active", boolean=True)],
    search_fields=["name", "code", "department__name"], manage_perm="department.manage", select_related=("department", "department__faculty"),
    filters=[Filter("department", gettext_lazy("Department"), "department_id", department_choices),
             Filter("level", gettext_lazy("Level"), "level", Program.Level.choices)],
)
