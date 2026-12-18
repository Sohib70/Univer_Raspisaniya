import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy


class ProvisioningJob(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Pending")
        RUNNING = "running", gettext_lazy("Running")
        FAILED = "failed", gettext_lazy("Failed")
        SUCCEEDED = "succeeded", gettext_lazy("Succeeded")

    university = models.ForeignKey("universities.UniversityRegistry", on_delete=models.CASCADE, related_name="jobs")
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING, db_index=True)
    completed_steps = models.JSONField(default=list)
    current_step = models.CharField(max_length=40, blank=True)
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True)
    log = models.TextField(blank=True)
    # Admin's initial password: encrypted, shown exactly once via a one-time link, then wiped.
    initial_admin_password_enc = models.TextField(blank=True)
    credential_token = models.CharField(max_length=64, blank=True, db_index=True)
    credential_token_expires = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @staticmethod
    def hash_token(raw):
        return hashlib.sha256((raw or "").encode()).hexdigest()

    def issue_credential_token(self):
        """Store only the SHA-256 of a fresh token and return the raw token (for the e-mail link)."""
        raw = secrets.token_urlsafe(32)
        self.credential_token = self.hash_token(raw)
        self.credential_token_expires = timezone.now() + timedelta(hours=settings.CREDENTIAL_LINK_TTL_HOURS)
        return raw

    def has_valid_credentials(self):
        return bool(self.initial_admin_password_enc and self.credential_token and self.credential_token_expires
                    and self.credential_token_expires > timezone.now())

    @classmethod
    def find_by_raw_token(cls, raw):
        if not raw:
            return None
        job = cls.objects.filter(credential_token=cls.hash_token(raw)).first()
        return job if job and job.has_valid_credentials() else None

    def append_log(self, line):
        self.log += line.rstrip() + "\n"
