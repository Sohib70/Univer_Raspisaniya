from django.db import models
from django.utils.translation import gettext_lazy

# Not the platform's own LANGUAGES setting: the languages an INSTANCE can be started in. Each name is written in its own language.
LANGUAGE_CHOICES = [("uz", "Oʻzbekcha"), ("ru", "Русский"), ("en", "English")]


class UniversityRegistry(models.Model):
    class Type(models.TextChoices):
        STATE = "state", gettext_lazy("State")
        PRIVATE = "private", gettext_lazy("Non-state (private)")
        FOREIGN = "foreign", gettext_lazy("Foreign")

    class Status(models.TextChoices):
        PENDING = "pending", gettext_lazy("Pending")
        PROVISIONING = "provisioning", gettext_lazy("Provisioning")
        ACTIVE = "active", gettext_lazy("Active")
        SUSPENDED = "suspended", gettext_lazy("Suspended")
        FAILED = "failed", gettext_lazy("Provisioning failed")

    full_name = models.CharField(max_length=255)
    short_name = models.CharField(max_length=60)
    code = models.CharField(max_length=30, unique=True)
    slug = models.SlugField(max_length=40, unique=True, editable=False)
    university_type = models.CharField(max_length=10, choices=Type.choices)
    region = models.CharField(max_length=100)
    city = models.CharField(max_length=100)
    address = models.CharField(max_length=255)
    phone = models.CharField(max_length=30)
    email = models.EmailField()
    logo = models.ImageField(upload_to="logos/", blank=True)
    admin_full_name = models.CharField(max_length=200)
    admin_email = models.EmailField()
    admin_phone = models.CharField(max_length=30)
    status = models.CharField(max_length=15, choices=Status.choices, default=Status.PENDING, db_index=True)
    # Who suspended it: "admin" (a person, only a person lifts it) or "subscription" (the nightly job, lifted automatically once renewed).
    suspended_by = models.CharField(max_length=15, blank=True, default="")
    language = models.CharField(max_length=5, choices=LANGUAGE_CHOICES, default="uz", help_text=gettext_lazy(
        "The language the university's users see by default. Every person can still switch it for themselves."))
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name_plural = gettext_lazy("university registry")

    def __str__(self):
        return self.short_name
