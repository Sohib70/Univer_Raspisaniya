from django import forms
from django.conf import settings

from .models import UniversityRegistry
from .validators import validate_phone, validate_university_code
from django.utils.translation import gettext as _


class UniversityRegistrationForm(forms.ModelForm):
    class Meta:
        model = UniversityRegistry
        fields = [
            "full_name", "short_name", "code", "university_type", "region", "city", "address",
            "phone", "email", "logo", "admin_full_name", "admin_email", "admin_phone", "language",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name, f in self.fields.items():
            f.widget.attrs["class"] = "form-select" if isinstance(f.widget, forms.Select) else "form-control"
        self.fields["language"].initial = settings.INSTANCE_DEFAULT_LANGUAGE
        self.fields["language"].required = False                  # programmatic callers may omit it: clean_language fills the default
        self.fields["code"].validators.append(validate_university_code)
        self.fields["phone"].validators.append(validate_phone)
        self.fields["admin_phone"].validators.append(validate_phone)

    def clean_language(self):
        return self.cleaned_data.get("language") or settings.INSTANCE_DEFAULT_LANGUAGE

    def clean_code(self):
        code = self.cleaned_data["code"].strip()
        if UniversityRegistry.objects.filter(code__iexact=code).exists():
            raise forms.ValidationError(_("A university with this code already exists."))
        return code

    def clean_logo(self):
        logo = self.cleaned_data.get("logo")
        if logo and logo.size > 2 * 1024 * 1024:
            raise forms.ValidationError(_("Logo must be at most 2 MB."))
        return logo
