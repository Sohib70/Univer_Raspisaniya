from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from apps.core.decorators import login_required_json

from .models import Notification
from django.utils.translation import gettext as _


@login_required
def notification_list(request):
    page = Paginator(Notification.objects.filter(user=request.user), 20).get_page(request.GET.get("page"))
    return render(request, "notifications.html", {"title": _("Notifications"), "page": page})


@login_required_json
@require_POST
def mark_read(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)      # only your own
    if not n.is_read:
        n.is_read = True
        n.save(update_fields=["is_read"])
    return JsonResponse({"ok": True, "message": _("Marked as read."), "reload": False})


@login_required_json
@require_POST
def mark_all_read(request):
    count = Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return JsonResponse({"ok": True, "message": _("%(count)s notification(s) marked as read.") % {"count": count}})
