from django.core.exceptions import ValidationError
from django.db import models
from django.utils.translation import gettext as _, gettext_lazy


class Campus(models.Model):
    name = models.CharField(max_length=150, unique=True)
    address = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = gettext_lazy("campuses")

    def __str__(self):
        return self.name


class Building(models.Model):
    campus = models.ForeignKey(Campus, on_delete=models.PROTECT, related_name="buildings")
    name = models.CharField(max_length=150)
    code = models.CharField(max_length=20)
    floors = models.PositiveSmallIntegerField(default=1)

    class Meta:
        ordering = ["campus__name", "code"]
        constraints = [models.UniqueConstraint(fields=["campus", "code"], name="uniq_building_code_per_campus")]

    def __str__(self):
        return f"{self.name} ({self.code})"


class BuildingTransfer(models.Model):
    """Minutes needed to walk from one building to another (applied in both directions)."""

    from_building = models.ForeignKey(Building, on_delete=models.CASCADE, related_name="transfers_out")
    to_building = models.ForeignKey(Building, on_delete=models.CASCADE, related_name="transfers_in")
    minutes = models.PositiveSmallIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=["from_building", "to_building"], name="uniq_building_transfer")]

    def clean(self):
        if self.from_building_id and self.from_building_id == self.to_building_id:
            raise ValidationError(_("A building cannot transfer to itself."))
        if self.from_building_id and self.to_building_id and BuildingTransfer.objects.filter(
                from_building_id=self.to_building_id, to_building_id=self.from_building_id).exclude(pk=self.pk).exists():
            raise ValidationError(_("The reverse direction is already defined (transfer times are symmetric)."))

    def __str__(self):
        return f"{self.from_building} ↔ {self.to_building}: {self.minutes} min"
