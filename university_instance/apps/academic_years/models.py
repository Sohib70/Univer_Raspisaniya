from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext as _, gettext_lazy


class AcademicYear(models.Model):
    name = models.CharField(max_length=20, unique=True, help_text=gettext_lazy("e.g. 2026-2027"))
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False)

    class Meta:
        ordering = ["-start_date"]

    def clean(self):
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError({"end_date": _("Must be after the start date.")})

    def __str__(self):
        return self.name


class Semester(models.Model):
    class Term(models.IntegerChoices):
        AUTUMN = 1, gettext_lazy("Autumn")
        SPRING = 2, gettext_lazy("Spring")

    academic_year = models.ForeignKey(AcademicYear, on_delete=models.CASCADE, related_name="semesters")
    term = models.PositiveSmallIntegerField(choices=Term.choices)
    start_date = models.DateField()
    end_date = models.DateField()
    is_current = models.BooleanField(default=False)

    class Meta:
        ordering = ["-academic_year__start_date", "term"]
        constraints = [models.UniqueConstraint(fields=["academic_year", "term"], name="uniq_semester_term")]

    def clean(self):
        if self.start_date and self.end_date and self.end_date <= self.start_date:
            raise ValidationError({"end_date": _("Must be after the start date.")})
        y = getattr(self, "academic_year", None) if self.academic_year_id else None
        if y and self.start_date and self.end_date and (self.start_date < y.start_date or self.end_date > y.end_date):
            raise ValidationError(_("The semester must lie within its academic year."))

    @property
    def weeks(self):
        return max(1, (self.end_date - self.start_date).days // 7)

    def __str__(self):
        return f"{self.academic_year.name} · {self.get_term_display()}"


class TimeSlot(models.Model):
    """One lesson ('para') of the day. Derived from InstanceSettings but individually editable."""

    number = models.PositiveSmallIntegerField(unique=True)
    start_time = models.TimeField()
    end_time = models.TimeField()

    class Meta:
        ordering = ["number"]

    def clean(self):
        if self.start_time and self.end_time and self.end_time <= self.start_time:
            raise ValidationError({"end_time": _("Must be after the start time.")})

    def __str__(self):
        return f"#{self.number} {self.start_time:%H:%M}-{self.end_time:%H:%M}"


class CalendarEvent(models.Model):
    class Kind(models.TextChoices):
        HOLIDAY = "holiday", gettext_lazy("Holiday")
        EXAM = "exam", gettext_lazy("Exam period")
        VACATION = "vacation", gettext_lazy("Vacation")
        OTHER = "other", gettext_lazy("Other")

    semester = models.ForeignKey(Semester, null=True, blank=True, on_delete=models.CASCADE, related_name="events")
    title = models.CharField(max_length=200)
    kind = models.CharField(max_length=10, choices=Kind.choices, default=Kind.OTHER)
    start_date = models.DateField()
    end_date = models.DateField()

    class Meta:
        ordering = ["start_date"]

    def clean(self):
        if self.start_date and self.end_date and self.end_date < self.start_date:
            raise ValidationError({"end_date": _("Cannot be before the start date.")})

    def __str__(self):
        return self.title
