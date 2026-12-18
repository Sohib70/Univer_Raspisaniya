"""Curriculum (o'quv reja): which subject a programme studies in which semester, and how many lessons per week."""
from django import forms
from django.utils.translation import gettext as _, gettext_lazy

from apps.academic_years.models import Semester
from apps.core import scoping
from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin
from apps.departments.models import Program

from .models import CurriculumItem

BLOCKS = [(1, gettext_lazy("1 lesson")), (2, gettext_lazy("2 lessons in a row"))]


class CurriculumItemForm(BootstrapFormMixin, forms.ModelForm):
    lecture_block = forms.TypedChoiceField(choices=BLOCKS, coerce=int, initial=1, label=gettext_lazy("Lecture session length"))
    practice_block = forms.TypedChoiceField(choices=BLOCKS, coerce=int, initial=1, label=gettext_lazy("Practice session length"))
    lab_block = forms.TypedChoiceField(choices=BLOCKS, coerce=int, initial=1, label=gettext_lazy("Lab session length"))

    class Meta:
        model = CurriculumItem
        fields = ["semester", "program", "course", "subject", "credits", "lecture_hours", "practice_hours", "lab_hours",
                  "lectures_per_week", "practices_per_week", "labs_per_week", "lecture_block", "practice_block", "lab_block", "lecture_stream"]
        labels = {"lecture_stream": gettext_lazy("Joint lecture for all groups of this programme and course")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.restrict("program", Program.objects.select_related("department"))
        cur = Semester.objects.filter(is_current=True).first()
        if cur and not self.instance.pk:
            self.fields["semester"].initial = cur.pk
        self.fields["lectures_per_week"].help_text = _("If all three weekly counts are 0, the subject's defaults are used.")

    def clean(self):
        data = super().clean()
        subject = data.get("subject") if data else None
        if subject and not any(data.get(k) for k in ("lectures_per_week", "practices_per_week", "labs_per_week")):
            # weekly pattern not given: take the subject's defaults (and its session length)
            for kind in ("lecture", "practice", "lab"):
                data[f"{kind}s_per_week"] = getattr(subject, f"{kind}s_per_week")
                data[f"{kind}_hours"] = data.get(f"{kind}_hours") or getattr(subject, f"{kind}_hours")
                if subject.lesson_pairs == 2 and data[f"{kind}s_per_week"] % 2 == 0:
                    data[f"{kind}_block"] = 2
            data["credits"] = data.get("credits") or subject.credits
        return data


def semester_choices(user):
    return [(s.pk, str(s)) for s in Semester.objects.select_related("academic_year")]


def program_choices(user):
    return [(p.pk, p.code) for p in scoping.programs(user, Program.objects.select_related("department"))]


CURRICULUM = Crud(
    key="curriculum", prefix="curriculum", model=CurriculumItem, form_class=CurriculumItemForm, title=gettext_lazy("Curriculum"), singular=gettext_lazy("curriculum row"),
    icon="bi-journal-text", subtitle=gettext_lazy("Each row becomes lesson requirements for the groups of that programme and course."),
    columns=[Column(gettext_lazy("Semester"), "semester"), Column(gettext_lazy("Programme"), "program.code", badge=True), Column(gettext_lazy("Course"), "course"),
             Column(gettext_lazy("Subject"), "subject.name"), Column(gettext_lazy("Lectures"), "lectures_per_week"), Column(gettext_lazy("Practices"), "practices_per_week"),
             Column(gettext_lazy("Labs"), "labs_per_week"), Column(gettext_lazy("Joint lecture"), "lecture_stream", boolean=True)],
    search_fields=["subject__name", "subject__code", "program__code", "program__name"], manage_perm="curriculum.manage",
    select_related=("semester", "semester__academic_year", "program", "program__department", "subject"),
    filters=[Filter("semester", gettext_lazy("Semester"), "semester_id", semester_choices), Filter("program", gettext_lazy("Programme"), "program_id", program_choices),
             Filter("course", gettext_lazy("Course"), "course", [(i, f"Course {i}") for i in range(1, 7)])],
    header_links=[(gettext_lazy("Requirements"), "requirement_list", "bi-list-check")],
)
