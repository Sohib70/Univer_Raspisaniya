"""Campuses, buildings and the walking time between buildings."""
from django import forms

from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin

from .models import Building, BuildingTransfer, Campus
from django.utils.translation import gettext as _, gettext_lazy


class CampusForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Campus
        fields = ["name", "address"]


class BuildingForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Building
        fields = ["campus", "name", "code", "floors"]

    def clean_code(self):
        return self.cleaned_data["code"].strip().upper()

    def clean_floors(self):
        f = self.cleaned_data["floors"]
        if not 1 <= f <= 40:
            raise forms.ValidationError(_("Between 1 and 40 floors."))
        return f


class TransferForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = BuildingTransfer
        fields = ["from_building", "to_building", "minutes"]
        labels = {"minutes": gettext_lazy("Walking time (minutes)")}

    def clean_minutes(self):
        m = self.cleaned_data["minutes"]
        if m > 240:
            raise forms.ValidationError(_("That is more than four hours. Check the value."))
        return m


CAMPUS = Crud(
    key="campus", prefix="campuses", model=Campus, form_class=CampusForm, title=gettext_lazy("Campuses"), singular=gettext_lazy("campus"), icon="bi-buildings",
    subtitle=gettext_lazy("A university may have several campuses. Moving between campuses takes time the generator respects."),
    columns=[Column(gettext_lazy("Name"), "name"), Column(gettext_lazy("Address"), "address"), Column(gettext_lazy("Buildings"), lambda o: len(o.buildings.all()))],
    search_fields=["name", "address"], manage_perm="building.manage", prefetch=("buildings",),
)

BUILDING = Crud(
    key="building", prefix="buildings", model=Building, form_class=BuildingForm, title=gettext_lazy("Buildings"), singular=gettext_lazy("building"), icon="bi-building",
    subtitle=gettext_lazy("Buildings of each campus."),
    columns=[Column(gettext_lazy("Code"), "code", badge=True), Column(gettext_lazy("Name"), "name"), Column(gettext_lazy("Campus"), "campus.name"), Column(gettext_lazy("Floors"), "floors"),
             Column(gettext_lazy("Rooms"), lambda o: len(o.classrooms.all()))],
    search_fields=["name", "code", "campus__name"], manage_perm="building.manage", select_related=("campus",), prefetch=("classrooms",),
    filters=[Filter("campus", gettext_lazy("Campus"), "campus_id", lambda u: [(c.pk, c.name) for c in Campus.objects.all()])],
    header_links=[(gettext_lazy("Transfer times"), "transfer_list", "bi-arrows-move")],
)

TRANSFER = Crud(
    key="transfer", prefix="building-transfers", model=BuildingTransfer, form_class=TransferForm, title=gettext_lazy("Building transfer times"),
    singular=gettext_lazy("transfer time"), icon="bi-arrows-move",
    subtitle=gettext_lazy("Minutes needed to walk between two buildings (applies in both directions). Pairs not listed use the defaults from Settings."),
    columns=[Column(gettext_lazy("From"), "from_building"), Column(gettext_lazy("To"), "to_building"), Column(gettext_lazy("Minutes"), "minutes")],
    search_fields=["from_building__name", "to_building__name", "from_building__code", "to_building__code"], manage_perm="building.manage",
    select_related=("from_building", "to_building", "from_building__campus", "to_building__campus"),
    header_links=[(gettext_lazy("Buildings"), "building_list", "bi-building")],
)
