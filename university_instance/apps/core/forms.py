from django import forms

from . import scoping
from django.utils.translation import gettext_lazy


class BootstrapFormMixin:
    """Bootstrap classes on every widget + scope-restricted choice fields (a Dean cannot pick another faculty)."""

    def __init__(self, *args, user=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.user = user
        for name, f in self.fields.items():
            w = f.widget
            if isinstance(w, (forms.CheckboxInput,)):
                w.attrs["class"] = "form-check-input"
            elif isinstance(w, (forms.CheckboxSelectMultiple, forms.RadioSelect)):
                pass
            elif isinstance(w, (forms.Select, forms.SelectMultiple)):
                w.attrs["class"] = "form-select"
            elif isinstance(w, forms.FileInput):
                w.attrs["class"] = "form-control"
            else:
                w.attrs["class"] = "form-control"
            if user is not None and hasattr(f, "queryset") and f.queryset is not None:
                f.queryset = scoping.scoped(user, f.queryset)


    def restrict(self, name, queryset):
        """Replace a choice field's queryset and still apply the user's data scope (a Dean never sees foreign rows)."""
        self.fields[name].queryset = scoping.scoped(self.user, queryset) if self.user is not None else queryset

    def full_clean(self):
        super().full_clean()
        for name in self.errors:
            w = self.fields[name].widget if name in self.fields else None
            if w is not None and not isinstance(w, (forms.CheckboxSelectMultiple, forms.RadioSelect)):
                w.attrs["class"] = (w.attrs.get("class", "") + " is-invalid").strip()


class WeekdayField(forms.TypedMultipleChoiceField):
    """Weekdays as a list of ints stored in a JSONField."""

    def __init__(self, **kw):
        from .models import WEEKDAYS

        kw.setdefault("choices", WEEKDAYS)
        kw.setdefault("coerce", int)
        kw.setdefault("widget", forms.CheckboxSelectMultiple)
        super().__init__(**kw)


def date_widget():
    return forms.DateInput(format="%Y-%m-%d", attrs={"type": "date"})


def time_widget():
    return forms.TimeInput(format="%H:%M", attrs={"type": "time"})


class UniversityProfileForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        from .models import UniversityProfile

        model = UniversityProfile
        fields = ["name", "short_name", "region", "city", "address", "phone", "email", "logo"]

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if logo and hasattr(logo, "content_type"):      # a fresh upload (not the stored file)
            from .uploads import validate_image

            validate_image(logo)
        return logo


class SettingsForm(BootstrapFormMixin, forms.ModelForm):
    working_days = WeekdayField(label=gettext_lazy("Working days of the week"))
    rebuild_times = forms.BooleanField(required=False, initial=True, label=gettext_lazy("Rebuild the lesson times from these values"),
                                       help_text=gettext_lazy("Replaces the table under Lesson times. Untick to keep manual edits."))

    class Meta:
        from .models import InstanceSettings

        model = InstanceSettings
        fields = ["working_days", "lesson_start_time", "lesson_duration_minutes", "break_minutes", "slots_per_day", "long_break_after_slot",
                  "long_break_minutes", "default_building_transfer_minutes", "default_campus_transfer_minutes", "max_group_daily_lessons",
                  "max_parallel_same_subject_ratio"]
        widgets = {"lesson_start_time": forms.TimeInput(format="%H:%M", attrs={"type": "time"})}
        labels = {"lesson_start_time": gettext_lazy("First lesson starts"), "lesson_duration_minutes": gettext_lazy("Lesson length (minutes)"), "break_minutes": gettext_lazy("Short break (minutes)"),
                  "slots_per_day": gettext_lazy("Lessons per day"), "long_break_after_slot": gettext_lazy("Long break after lesson no."), "long_break_minutes": gettext_lazy("Long break (minutes)"),
                  "default_building_transfer_minutes": gettext_lazy("Walk between buildings (minutes)"), "default_campus_transfer_minutes": gettext_lazy("Travel between campuses (minutes)"),
                  "max_group_daily_lessons": gettext_lazy("Max lessons per group per day"), "max_parallel_same_subject_ratio": gettext_lazy("Max share of groups with the same subject at once")}
