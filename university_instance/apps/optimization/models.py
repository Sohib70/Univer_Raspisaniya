from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy


class ScheduleRun(models.Model):
    class Status(models.TextChoices):
        QUEUED = "queued", gettext_lazy("Queued")
        RUNNING = "running", gettext_lazy("Running")
        SUCCEEDED = "succeeded", gettext_lazy("Finished")
        FAILED = "failed", gettext_lazy("Failed")
        CANCELLED = "cancelled", gettext_lazy("Cancelled")

    semester = models.ForeignKey("academic_years.Semester", on_delete=models.CASCADE, related_name="runs")
    groups = models.ManyToManyField("groups.Group", blank=True, related_name="+")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.QUEUED, db_index=True)
    stage = models.CharField(max_length=60, blank=True)
    progress = models.PositiveSmallIntegerField(default=0)
    time_limit_seconds = models.PositiveIntegerField(default=60)
    variants = models.PositiveSmallIntegerField(default=1)
    params = models.JSONField(default=dict, blank=True)
    solver_status = models.CharField(max_length=10, blank=True)  # OPTIMAL / FEASIBLE / INFEASIBLE / UNKNOWN (best variant)
    objective_score = models.FloatField(null=True, blank=True)
    sessions_count = models.PositiveIntegerField(default=0)
    unplaced = models.JSONField(default=list, blank=True)
    conflicts = models.JSONField(default=list, blank=True)
    variants_info = models.JSONField(default=list, blank=True)
    log = models.TextField(blank=True)
    cancel_requested = models.BooleanField(default=False)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    duration_seconds = models.FloatField(null=True, blank=True)
    celery_task_id = models.CharField(max_length=64, blank=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def append_log(self, line):
        self.log += line.rstrip() + "\n"

    def __str__(self):
        return f"Run #{self.pk} {self.semester} {self.status}"
