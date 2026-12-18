"""Notification service: in-app bell + e-mail. A Telegram channel can be added as one more ``_deliver_*`` function.

Public API (stable - other apps call only these):

* ``notify(users, kind, title, message="", url="", email=True)``  -> list[Notification]
  (``title`` / ``message`` may be callables: they are evaluated once per recipient, in that person's language)
* ``users_for_groups(groups)`` / ``users_for_teachers(teachers)`` -> queryset of Users that should hear about a timetable change
* ``notify_generator_result(run)`` -> tells the person who started the run (and all schedule managers on failure)
"""
import logging

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from django.utils.translation import gettext as _

from apps.core.i18n import language_of

from .models import Notification

log = logging.getLogger(__name__)


def _email_text(title, message, url):
    base = f"https://{settings.ALLOWED_HOSTS[0]}" if settings.ALLOWED_HOSTS and "." in settings.ALLOWED_HOSTS[0] else ""
    return f"{title}\n\n{message}\n\n{base}{url}".strip()


def notify(users, kind, title, message="", url="", email=True):
    """Create one in-app notification per user (de-duplicated) and e-mail those who have an address.

    E-mail problems are logged and never break the calling transaction.
    """
    created = []
    seen = set()
    for user in users:
        if user is None or user.pk in seen or not user.is_active:
            continue
        seen.add(user.pk)
        with language_of(user):          # the text is written in the language of the person who will read it
            text_title = str(title() if callable(title) else title)
            text_message = str(message() if callable(message) else message)
        n = Notification.objects.create(user=user, kind=kind, title=text_title[:200], message=text_message, url=url[:300])
        created.append(n)
    if email and created:
        # after commit, so a rolled-back change never produces a mail
        transaction.on_commit(lambda ids=[n.pk for n in created]: _deliver_email(ids))
    return created


def _deliver_email(notification_ids):
    for n in Notification.objects.filter(pk__in=notification_ids, emailed_at__isnull=True).select_related("user"):
        if not n.user.email:
            continue
        try:
            send_mail(f"[{settings.UNIVERSITY_NAME}] {n.title}", _email_text(n.title, n.message, n.url),
                      None, [n.user.email], fail_silently=False)
            n.emailed_at = timezone.now()
            n.save(update_fields=["emailed_at"])
        except Exception:  # noqa: BLE001
            log.exception("could not e-mail notification %s", n.pk)


def users_for_groups(groups):
    """Students of the groups (via their linked account) - used when a timetable of those groups changes."""
    User = get_user_model()
    return User.objects.filter(student_profile__group__in=list(groups), is_active=True).distinct()


def users_for_teachers(teachers):
    User = get_user_model()
    return User.objects.filter(teacher_profile__in=list(teachers), is_active=True).distinct()


def schedule_managers():
    from apps.accounts.permissions import role_permissions  # noqa: F401  (documented dependency)
    from apps.accounts.models import RolePermission

    roles = RolePermission.objects.filter(codename="schedule.generate").values_list("role", flat=True)
    User = get_user_model()
    return User.objects.filter(is_active=True).filter(role__in=list(roles)) | User.objects.filter(is_active=True, is_superuser=True)


def notify_generator_result(run):
    """Called by the generator when a run ends. Failures go to every schedule manager, success to the starter."""
    from apps.optimization.models import ScheduleRun

    url = f"/generator/runs/{run.pk}/"
    if run.status == ScheduleRun.Status.FAILED or run.solver_status in ("INFEASIBLE", "UNKNOWN"):
        def title():
            return _("Generator finished with a problem: %(semester)s") % {"semester": run.semester}

        def message():
            return _("Run #%(pk)s ended with status %(status)s. %(unplaced)s lesson(s) could not be placed. Open the run for the conflict report.") % {
                "pk": run.pk, "status": run.solver_status or run.status, "unplaced": len(run.unplaced)}
        users = list(schedule_managers().distinct())
        return notify(users, Notification.Kind.GENERATOR_FAILED, title, message, url)

    def title():
        return _("Timetable generated: %(semester)s") % {"semester": run.semester}

    def message():
        return _("Run #%(pk)s produced %(lessons)s lessons (score %(score)s).") % {"pk": run.pk, "lessons": run.sessions_count, "score": run.objective_score}
    return notify([run.created_by] if run.created_by else [], Notification.Kind.GENERATOR_DONE, title, message, url)
