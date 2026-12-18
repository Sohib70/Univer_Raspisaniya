from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.universities.models import UniversityRegistry

from . import services


def _uni(slug):
    return get_object_or_404(UniversityRegistry.objects.select_related("instance"), slug=slug)


@login_required
@require_GET
def support_page(request, slug):
    uni = _uni(slug)
    resp = render(request, "central/support.html", {"uni": uni, "sessions": uni.support_sessions.all()[:20],
                                                    "can_open": getattr(uni, "instance", None) is not None})
    resp["Cache-Control"] = "no-store"
    return resp


@login_required
@require_POST
def support_open(request, slug):
    uni = _uni(slug)
    try:
        url = services.open_session(uni, request.user, code=request.POST.get("code", ""), reason=request.POST.get("reason", ""), request=request)
    except services.SupportError as exc:
        messages.error(request, str(exc))
        return redirect("support_page", slug=slug)
    resp = HttpResponseRedirect(url)           # to the university's own address: the one-time link is its credential
    resp["Referrer-Policy"] = "no-referrer"
    resp["Cache-Control"] = "no-store"
    return resp
