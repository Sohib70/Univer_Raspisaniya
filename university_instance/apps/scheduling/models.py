from django.conf import settings
from django.db import models

from apps.core.models import WEEKDAYS
from django.utils.translation import gettext_lazy


class Schedule(models.Model):
    """The timetable of one semester; owns all of its versions."""

    semester = models.OneToOneField("academic_years.Semester", on_delete=models.CASCADE, related_name="schedule")
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Schedule {self.semester}"


class ScheduleVersion(models.Model):
    class Status(models.TextChoices):
        DRAFT = "DRAFT", gettext_lazy("Draft")
        VALIDATED = "VALIDATED", gettext_lazy("Validated")
        APPROVED = "APPROVED", gettext_lazy("Approved")
        PUBLISHED = "PUBLISHED", gettext_lazy("Published")
        ARCHIVED = "ARCHIVED", gettext_lazy("Archived")

    schedule = models.ForeignKey(Schedule, on_delete=models.CASCADE, related_name="versions")
    number = models.PositiveIntegerField()
    label = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)
    run = models.ForeignKey("optimization.ScheduleRun", null=True, blank=True, on_delete=models.SET_NULL, related_name="versions")
    variant = models.PositiveSmallIntegerField(null=True, blank=True)
    objective_score = models.FloatField(null=True, blank=True)
    solver_status = models.CharField(max_length=10, blank=True)
    validation_errors = models.JSONField(default=list, blank=True)
    validation_warnings = models.JSONField(default=list, blank=True)
    metrics = models.JSONField(default=dict, blank=True, help_text=gettext_lazy("Quality figures from the last validation (gaps, loads, ...)"))
    scope_group_ids = models.JSONField(null=True, blank=True,
                                       help_text=gettext_lazy("Groups this version covers; null = every group that has lesson requirements"))
    is_recommended = models.BooleanField(default=False, help_text=gettext_lazy("Best valid variant of its generator run"))
    validated_at = models.DateTimeField(null=True, blank=True)
    based_on = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL, related_name="derived")
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    published_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-number"]
        constraints = [models.UniqueConstraint(fields=["schedule", "number"], name="uniq_version_number")]

    @property
    def title(self):
        return f"v{self.number}" + (f" · {self.label}" if self.label else "")

    def __str__(self):
        return f"{self.schedule.semester} {self.title}"


class LessonSession(models.Model):
    version = models.ForeignKey(ScheduleVersion, on_delete=models.CASCADE, related_name="sessions")
    requirement = models.ForeignKey("workloads.LessonRequirement", null=True, blank=True, on_delete=models.SET_NULL, related_name="sessions")
    subject = models.ForeignKey("subjects.Subject", on_delete=models.PROTECT, related_name="sessions")
    kind = models.CharField(max_length=10)
    teacher = models.ForeignKey("teachers.Teacher", on_delete=models.PROTECT, related_name="sessions")
    classroom = models.ForeignKey("classrooms.Classroom", on_delete=models.PROTECT, related_name="sessions")
    groups = models.ManyToManyField("groups.Group", related_name="sessions")
    weekday = models.PositiveSmallIntegerField(choices=WEEKDAYS)
    start_slot = models.PositiveSmallIntegerField()
    span = models.PositiveSmallIntegerField(default=1, help_text=gettext_lazy("Number of consecutive lessons"))

    class Meta:
        ordering = ["weekday", "start_slot"]
        indexes = [models.Index(fields=["version", "weekday", "start_slot"])]

    @property
    def end_slot(self):
        return self.start_slot + self.span - 1

    def __str__(self):
        return f"{self.subject.code} {self.kind} d{self.weekday} s{self.start_slot}"


class ScheduleChange(models.Model):
    """Change history of a version (manual edits, validation, status transitions)."""

    version = models.ForeignKey(ScheduleVersion, on_delete=models.CASCADE, related_name="changes")
    action = models.CharField(max_length=30)
    session_id = models.BigIntegerField(null=True, blank=True)
    before = models.JSONField(default=dict, blank=True)
    after = models.JSONField(default=dict, blank=True)
    note = models.CharField(max_length=300, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
