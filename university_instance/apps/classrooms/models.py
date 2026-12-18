from django.db import models

from apps.core.models import WEEKDAYS
from django.utils.translation import gettext_lazy


class RoomType(models.Model):
    name = models.CharField(max_length=100, unique=True)
    is_lab = models.BooleanField(default=False, help_text=gettext_lazy("Rooms of this type can host laboratory sessions"))

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Classroom(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", gettext_lazy("Active")
        MAINTENANCE = "maintenance", gettext_lazy("Under maintenance")

    building = models.ForeignKey("buildings.Building", on_delete=models.PROTECT, related_name="classrooms")
    number = models.CharField(max_length=20)
    floor = models.SmallIntegerField(default=1)
    capacity = models.PositiveSmallIntegerField()
    room_type = models.ForeignKey(RoomType, on_delete=models.PROTECT, related_name="classrooms")
    equipment = models.CharField(max_length=300, blank=True, help_text=gettext_lazy("Comma separated: projector, computers, ..."))
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE, db_index=True)

    class Meta:
        ordering = ["building__code", "number"]
        constraints = [models.UniqueConstraint(fields=["building", "number"], name="uniq_room_number_per_building")]

    @property
    def is_lab(self):
        return self.room_type.is_lab

    def __str__(self):
        return f"{self.building.code}-{self.number}"


class ClassroomUnavailability(models.Model):
    classroom = models.ForeignKey(Classroom, on_delete=models.CASCADE, related_name="unavailable_slots")
    weekday = models.PositiveSmallIntegerField(choices=WEEKDAYS)
    slot_number = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["classroom", "weekday", "slot_number"], name="uniq_room_unavailable")]
