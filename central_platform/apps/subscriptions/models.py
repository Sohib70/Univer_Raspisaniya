from django.db import models
from django.utils import timezone
from django.utils.translation import gettext_lazy


class Subscription(models.Model):
    class Plan(models.TextChoices):
        TRIAL = "trial", gettext_lazy("Trial")
        STANDARD = "standard", gettext_lazy("Standard")
        PREMIUM = "premium", gettext_lazy("Premium")

    university = models.ForeignKey("universities.UniversityRegistry", on_delete=models.CASCADE, related_name="subscriptions")
    plan = models.CharField(max_length=10, choices=Plan.choices, default=Plan.TRIAL)
    starts_on = models.DateField(default=timezone.localdate)
    ends_on = models.DateField(null=True, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["-starts_on"]

    def __str__(self):
        return f"{self.university} / {self.plan}"
