"""Machine-to-machine endpoint for the central platform: aggregate COUNTS only (no names, no e-mails, no academic content).

Authenticated by an HMAC over ``stats:<slug>:<unix time>`` with the instance's own ``SUPPORT_SIGNING_KEY`` (the key only central and this instance
know), valid for 60 seconds. Without a valid signature the endpoint answers 404, as if it did not exist. nginx must not publish ``/internal/``
(central reaches the instance directly); the signature is the second lock, not the only one.
"""
import hashlib
import hmac
import time
from datetime import timedelta

from django.conf import settings
from django.db.models import Count
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET

MAX_SKEW = 60


def stats_signature(key, slug, ts):
    return hmac.new(key.encode(), f"stats:{slug}:{ts}".encode(), hashlib.sha256).hexdigest()


def _authentic(request):
    key = settings.SUPPORT_SIGNING_KEY
    if not key:
        return False
    try:
        ts = int(request.headers.get("X-Stats-Time", ""))
    except ValueError:
        return False
    if abs(time.time() - ts) > MAX_SKEW:
        return False
    return hmac.compare_digest(stats_signature(key, settings.UNIVERSITY_SLUG, ts), request.headers.get("X-Stats-Signature", ""))


def collect():
    from django.contrib.auth import get_user_model

    from apps.groups.models import Group
    from apps.scheduling.models import ScheduleVersion
    from apps.students.models import Student
    from apps.teachers.models import Teacher

    users = get_user_model().objects.exclude(role="support")            # the temporary identity of a support engineer is not a user of the university
    since = timezone.now() - timedelta(days=30)
    by_role = {r["role"]: r["n"] for r in users.values("role").annotate(n=Count("id"))}
    return {
        "university": settings.UNIVERSITY_SLUG, "version": settings.CODE_VERSION,
        "users": {"total": users.count(), "active": users.filter(is_active=True).count(), "signed_in_30d": users.filter(last_login__gte=since).count(),
                  "by_role": by_role},
        "teachers": Teacher.objects.count(), "students": Student.objects.count(), "groups": Group.objects.count(),
        "published_timetable": ScheduleVersion.objects.filter(status="published").exists(),
    }


@never_cache
@require_GET
def internal_stats(request):
    if not _authentic(request):
        raise Http404
    return JsonResponse(collect())
