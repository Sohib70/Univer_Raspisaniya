from django.db import models
from django.utils.translation import gettext_lazy


class Department(models.Model):
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=20, unique=True)
    faculty = models.ForeignKey("faculties.Faculty", on_delete=models.PROTECT, related_name="departments")
    head = models.ForeignKey("teachers.Teacher", null=True, blank=True, on_delete=models.SET_NULL, related_name="+")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["faculty__name", "name"]
        constraints = [models.UniqueConstraint(fields=["faculty", "name"], name="uniq_department_name_per_faculty")]

    def __str__(self):
        return self.name


class Program(models.Model):
    """A study programme / specialty ('yo'nalish') run by a department."""

    class Level(models.TextChoices):
        BACHELOR = "bachelor", gettext_lazy("Bachelor")
        MASTER = "master", gettext_lazy("Master")

    name = models.CharField(max_length=200)
    code = models.CharField(max_length=30, unique=True)
    department = models.ForeignKey(Department, on_delete=models.PROTECT, related_name="programs")
    level = models.CharField(max_length=10, choices=Level.choices, default=Level.BACHELOR)
    years = models.PositiveSmallIntegerField(default=4)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["code"]

    @property
    def faculty_id(self):
        return self.department.faculty_id

    def __str__(self):
        return f"{self.code} {self.name}"
