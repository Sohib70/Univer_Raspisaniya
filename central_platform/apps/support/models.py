from django.conf import settings
from django.db import models


class SupportSession(models.Model):
    """Central's record that a platform engineer asked to enter ONE university (the university's own audit log records what they then did).

    The access code the university administrator gave is NEVER stored here - not even hashed: it is only forwarded, signed, inside the
    one-time link.
    """

    university = models.ForeignKey("universities.UniversityRegistry", on_delete=models.CASCADE, related_name="support_sessions")
    admin = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    admin_username = models.CharField(max_length=150)          # survives the deletion of the account
    reason = models.CharField(max_length=200)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at", "-id"]
