from django.db import models


class InstanceHealth(models.Model):
    instance = models.ForeignKey("instance_manager.InstanceRegistry", on_delete=models.CASCADE, related_name="health_checks")
    checked_at = models.DateTimeField(auto_now_add=True, db_index=True)
    http_ok = models.BooleanField(default=False)
    db_ok = models.BooleanField(default=False)
    worker_ok = models.BooleanField(default=False)
    response_ms = models.PositiveIntegerField(null=True, blank=True)
    db_size_bytes = models.BigIntegerField(null=True, blank=True)
    detail = models.CharField(max_length=300, blank=True)
    # aggregate counts the instance reports about itself (apps.core.internal on the instance side) - never names or e-mails
    users_total = models.PositiveIntegerField(null=True, blank=True)
    users_signed_in_30d = models.PositiveIntegerField(null=True, blank=True)
    teachers = models.PositiveIntegerField(null=True, blank=True)
    students = models.PositiveIntegerField(null=True, blank=True)
    groups = models.PositiveIntegerField(null=True, blank=True)
    published_timetable = models.BooleanField(null=True, blank=True)

    class Meta:
        ordering = ["-checked_at"]
        get_latest_by = "checked_at"

    @property
    def healthy(self):
        """Web + database + Celery worker. A dead worker means the generator would silently never run."""
        return self.http_ok and self.db_ok and self.worker_ok
