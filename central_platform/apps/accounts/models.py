from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils.translation import gettext_lazy


class PlatformAdmin(AbstractUser):
    """Staff of the central platform. Distinct from any university's users."""
    class Meta:
        verbose_name = gettext_lazy("platform admin")


class LoginAttempt(models.Model):
    """Failed sign-ins, the basis of the brute-force lockout (kept in the database so every gunicorn worker sees the same count)."""

    username = models.CharField(max_length=150, db_index=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
