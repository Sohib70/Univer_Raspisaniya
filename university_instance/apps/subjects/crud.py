"""Subjects."""
from django import forms

from apps.classrooms.models import RoomType
from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin

from .models import Subject
from django.utils.translation import gettext as _, gettext_lazy


class SubjectForm(BootstrapFormMixin, forms.ModelForm):
    lesson_pairs = forms.TypedChoiceField(choices=[(1, gettext_lazy("1 lesson (single)")), (2, gettext_lazy("2 lessons in a row (double)"))], coerce=int, label=gettext_lazy("Session length"))

    class Meta:
        model = Subject
        fields = ["name", "code", "department", "credits", "lecture_hours", "practice_hours", "lab_hours",
                  "lectures_per_week", "practices_per_week", "labs_per_week", "lesson_pairs",
                  "lecture_room_type", "practice_room_type", "lab_room_type", "is_active"]
        labels = {"lectures_per_week": gettext_lazy("Lectures per week"), "practices_per_week": gettext_lazy("Practices per week"), "labs_per_week": gettext_lazy("Labs per week")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["lecture_room_type"].queryset = RoomType.objects.filter(is_lab=False)
        self.fields["practice_room_type"].queryset = RoomType.objects.filter(is_lab=False)
        self.fields["lab_room_type"].queryset = RoomType.objects.filter(is_lab=True)
        if not self.instance.pk:
            self.fields["is_active"].initial = True

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()

    def clean(self):
        data = super().clean()
        if data and not any(data.get(k) for k in ("lecture_hours", "practice_hours", "lab_hours", "lectures_per_week",
                                                  "practices_per_week", "labs_per_week")):
            raise forms.ValidationError(_("Give the subject at least some hours or weekly lessons."))
        for kind in ("lecture", "practice", "lab"):
            if data and data.get(f"{kind}s_per_week", 0) % data.get("lesson_pairs", 1):
                self.add_error(f"{kind}s_per_week", _("Must be a multiple of the session length (%(item)s).") % {"item": data['lesson_pairs']})
        return data


SUBJECT = Crud(
    key="subject", prefix="subjects", model=Subject, form_class=SubjectForm, title=gettext_lazy("Subjects"), singular=gettext_lazy("subject"), icon="bi-journal-bookmark",
    subtitle=gettext_lazy("Weekly lessons set here pre-fill new curriculum rows."),
    columns=[Column(gettext_lazy("Code"), "code", badge=True), Column(gettext_lazy("Name"), "name"), Column(gettext_lazy("Department"), lambda o: o.department.name if o.department else "—"),
             Column(gettext_lazy("Credits"), "credits"), Column(gettext_lazy("Hours L/P/Lab"), lambda o: f"{o.lecture_hours} / {o.practice_hours} / {o.lab_hours}"),
             Column(gettext_lazy("Weekly L/P/Lab"), lambda o: f"{o.lectures_per_week} / {o.practices_per_week} / {o.labs_per_week}"),
             Column(gettext_lazy("Active"), "is_active", boolean=True)],
    search_fields=["name", "code"], manage_perm="subject.manage", select_related=("department",),
    filters=[Filter("active", gettext_lazy("Status"), "is_active", [("true", gettext_lazy("Active")), ("false", gettext_lazy("Inactive"))])],
)
