from pathlib import Path

from django.conf import settings
from django.db import models

from config.crypto import decrypt, encrypt
from django.utils.translation import gettext_lazy


class CodeRelease(models.Model):
    """A tested version of the university application. Every instance runs from exactly one release:
    its own code directory (process runner) or image (docker runner)."""

    version = models.CharField(max_length=30, unique=True)
    code_dir = models.CharField(max_length=500, blank=True, help_text=gettext_lazy("Directory with manage.py (process runner)"))
    image = models.CharField(max_length=200, blank=True, help_text=gettext_lazy("Full image reference (docker runner); empty = <repo>:<version>"))
    notes = models.TextField(blank=True)
    is_default = models.BooleanField(default=False, help_text=gettext_lazy("Given to newly registered universities"))
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.version

    @property
    def directory(self):
        return Path(self.code_dir) if self.code_dir else None

    @property
    def image_ref(self):
        return self.image or f"{settings.DOCKER_IMAGE_REPO}:{self.version}"


class InstanceRegistry(models.Model):
    class State(models.TextChoices):
        STOPPED = "stopped", gettext_lazy("Stopped")
        RUNNING = "running", gettext_lazy("Running")

    university = models.OneToOneField("universities.UniversityRegistry", on_delete=models.CASCADE, related_name="instance")
    subdomain = models.CharField(max_length=120, unique=True)
    db_name = models.CharField(max_length=63, unique=True)
    db_user = models.CharField(max_length=63, unique=True)
    db_password_enc = models.TextField()
    port = models.PositiveIntegerField(unique=True)
    instance_dir = models.CharField(max_length=500)
    code_version = models.CharField(max_length=30)
    release = models.ForeignKey(CodeRelease, null=True, blank=True, on_delete=models.PROTECT, related_name="instances")
    state = models.CharField(max_length=10, choices=State.choices, default=State.STOPPED)
    pid = models.IntegerField(null=True, blank=True)
    worker_pid = models.IntegerField(null=True, blank=True)
    support_key_enc = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.subdomain

    def set_db_password(self, raw):
        self.db_password_enc = encrypt(raw)

    @property
    def db_password(self):
        return decrypt(self.db_password_enc)

    def set_support_key(self, raw):
        self.support_key_enc = encrypt(raw)

    @property
    def support_key(self):
        return decrypt(self.support_key_enc) if self.support_key_enc else ""

    @property
    def slug(self):
        return self.university.slug


class UpgradeRecord(models.Model):
    """History of code switches of one instance (upgrade, automatic rollback, manual rollback)."""

    class Status(models.TextChoices):
        RUNNING = "running", gettext_lazy("Running")
        SUCCEEDED = "succeeded", gettext_lazy("Succeeded")
        ROLLED_BACK = "rolled_back", gettext_lazy("Failed - rolled back automatically")
        FAILED = "failed", gettext_lazy("Failed")

    instance = models.ForeignKey(InstanceRegistry, on_delete=models.CASCADE, related_name="upgrades")
    from_version = models.CharField(max_length=30)
    to_version = models.CharField(max_length=30)
    kind = models.CharField(max_length=10, default="upgrade")      # upgrade | rollback
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.RUNNING)
    backup = models.ForeignKey("backups.BackupRecord", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    error = models.TextField(blank=True)
    log = models.TextField(blank=True)
    started_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    started_at = models.DateTimeField(auto_now_add=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-started_at", "-id"]

    def append_log(self, line):
        self.log += line.rstrip() + "\n"
