from django.conf import settings
from django.db import models

from apps.groups.models import Group
from django.utils.translation import gettext_lazy


class Student(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", gettext_lazy("Active")
        LEAVE = "leave", gettext_lazy("Academic leave")
        GRADUATED = "graduated", gettext_lazy("Graduated")
        EXPELLED = "expelled", gettext_lazy("Expelled")

    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="student_profile")
    student_id = models.CharField(max_length=30, unique=True)
    full_name = models.CharField(max_length=200)
    group = models.ForeignKey("groups.Group", null=True, blank=True, on_delete=models.SET_NULL, related_name="students")
    faculty = models.ForeignKey("faculties.Faculty", on_delete=models.PROTECT, related_name="students")
    program = models.ForeignKey("departments.Program", on_delete=models.PROTECT, related_name="students")
    course = models.PositiveSmallIntegerField(default=1)
    study_form = models.CharField(max_length=10, choices=Group.StudyForm.choices, default=Group.StudyForm.FULL_TIME)
    language = models.CharField(max_length=6, choices=Group.Language.choices, default=Group.Language.UZ)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE, db_index=True)

    class Meta:
        ordering = ["full_name"]

    def __str__(self):
        return f"{self.student_id} {self.full_name}"
