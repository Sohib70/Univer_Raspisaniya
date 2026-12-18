from django.db import models

from apps.core.models import default_working_days
from django.utils.translation import gettext_lazy


class Group(models.Model):
    class StudyForm(models.TextChoices):
        FULL_TIME = "full_time", gettext_lazy("Full-time")
        PART_TIME = "part_time", gettext_lazy("Part-time")
        EVENING = "evening", gettext_lazy("Evening")
        DISTANCE = "distance", gettext_lazy("Distance")

    class Language(models.TextChoices):
        UZ = "uz", gettext_lazy("Uzbek")
        RU = "ru", gettext_lazy("Russian")
        EN = "en", gettext_lazy("English")
        OTHER = "other", gettext_lazy("Other")

    name = models.CharField(max_length=50, unique=True)
    faculty = models.ForeignKey("faculties.Faculty", on_delete=models.PROTECT, related_name="groups")
    program = models.ForeignKey("departments.Program", on_delete=models.PROTECT, related_name="groups")
    course = models.PositiveSmallIntegerField(default=1)
    semester_number = models.PositiveSmallIntegerField(null=True, blank=True, help_text=gettext_lazy("Current semester of the programme (1-12)"))
    student_count = models.PositiveSmallIntegerField(default=0)
    study_form = models.CharField(max_length=10, choices=StudyForm.choices, default=StudyForm.FULL_TIME)
    language = models.CharField(max_length=6, choices=Language.choices, default=Language.UZ)
    class_days = models.JSONField(default=default_working_days, help_text=gettext_lazy("Weekdays on which this group has classes"))
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name
