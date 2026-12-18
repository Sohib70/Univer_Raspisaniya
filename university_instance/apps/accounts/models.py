from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy


class User(AbstractUser):
    class Role(models.TextChoices):
        UNIVERSITY_ADMIN = "university_admin", gettext_lazy("University Admin")
        RECTOR = "rector", gettext_lazy("Rector")
        PRO_RECTOR = "pro_rector", gettext_lazy("Pro-Rector")
        STUDY_DEPARTMENT = "study_department", gettext_lazy("Study Department")
        DEAN = "dean", gettext_lazy("Dean")
        DEPARTMENT_HEAD = "department_head", gettext_lazy("Department Head")
        TEACHER = "teacher", gettext_lazy("Teacher")
        STUDENT = "student", gettext_lazy("Student")
        # Not a person of this university: the temporary, READ-ONLY identity of a platform support engineer (see apps.accounts.support).
        SUPPORT = "support", gettext_lazy("Platform support (read-only)")

    role = models.CharField(max_length=20, choices=Role.choices, default=Role.STUDENT, db_index=True)
    language = models.CharField(max_length=5, blank=True, default="", help_text=gettext_lazy("Interface language chosen by the person; empty = follow the browser"))
    phone = models.CharField(max_length=30, blank=True)
    faculty = models.ForeignKey("faculties.Faculty", null=True, blank=True, on_delete=models.SET_NULL, related_name="staff_users",
                                help_text=gettext_lazy("Scope of a Dean."))
    department = models.ForeignKey("departments.Department", null=True, blank=True, on_delete=models.SET_NULL,
                                   related_name="staff_users", help_text=gettext_lazy("Scope of a Department Head."))
    must_change_password = models.BooleanField(default=False)

    @property
    def display_name(self):
        return self.get_full_name() or self.username


class RolePermission(models.Model):
    """The permission matrix: which role may do what. Seeded with defaults, editable by the University Admin."""

    role = models.CharField(max_length=20, choices=User.Role.choices)
    codename = models.CharField(max_length=64)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["role", "codename"], name="uniq_role_permission")]
        ordering = ["role", "codename"]

    def __str__(self):
        return f"{self.role}:{self.codename}"


class LoginAttempt(models.Model):
    """Failed sign-ins, used for brute-force lockout (shared by all gunicorn workers via the DB)."""

    ip_address = models.GenericIPAddressField(null=True)
    username = models.CharField(max_length=150, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)


class SupportGrant(models.Model):
    """Permission given BY the university administrator to the platform's technical support, for a limited time.

    Without a grant nobody from the platform can see anything of this university. The code is shown once and only its hash is stored;
    it is single-use (the first redemption starts the session) and the session lives no longer than ``expires_at``. Everything the engineer
    opens is written to the audit log of THIS university.
    """

    created_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    reason = models.CharField(max_length=200)
    code_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    redeemed_at = models.DateTimeField(null=True, blank=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    engineer = models.CharField(max_length=150, blank=True)
    support_user = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"support grant #{self.pk} ({self.status})"

    @property
    def status(self):
        from django.utils import timezone

        if self.revoked_at:
            return "revoked"
        if self.ended_at:
            return "ended"
        if self.expires_at <= timezone.now():
            return "expired" if not self.redeemed_at else "ended"
        return "in_use" if self.redeemed_at else "pending"

    @property
    def is_live(self):
        return self.status in ("pending", "in_use")

    STATUS_LABELS = {"pending": gettext_lazy("Waiting for the engineer"), "in_use": gettext_lazy("Session in progress"), "ended": gettext_lazy("Ended"), "expired": gettext_lazy("Expired"), "revoked": gettext_lazy("Revoked")}

    @property
    def status_label(self):
        return self.STATUS_LABELS[self.status]
