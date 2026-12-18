"""Secure uploads: size cap, extension allow-list and a real image check (SVG is refused: it can carry scripts)."""
import os

from django.conf import settings
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _

ALLOWED_IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp"}


def validate_image(f):
    ext = os.path.splitext(f.name)[1].lower()
    if ext not in ALLOWED_IMAGE_EXT:
        raise ValidationError(_("Upload a PNG, JPG or WebP image."))
    if f.size > settings.MAX_UPLOAD_BYTES:
        raise ValidationError(_("The file is larger than %(value)s MB.") % {"value": settings.MAX_UPLOAD_BYTES // (1024 * 1024)})
    from PIL import Image

    try:
        f.seek(0)
        Image.open(f).verify()
    except Exception as exc:  # noqa: BLE001
        raise ValidationError(_("This file is not a valid image.")) from exc
    finally:
        f.seek(0)


def validate_excel(f):
    ext = os.path.splitext(f.name)[1].lower()
    if ext != ".xlsx":
        raise ValidationError(_("Upload an Excel .xlsx file."))
    if f.size > settings.MAX_UPLOAD_BYTES:
        raise ValidationError(_("The file is larger than %(value)s MB.") % {"value": settings.MAX_UPLOAD_BYTES // (1024 * 1024)})
    head = f.read(4)
    f.seek(0)
    if head[:2] != b"PK":      # .xlsx is a zip container
        raise ValidationError(_("This is not a valid .xlsx file."))
