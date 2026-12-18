"""Input of the generator start card. One form is used by the pre-check and by the real start so they can never disagree."""
from django import forms

from apps.academic_years.models import Semester
from apps.groups.models import Group

from .services import MAX_TIME_LIMIT, MAX_VARIANTS
from django.utils.translation import gettext as _, gettext_lazy, gettext_noop

from apps.core.i18n import lazy_fmt


class StartForm(forms.Form):
    semester = forms.ModelChoiceField(Semester.objects.all(), error_messages={"required": gettext_lazy("Choose a semester."),
                                                                              "invalid_choice": gettext_lazy("Unknown semester.")})
    scope = forms.ChoiceField(choices=[("all", gettext_lazy("All groups")), ("selected", gettext_lazy("Selected groups"))], initial="all")
    groups = forms.ModelMultipleChoiceField(Group.objects.all(), required=False,
                                            error_messages={"invalid_choice": gettext_lazy("Unknown group in the selection."),
                                                            "invalid_pk_value": gettext_lazy("Unknown group in the selection.")})
    time_limit = forms.IntegerField(min_value=5, max_value=MAX_TIME_LIMIT, initial=60,
                                    error_messages={"required": gettext_lazy("Enter the calculation time in seconds."),
                                                    "invalid": gettext_lazy("The calculation time must be a whole number of seconds."),
                                                    "min_value": gettext_lazy("The calculation time must be at least 5 seconds."),
                                                    "max_value": lazy_fmt(gettext_noop("The calculation time cannot exceed %(max)s seconds."), max=MAX_TIME_LIMIT)})
    variants = forms.IntegerField(min_value=1, max_value=MAX_VARIANTS, initial=1,
                                  error_messages={"required": gettext_lazy("Choose the number of variants."),
                                                  "invalid": gettext_lazy("Choose the number of variants."),
                                                  "min_value": lazy_fmt(gettext_noop("Choose between 1 and %(max)s variants."), max=MAX_VARIANTS),
                                                  "max_value": lazy_fmt(gettext_noop("Choose between 1 and %(max)s variants."), max=MAX_VARIANTS)})
    seed = forms.IntegerField(required=False, min_value=0, max_value=2_000_000_000, initial=1)

    def clean(self):
        data = super().clean()
        if data.get("scope") == "selected" and not data.get("groups") and "groups" not in self.errors:
            self.add_error("groups", _("Select at least one group, or schedule all groups."))
        return data

    @property
    def group_ids(self):
        """``None`` = every group of the semester (a full run), else the selected group ids."""
        if self.cleaned_data.get("scope") != "selected":
            return None
        return sorted(g.pk for g in self.cleaned_data["groups"])

    def first_error(self):
        for errs in self.errors.values():
            return errs[0]
        return _("Check the form.")
