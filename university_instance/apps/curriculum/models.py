from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext as _, gettext_lazy


class CurriculumItem(models.Model):
    """One subject in the curriculum of a programme/course for a semester."""

    semester = models.ForeignKey("academic_years.Semester", on_delete=models.CASCADE, related_name="curriculum_items")
    program = models.ForeignKey("departments.Program", on_delete=models.CASCADE, related_name="curriculum_items")
    course = models.PositiveSmallIntegerField(default=1)
    subject = models.ForeignKey("subjects.Subject", on_delete=models.PROTECT, related_name="curriculum_items")
    credits = models.PositiveSmallIntegerField(default=3)
    lecture_hours = models.PositiveSmallIntegerField(default=0, help_text=gettext_lazy("Per semester"))
    practice_hours = models.PositiveSmallIntegerField(default=0, help_text=gettext_lazy("Per semester"))
    lab_hours = models.PositiveSmallIntegerField(default=0, help_text=gettext_lazy("Per semester"))
    lectures_per_week = models.PositiveSmallIntegerField(default=0, help_text=gettext_lazy("Lessons ('para') per week"))
    practices_per_week = models.PositiveSmallIntegerField(default=0)
    labs_per_week = models.PositiveSmallIntegerField(default=0)
    lecture_block = models.PositiveSmallIntegerField(default=1, help_text=gettext_lazy("Consecutive lessons per lecture session (1 or 2)"))
    practice_block = models.PositiveSmallIntegerField(default=1)
    lab_block = models.PositiveSmallIntegerField(default=1)
    lecture_stream = models.BooleanField(default=False, help_text=gettext_lazy("Give one joint lecture to all groups of this programme and course"))

    class Meta:
        ordering = ["program__code", "course", "subject__name"]
        constraints = [models.UniqueConstraint(fields=["semester", "program", "course", "subject"], name="uniq_curriculum_item")]

    @property
    def weekly_lessons(self):
        return self.lectures_per_week + self.practices_per_week + self.labs_per_week

    def clean(self):
        for kind in ("lecture", "practice", "lab"):
            per, block = getattr(self, f"{kind}s_per_week"), getattr(self, f"{kind}_block")
            if block not in (1, 2):
                raise ValidationError({f"{kind}_block": _("Block size must be 1 or 2.")})
            if per % block:
                raise ValidationError({f"{kind}s_per_week": _("Must be a multiple of the block size (%(block)s).") % {"block": block}})
        if self.weekly_lessons == 0:
            raise ValidationError(_("At least one lecture, practice or lab per week is required."))
        if self.program_id and not 1 <= self.course <= max(self.program.years, 1):
            raise ValidationError({"course": _("This programme lasts %(years)s years.") % {"years": self.program.years}})

    def __str__(self):
        return f"{self.program.code} / {self.course} / {self.subject.code}"
