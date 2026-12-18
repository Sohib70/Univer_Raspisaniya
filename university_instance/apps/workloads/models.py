from django.db import models
from django.utils.translation import gettext_lazy


class LessonRequirement(models.Model):
    """'Group(s) X must have subject Y, kind K, N sessions per week' - generated from the curriculum."""

    class Kind(models.TextChoices):
        LECTURE = "lecture", gettext_lazy("Lecture")
        PRACTICE = "practice", gettext_lazy("Practice")
        LAB = "lab", gettext_lazy("Laboratory")

    class Source(models.TextChoices):
        AUTO = "auto", gettext_lazy("From curriculum")
        MANUAL = "manual", gettext_lazy("Manual")

    semester = models.ForeignKey("academic_years.Semester", on_delete=models.CASCADE, related_name="requirements")
    curriculum_item = models.ForeignKey("curriculum.CurriculumItem", null=True, blank=True, on_delete=models.CASCADE, related_name="requirements")
    subject = models.ForeignKey("subjects.Subject", on_delete=models.PROTECT, related_name="requirements")
    kind = models.CharField(max_length=10, choices=Kind.choices)
    groups = models.ManyToManyField("groups.Group", related_name="requirements")
    sessions_per_week = models.PositiveSmallIntegerField(default=1)
    block_size = models.PositiveSmallIntegerField(default=1)
    source = models.CharField(max_length=6, choices=Source.choices, default=Source.AUTO)

    class Meta:
        ordering = ["subject__name", "kind", "id"]

    @property
    def lessons_per_week(self):
        return self.sessions_per_week * self.block_size

    def __str__(self):
        return f"{self.subject.code} {self.kind} x{self.sessions_per_week}"


class Workload(models.Model):
    """Which teacher teaches a requirement. Locked = chosen by a human; unlocked = proposed by the generator."""

    requirement = models.OneToOneField(LessonRequirement, on_delete=models.CASCADE, related_name="workload")
    teacher = models.ForeignKey("teachers.Teacher", on_delete=models.CASCADE, related_name="workloads")
    locked = models.BooleanField(default=False)

    class Meta:
        ordering = ["teacher__full_name"]
