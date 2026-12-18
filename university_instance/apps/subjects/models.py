from django.db import models
from django.utils.translation import gettext_lazy


class Subject(models.Model):
    name = models.CharField(max_length=200)
    code = models.CharField(max_length=30, unique=True)
    department = models.ForeignKey("departments.Department", null=True, blank=True, on_delete=models.SET_NULL, related_name="subjects")
    credits = models.PositiveSmallIntegerField(default=3)
    lecture_hours = models.PositiveSmallIntegerField(default=0)
    practice_hours = models.PositiveSmallIntegerField(default=0)
    lab_hours = models.PositiveSmallIntegerField(default=0)
    lecture_room_type = models.ForeignKey("classrooms.RoomType", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                          help_text=gettext_lazy("Empty = any non-laboratory room"))
    practice_room_type = models.ForeignKey("classrooms.RoomType", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                           help_text=gettext_lazy("Empty = any non-laboratory room"))
    lab_room_type = models.ForeignKey("classrooms.RoomType", null=True, blank=True, on_delete=models.SET_NULL, related_name="+",
                                      help_text=gettext_lazy("Empty = any laboratory room"))
    lesson_pairs = models.PositiveSmallIntegerField(default=1, help_text=gettext_lazy("Duration of one session in lessons (1 or 2 consecutive 'para')"))
    lectures_per_week = models.PositiveSmallIntegerField(default=0, help_text=gettext_lazy("Default weekly lectures (lessons); pre-fills the curriculum"))
    practices_per_week = models.PositiveSmallIntegerField(default=0, help_text=gettext_lazy("Default weekly practice classes (lessons)"))
    labs_per_week = models.PositiveSmallIntegerField(default=0, help_text=gettext_lazy("Default weekly laboratory sessions (lessons)"))
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    @property
    def weekly_lessons(self):
        return self.lectures_per_week + self.practices_per_week + self.labs_per_week

    @property
    def total_hours(self):
        return self.lecture_hours + self.practice_hours + self.lab_hours

    def __str__(self):
        return f"{self.code} {self.name}"
