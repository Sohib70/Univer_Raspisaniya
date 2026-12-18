from datetime import time

from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext_lazy, gettext as _

WEEKDAYS = [(0, gettext_lazy("Monday")), (1, gettext_lazy("Tuesday")), (2, gettext_lazy("Wednesday")), (3, gettext_lazy("Thursday")),
            (4, gettext_lazy("Friday")), (5, gettext_lazy("Saturday")), (6, gettext_lazy("Sunday"))]
WEEKDAY_NAMES = dict(WEEKDAYS)
WEEKDAY_SHORT = {0: gettext_lazy("Mon"), 1: gettext_lazy("Tue"), 2: gettext_lazy("Wed"), 3: gettext_lazy("Thu"), 4: gettext_lazy("Fri"),
                 5: gettext_lazy("Sat"), 6: gettext_lazy("Sun")}


def default_working_days():
    return [0, 1, 2, 3, 4, 5]


class UniversityProfile(models.Model):
    """Single-row profile of THIS instance's university."""

    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=255)
    short_name = models.CharField(max_length=60, blank=True)
    region = models.CharField(max_length=100, blank=True)
    city = models.CharField(max_length=100, blank=True)
    address = models.CharField(max_length=255, blank=True)
    phone = models.CharField(max_length=30, blank=True)
    email = models.EmailField(blank=True)
    logo = models.ImageField(upload_to="logos/", blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class InstanceSettings(models.Model):
    """Single-row configuration: working week, lesson ('para') grid and generator defaults."""

    working_days = models.JSONField(default=default_working_days, help_text=gettext_lazy("Weekday numbers, 0 = Monday"))
    lesson_start_time = models.TimeField(default=time(8, 30))
    lesson_duration_minutes = models.PositiveSmallIntegerField(default=80)
    break_minutes = models.PositiveSmallIntegerField(default=10)
    slots_per_day = models.PositiveSmallIntegerField(default=6)
    long_break_after_slot = models.PositiveSmallIntegerField(null=True, blank=True, default=3)
    long_break_minutes = models.PositiveSmallIntegerField(default=40)
    default_building_transfer_minutes = models.PositiveSmallIntegerField(default=5)
    default_campus_transfer_minutes = models.PositiveSmallIntegerField(default=30)
    max_group_daily_lessons = models.PositiveSmallIntegerField(default=6, help_text=gettext_lazy("Hard cap of lessons per group per day"))
    max_parallel_same_subject_ratio = models.FloatField(default=0.5,
                                                       help_text=gettext_lazy("Max share of a subject's groups that may have it at the same time"))

    class Meta:
        verbose_name_plural = gettext_lazy("instance settings")

    def clean(self):
        days = self.working_days
        if not isinstance(days, list) or not days or any(d not in range(7) for d in days) or len(set(days)) != len(days):
            raise ValidationError({"working_days": _("Choose at least one weekday.")})
        if not 1 <= self.slots_per_day <= 12:
            raise ValidationError({"slots_per_day": _("Between 1 and 12 lessons per day.")})
        if self.long_break_after_slot is not None and not 1 <= self.long_break_after_slot < self.slots_per_day:
            raise ValidationError({"long_break_after_slot": _("Must fall between two lessons of the day.")})
        if not 0 < self.max_parallel_same_subject_ratio <= 1:
            raise ValidationError({"max_parallel_same_subject_ratio": _("Between 0 (exclusive) and 1.")})

    @classmethod
    def load(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj
