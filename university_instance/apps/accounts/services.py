import secrets
import string
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record

from .models import LoginAttempt

MAX_FAILURES = 5
WINDOW = timedelta(minutes=10)


def generate_password(length=14):
    alphabet = string.ascii_letters + string.digits
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
            return pw


@transaction.atomic
def create_user(*, username, password=None, must_change=True, **fields):
    """Returns (user, plaintext_password_or_None). The plaintext is only returned when we generated it."""
    User = get_user_model()
    generated = None
    if not password:
        password = generated = generate_password()
    user = User(username=username, must_change_password=must_change, **fields)
    user.set_password(password)
    user.save()
    record("user.create", user, changes={"role": user.role})
    return user, generated


@transaction.atomic
def reset_password(user):
    pw = generate_password()
    user.set_password(pw)
    user.must_change_password = True
    user.save(update_fields=["password", "must_change_password"])
    record("user.reset_password", user)
    return pw


def is_locked_out(username, ip):
    since = timezone.now() - WINDOW
    q = LoginAttempt.objects.filter(created_at__gte=since)
    return q.filter(username=username.lower()).count() >= MAX_FAILURES or (ip and q.filter(ip_address=ip).count() >= MAX_FAILURES * 4)


def register_failure(username, ip):
    LoginAttempt.objects.create(username=username.lower(), ip_address=ip)
    LoginAttempt.objects.filter(created_at__lt=timezone.now() - timedelta(days=1)).delete()


def clear_failures(username):
    LoginAttempt.objects.filter(username=username.lower()).delete()
