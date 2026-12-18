"""Faculties: form + CRUD screen definition."""
from django import forms
from django.utils.translation import gettext as _, gettext_lazy

from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin

from .models import Faculty


class FacultyForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Faculty
        fields = ["name", "code", "dean", "description", "is_active"]
        widgets = {"description": forms.Textarea(attrs={"rows": 3})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        from apps.teachers.models import Teacher

        qs = Teacher.objects.filter(department__faculty=self.instance, is_active=True) if self.instance.pk else Teacher.objects.none()
        self.restrict("dean", qs)
        self.fields["dean"].help_text = _("Chosen among this faculty's teachers (available once teachers are added).")
        if not self.instance.pk:
            self.fields["is_active"].initial = True

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()

    def clean_name(self):
        return self.cleaned_data["name"].strip()


FACULTY = Crud(
    key="faculty", prefix="faculties", model=Faculty, form_class=FacultyForm, title=gettext_lazy("Faculties"), singular=gettext_lazy("faculty"), icon="bi-bank",
    subtitle=gettext_lazy("Top-level academic units of the university."),
    columns=[Column(gettext_lazy("Name"), "name"), Column(gettext_lazy("Code"), "code", badge=True),
             Column(gettext_lazy("Dean"), lambda o: o.dean.full_name if o.dean else "—"),
             Column(gettext_lazy("Departments"), lambda o: len(o.departments.all())), Column(gettext_lazy("Active"), "is_active", boolean=True)],
    search_fields=["name", "code"], manage_perm="faculty.manage", select_related=("dean",), prefetch=("departments",), ordering=("name",),
    filters=[Filter("active", gettext_lazy("Status"), "is_active", [("true", gettext_lazy("Active")), ("false", gettext_lazy("Inactive"))])],
)
