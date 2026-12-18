from django.conf import settings
from django.db import models

from apps.core.models import WEEKDAYS, default_working_days
from django.utils.translation import gettext_lazy


class Teacher(models.Model):
    class Degree(models.TextChoices):
        NONE = "", "—"
        PHD = "phd", gettext_lazy("PhD")
        DSC = "dsc", gettext_lazy("DSc")
        PROFESSOR = "professor", gettext_lazy("Professor")

    class Position(models.TextChoices):
        ASSISTANT = "assistant", gettext_lazy("Assistant")
        SENIOR = "senior_lecturer", gettext_lazy("Senior lecturer")
        DOCENT = "docent", gettext_lazy("Docent")
        PROFESSOR = "professor", gettext_lazy("Professor")
        HEAD = "head", gettext_lazy("Head of department")

    user = models.OneToOneField(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="teacher_profile")
    full_name = models.CharField(max_length=200)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    academic_degree = models.CharField(max_length=10, choices=Degree.choices, blank=True, default="")
    position = models.CharField(max_length=20, choices=Position.choices, default=Position.SENIOR)
    department = models.ForeignKey("departments.Department", on_delete=models.PROTECT, related_name="teachers")
    specialization = models.CharField(max_length=200, blank=True)
    subjects = models.ManyToManyField("subjects.Subject", through="TeacherSubject", related_name="teachers", blank=True)
    weekly_load = models.PositiveSmallIntegerField(default=18, help_text=gettext_lazy("Max lessons ('para') per week"))
    max_daily_lessons = models.PositiveSmallIntegerField(default=4)
    work_days = models.JSONField(default=default_working_days)
    work_from_slot = models.PositiveSmallIntegerField(null=True, blank=True)
    work_to_slot = models.PositiveSmallIntegerField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["full_name"]

    @property
    def faculty_id(self):
        return self.department.faculty_id

    def __str__(self):
        return self.full_name


class TeacherSubject(models.Model):
    """Teacher's qualification: which subject, for which kinds of sessions."""

    teacher = models.ForeignKey(Teacher, on_delete=models.CASCADE, related_name="qualifications")
    subject = models.ForeignKey("subjects.Subject", on_delete=models.CASCADE, related_name="qualifications")
    can_lecture = models.BooleanField(default=True)
    can_practice = models.BooleanField(default=True)
    can_lab = models.BooleanField(default=False)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["teacher", "subject"], name="uniq_teacher_subject")]


class TeacherSlot(models.Model):
    class Kind(models.TextChoices):
        UNAVAILABLE = "unavailable", gettext_lazy("Busy / unavailable")
        PREFERRED = "preferred", gettext_lazy("Preferred")

    teacher = models.ForeignKey(Teacher, on_delete=models.CASCADE, related_name="slots")
    weekday = models.PositiveSmallIntegerField(choices=WEEKDAYS)
    slot_number = models.PositiveSmallIntegerField()
    kind = models.CharField(max_length=12, choices=Kind.choices)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["teacher", "weekday", "slot_number"], name="uniq_teacher_slot")]
