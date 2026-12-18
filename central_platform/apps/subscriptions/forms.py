from django import forms

from .models import Subscription
from django.utils.translation import gettext_lazy


class ChangeForm(forms.Form):
    plan = forms.ChoiceField(choices=Subscription.Plan.choices)
    ends_on = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}), help_text=gettext_lazy("Leave empty for no end date."))


class ExtendForm(forms.Form):
    days = forms.IntegerField(min_value=1, max_value=3660)
