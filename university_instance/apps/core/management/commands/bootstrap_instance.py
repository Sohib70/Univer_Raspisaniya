import os

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from apps.core.models import UniversityProfile
from django.utils.translation import gettext as _


class Command(BaseCommand):
    help = "Idempotently create the university profile and its first administrator. Password comes from INSTANCE_ADMIN_PASSWORD."

    def add_arguments(self, parser):
        parser.add_argument("--admin-email", required=True)
        parser.add_argument("--admin-name", required=True)
        parser.add_argument("--admin-phone", default="")

    @transaction.atomic
    def handle(self, *args, **o):
        password = os.environ.get("INSTANCE_ADMIN_PASSWORD")
        if not password:
            raise CommandError(_("INSTANCE_ADMIN_PASSWORD is not set"))
        UniversityProfile.objects.update_or_create(slug=settings.UNIVERSITY_SLUG, defaults={"name": settings.UNIVERSITY_NAME})
        User = get_user_model()
        first, __, last = o["admin_name"].partition(" ")
        user, created = User.objects.get_or_create(username=o["admin_email"], defaults={
            "email": o["admin_email"], "first_name": first, "last_name": last, "phone": o["admin_phone"],
            "role": User.Role.UNIVERSITY_ADMIN, "is_staff": True, "is_superuser": True})
        user.set_password(password)  # idempotent: a retry re-applies the same initial password
        user.save()
        self.stdout.write(f"admin {'created' if created else 'updated'}")  # never prints the password
