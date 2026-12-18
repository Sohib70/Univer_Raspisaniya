"""Support access screens: the administrator's page, the entry point the central platform redirects to, and ending a session."""
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.conf import settings
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from apps.audit.models import AuditLog
from apps.audit.services import record
from apps.core.decorators import permission_required
from apps.core.utils import client_ip

from . import support
from .models import SupportGrant
from django.utils.translation import gettext as _


@permission_required("support.manage")
@require_GET
def support_manage(request):
    return render(request, "support/manage.html", {
        "title": _("Support access"), "grants": SupportGrant.objects.select_related("created_by")[:30], "durations": list(support.DURATIONS.items()),
        "new_code": request.session.pop("new_support_code", None), "configured": bool(settings.SUPPORT_SIGNING_KEY),
        "activity": AuditLog.objects.filter(action__startswith="support.").exclude(action="support.grant")[:15]})


@permission_required("support.manage")
@require_POST
def grant_create(request):
    try:
        __, code = support.create_grant(request.user, reason=request.POST.get("reason", ""), hours=request.POST.get("hours") or 0)
    except (support.SupportError, ValueError) as exc:
        messages.error(request, str(exc) if isinstance(exc, support.SupportError) else _("Choose how long support may look: 1, 4 or 24 hours."))
    else:
        request.session["new_support_code"] = code           # shown once on the next page view, never stored in plain text
    return redirect("support_manage")


@permission_required("support.manage")
@require_POST
def grant_revoke(request, pk):
    grant = get_object_or_404(SupportGrant, pk=pk)
    try:
        support.revoke(grant, request.user)
        messages.success(request, _("Support access ended."))
    except support.SupportError as exc:
        messages.error(request, str(exc))
    return redirect("support_manage")


@never_cache
def support_enter(request):
    """Where the central platform sends the engineer's browser. No sign-in needed: the signed one-time token IS the credential."""
    if request.method != "GET":
        return HttpResponseNotAllowed(["GET"])
    try:
        support.redeem(request, request.GET.get("token", ""))
    except support.InvalidToken as exc:
        record("support.denied", None, model="support", repr_=f"Rejected support link: {exc}"[:255], changes={"ip": client_ip(request)})
        resp = render(request, "support/invalid.html", {"title": _("Support link")}, status=403)
    else:
        resp = redirect("/")
    resp["Referrer-Policy"] = "no-referrer"
    resp["Cache-Control"] = "no-store"
    return resp


@login_required
@require_POST
def support_end(request):
    grant = support.active_grant(request) if request.user.role == "support" else None
    if grant is None:
        return redirect("home")
    support.end_session(grant)
    logout(request)
    messages.info(request, _("The support session has ended."))
    return redirect("login")
