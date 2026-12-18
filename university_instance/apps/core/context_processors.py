from apps.accounts.permissions import user_permissions

from .models import UniversityProfile
from .navigation import build_nav


def shell(request):
    profile = UniversityProfile.objects.first()
    # Safe display name: a freshly provisioned instance has no profile row until the admin fills it in.
    label = (profile.short_name or profile.name) if profile else ""
    ctx = {"university": profile, "university_label": label or "UniSchedule"}
    ctx["support_grant"] = getattr(request, "support_grant", None)      # set by SupportSessionMiddleware for a platform engineer
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated:
        match = getattr(request, "resolver_match", None)
        current = match.url_name if match else ""
        ctx["nav"] = build_nav(user, current)
        ctx["user_perms"] = user_permissions(user)
        try:
            from apps.notifications.models import Notification

            ctx["unread_notifications"] = Notification.objects.filter(user=user, is_read=False).count()
        except Exception:  # noqa: BLE001 - never break a page because of the bell
            ctx["unread_notifications"] = 0
    return ctx
