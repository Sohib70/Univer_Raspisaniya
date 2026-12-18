import re

from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,29}$")
PHONE_RE = re.compile(r"^\+?[0-9][0-9 ()-]{6,24}$")


def validate_university_code(value):
    if not CODE_RE.match(value):
        raise ValidationError(_("Use 2-30 letters, digits, '-' or '_'."))


def validate_phone(value):
    if not PHONE_RE.match(value):
        raise ValidationError(_("Enter a valid phone number, e.g. +998 71 123 45 67."))
