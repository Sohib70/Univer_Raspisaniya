"""Subscriptions of universities and their enforcement.

A university has a history of ``Subscription`` rows; at most ONE is ``is_active`` (the current one). The state is computed from
today's date, never stored, so it cannot go stale:

``active``    no end date, or ends in more than SUBSCRIPTION_WARN_DAYS days
``expiring``  ends within SUBSCRIPTION_WARN_DAYS days
``grace``     ended, but not more than SUBSCRIPTION_GRACE_DAYS ago (still working, the administrator is warned)
``expired``   ended more than SUBSCRIPTION_GRACE_DAYS ago  → the nightly job suspends the university (if SUBSCRIPTION_ENFORCE=1)
``none``      no current subscription row at all (treated like expired)

A university suspended BY the job (``suspended_by == "subscription"``) is activated again by the job as soon as it is renewed.
One suspended by a person stays suspended until a person activates it.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.instance_manager import services as instances
from apps.universities.models import UniversityRegistry

from .models import Subscription
from django.utils.translation import gettext as _, gettext_lazy

log = logging.getLogger(__name__)
ACTIVE, EXPIRING, GRACE, EXPIRED, NONE = "active", "expiring", "grace", "expired", "none"
STATE_LABEL = {ACTIVE: gettext_lazy("Active"), EXPIRING: gettext_lazy("Expiring soon"), GRACE: gettext_lazy("Expired - grace period"),
               EXPIRED: gettext_lazy("Expired"), NONE: gettext_lazy("No subscription")}
STATE_TONE = {ACTIVE: "success", EXPIRING: "warning", GRACE: "warning", EXPIRED: "danger", NONE: "danger"}


class SubscriptionError(Exception):
    """Message safe to show to the platform admin."""


def today() -> date:
    return timezone.localdate()


def current(university) -> Subscription | None:
    return university.subscriptions.filter(is_active=True).order_by("-starts_on", "-id").first()


def state_of(sub: Subscription | None, on: date | None = None) -> tuple[str, int | None]:
    """(state, days_left). ``days_left`` is negative once ended and None without an end date."""
    on = on or today()
    if sub is None or not sub.is_active:
        return NONE, None
    if sub.ends_on is None:
        return ACTIVE, None
    left = (sub.ends_on - on).days
    if left < 0:
        return (GRACE if -left <= settings.SUBSCRIPTION_GRACE_DAYS else EXPIRED), left
    return (EXPIRING if left <= settings.SUBSCRIPTION_WARN_DAYS else ACTIVE), left


def describe(university, on: date | None = None) -> dict:
    sub = current(university)
    state, left = state_of(sub, on)
    return {"subscription": sub, "state": state, "label": STATE_LABEL[state], "tone": STATE_TONE[state], "days_left": left}


def start_trial(university) -> Subscription:
    ends = today() + timedelta(days=settings.SUBSCRIPTION_TRIAL_DAYS) if settings.SUBSCRIPTION_TRIAL_DAYS > 0 else None
    return Subscription.objects.create(university=university, plan=Subscription.Plan.TRIAL, ends_on=ends)


@transaction.atomic
def change(university, *, plan, ends_on, user=None, request=None) -> Subscription:
    """Start a new current subscription (the previous one stays in the history, deactivated)."""
    if plan not in Subscription.Plan.values:
        raise SubscriptionError(_("Unknown plan."))
    if plan == Subscription.Plan.TRIAL and ends_on is None:
        raise SubscriptionError(_("A trial needs an end date."))
    if ends_on is not None and ends_on < today() - timedelta(days=365 * 5):
        raise SubscriptionError(_("The end date is too far in the past."))
    UniversityRegistry.objects.select_for_update().get(pk=university.pk)
    old = current(university)
    starts = today()
    if ends_on is not None and ends_on < starts:
        starts = ends_on
    university.subscriptions.filter(is_active=True).update(is_active=False)
    new = Subscription.objects.create(university=university, plan=plan, starts_on=starts, ends_on=ends_on)
    record("subscription.change", actor=user, request=request, target=university.slug, plan=plan,
           ends_on=str(ends_on) if ends_on else "none", previous=f"{old.plan} until {old.ends_on or 'no end'}" if old else "none")
    return new


def extend(university, days, *, user=None, request=None) -> Subscription:
    """Renew: ``days`` more, counted from the current end (or from today if it has already ended / has no end)."""
    if not 1 <= int(days) <= 3660:
        raise SubscriptionError(_("Choose between 1 and 3660 days."))
    sub = current(university)
    plan = sub.plan if sub else Subscription.Plan.STANDARD
    base = max(sub.ends_on, today()) if sub and sub.ends_on else today()
    return change(university, plan=plan, ends_on=base + timedelta(days=int(days)), user=user, request=request)


def expiring(days=None):
    """Universities whose current subscription ends within ``days`` days (or already ended), soonest first."""
    days = settings.SUBSCRIPTION_WARN_DAYS if days is None else days
    limit = today() + timedelta(days=days)
    rows = []
    for sub in (Subscription.objects.filter(is_active=True, ends_on__lte=limit).select_related("university")
                .exclude(university__status=UniversityRegistry.Status.FAILED).order_by("ends_on")):
        state, left = state_of(sub)
        rows.append({"university": sub.university, "subscription": sub, "state": state, "label": STATE_LABEL[state],
                     "tone": STATE_TONE[state], "days_left": left})
    return rows


def enforce(on: date | None = None, *, apply: bool | None = None) -> dict:
    """The nightly job. Suspends active universities whose subscription expired beyond the grace period and re-activates
    those it suspended earlier once they are renewed. ``apply`` defaults to ``settings.SUBSCRIPTION_ENFORCE``: when off,
    the job only reports what it would do. One failing university never stops the others."""
    apply = settings.SUBSCRIPTION_ENFORCE if apply is None else apply
    result = {"applied": apply, "suspended": [], "activated": [], "warnings": [], "errors": []}
    for uni in UniversityRegistry.objects.select_related("instance"):
        info = describe(uni, on)
        state = info["state"]
        if state in (EXPIRING, GRACE):
            result["warnings"].append(uni.slug)
        try:
            if uni.status == UniversityRegistry.Status.ACTIVE and state in (EXPIRED, NONE) and getattr(uni, "instance", None):
                if apply:
                    instances.suspend(uni, reason="subscription expired", by="subscription")
                result["suspended"].append(uni.slug)
            elif (uni.status == UniversityRegistry.Status.SUSPENDED and uni.suspended_by == "subscription"
                  and state in (ACTIVE, EXPIRING, GRACE) and getattr(uni, "instance", None)):
                if apply:
                    instances.activate(uni)
                result["activated"].append(uni.slug)
        except Exception as exc:  # noqa: BLE001
            log.warning("subscription enforcement for %s failed: %s", uni.slug, exc)
            result["errors"].append(f"{uni.slug}: {exc}")
    if result["suspended"] or result["activated"] or result["errors"]:
        record("subscription.enforce", target="platform", applied=apply, suspended=result["suspended"], activated=result["activated"],
               errors=result["errors"][:5])
    return result
