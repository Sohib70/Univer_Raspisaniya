"""Create the FIRST platform administrator from the environment, once. Used by the container entrypoint.

    PLATFORM_ADMIN_USERNAME / PLATFORM_ADMIN_EMAIL / PLATFORM_ADMIN_PASSWORD

* If any platform administrator already exists, nothing is done (an existing account is never touched, its password never reset).
* Without PLATFORM_ADMIN_PASSWORD nothing is done either and the command says how to create one by hand.
* The password is never printed. It is checked with Django's password validators before use.
"""
import os

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Create the first platform administrator from PLATFORM_ADMIN_* environment variables (only when none exists)."

    def handle(self, *args, **options):
        User = get_user_model()
        if User.objects.filter(is_superuser=True).exists() or User.objects.exists():
            self.stdout.write("platform administrator already exists - nothing to do")
            return
        username = (os.environ.get("PLATFORM_ADMIN_USERNAME") or "admin").strip()
        email = (os.environ.get("PLATFORM_ADMIN_EMAIL") or "").strip()
        password = os.environ.get("PLATFORM_ADMIN_PASSWORD") or ""
        if not password or password.startswith("CHANGE-ME"):
            self.stdout.write("no PLATFORM_ADMIN_PASSWORD set - create the first administrator with: "
                              "docker compose exec central-web python manage.py createsuperuser")
            return
        try:
            validate_password(password, User(username=username, email=email))
        except ValidationError as exc:
            raise CommandError("PLATFORM_ADMIN_PASSWORD is not acceptable: " + " ".join(exc.messages))
        User.objects.create_superuser(username=username, email=email, password=password)
        self.stdout.write(f"platform administrator '{username}' created (remove PLATFORM_ADMIN_PASSWORD from .env now)")
