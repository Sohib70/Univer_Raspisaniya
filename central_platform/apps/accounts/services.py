from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from .models import LoginAttempt


def _window():
    return timezone.now() - timedelta(minutes=settings.LOGIN_LOCK_MINUTES)


def is_locked_out(username, ip):
    recent = LoginAttempt.objects.filter(created_at__gte=_window())
    return (recent.filter(username=username.lower()).count() >= settings.LOGIN_MAX_FAILURES
            or bool(ip and recent.filter(ip_address=ip).count() >= settings.LOGIN_MAX_FAILURES * 4))


def register_failure(username, ip):
    LoginAttempt.objects.create(username=username.lower()[:150], ip_address=ip)
    LoginAttempt.objects.filter(created_at__lt=timezone.now() - timedelta(days=1)).delete()


def clear_failures(username):
    LoginAttempt.objects.filter(username=username.lower()).delete()
