"""Room types and classrooms."""
from django import forms
from django.urls import reverse

from apps.buildings.models import Building
from apps.core.availability import AvailabilityConfig, build_view
from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin

from .models import Classroom, ClassroomUnavailability, RoomType
from django.utils.translation import gettext as _, gettext_lazy


class RoomTypeForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = RoomType
        fields = ["name", "is_lab"]
        labels = {"is_lab": gettext_lazy("Laboratory (can host lab sessions)")}


class ClassroomForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Classroom
        fields = ["building", "number", "floor", "capacity", "room_type", "equipment", "status"]

    def clean_capacity(self):
        c = self.cleaned_data["capacity"]
        if not 1 <= c <= 1000:
            raise forms.ValidationError(_("Capacity must be between 1 and 1000."))
        return c

    def clean(self):
        data = super().clean()
        b, floor = data.get("building"), data.get("floor")
        if b and floor is not None and not 0 <= floor <= b.floors:
            self.add_error("floor", _("%(name)s has %(floors)s floor(s).") % {"name": b.name, "floors": b.floors})
        return data


ROOMTYPE = Crud(
    key="roomtype", prefix="room-types", model=RoomType, form_class=RoomTypeForm, title=gettext_lazy("Room types"), singular=gettext_lazy("room type"), icon="bi-tags",
    subtitle=gettext_lazy("Subjects ask for a room type; laboratory sessions can only use rooms of a laboratory type."),
    columns=[Column(gettext_lazy("Name"), "name"), Column(gettext_lazy("Laboratory"), "is_lab", boolean=True), Column(gettext_lazy("Rooms"), lambda o: o.classrooms.count())],
    search_fields=["name"], manage_perm="classroom.manage",
    header_links=[(gettext_lazy("Classrooms"), "classroom_list", "bi-door-open")],
)

CLASSROOM = Crud(
    key="classroom", prefix="classrooms", model=Classroom, form_class=ClassroomForm, title=gettext_lazy("Classrooms"), singular=gettext_lazy("classroom"), icon="bi-door-open",
    subtitle=gettext_lazy("Rooms the generator may use. Use the clock button to mark times a room is not available."),
    columns=[Column(gettext_lazy("Room"), lambda o: str(o), badge=True), Column(gettext_lazy("Building"), "building.name"), Column(gettext_lazy("Floor"), "floor"),
             Column(gettext_lazy("Capacity"), "capacity"), Column(gettext_lazy("Type"), "room_type.name"), Column(gettext_lazy("Equipment"), "equipment"), Column(gettext_lazy("Status"), "status")],
    search_fields=["number", "building__name", "building__code", "equipment", "room_type__name"], manage_perm="classroom.manage",
    select_related=("building", "building__campus", "room_type"),
    filters=[Filter("building", gettext_lazy("Building"), "building_id", lambda u: [(b.pk, b.name) for b in Building.objects.all()]),
             Filter("type", gettext_lazy("Type"), "room_type_id", lambda u: [(t.pk, t.name) for t in RoomType.objects.all()]),
             Filter("status", gettext_lazy("Status"), "status", Classroom.Status.choices)],
    header_links=[(gettext_lazy("Room types"), "roomtype_list", "bi-tags")],
    row_links=[(gettext_lazy("Availability"), "bi-clock-history", lambda o: reverse("classroom_availability", args=[o.pk]))],
)

AVAILABILITY = AvailabilityConfig(
    key="classroom_availability", owner_model=Classroom, slot_model=ClassroomUnavailability, owner_field="classroom",
    manage_perm="classroom.manage", title=gettext_lazy("Availability of room"), back_url_name="classroom_list",
    kinds=(("unavailable", gettext_lazy("Not available"), "danger"),), hint=gettext_lazy("Mark the lessons in which this room cannot be used."))
availability_view = build_view(AVAILABILITY)
