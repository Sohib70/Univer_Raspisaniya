from django.conf import settings
from django.db import models
from django.utils.translation import gettext_lazy


class Notification(models.Model):
    class Kind(models.TextChoices):
        SCHEDULE_PUBLISHED = "schedule_published", gettext_lazy("New schedule published")
        SCHEDULE_CHANGED = "schedule_changed", gettext_lazy("Schedule changed")
        TIME_CHANGED = "time_changed", gettext_lazy("Lesson time changed")
        ROOM_CHANGED = "room_changed", gettext_lazy("Classroom changed")
        TEACHER_ASSIGNED = "teacher_assigned", gettext_lazy("Teacher assigned")
        GENERATOR_FAILED = "generator_failed", gettext_lazy("Generator finished with an error")
        GENERATOR_DONE = "generator_done", gettext_lazy("Generator finished")
        GENERAL = "general", gettext_lazy("General")

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notifications")
    kind = models.CharField(max_length=24, choices=Kind.choices, default=Kind.GENERAL)
    title = models.CharField(max_length=200)
    message = models.TextField(blank=True)
    url = models.CharField(max_length=300, blank=True)
    is_read = models.BooleanField(default=False, db_index=True)
    emailed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]
