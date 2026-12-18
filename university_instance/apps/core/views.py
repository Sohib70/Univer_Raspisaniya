from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_POST
from django.views.i18n import set_language

from apps.accounts import scope as S
from apps.accounts.permissions import has_perm
from apps.analytics import selectors
from apps.audit.services import diff, record, snapshot

from .decorators import permission_required
from .forms import SettingsForm, UniversityProfileForm
from .models import InstanceSettings, UniversityProfile
from django.utils.translation import gettext as _


def _links(*names):
    """URL per name, or None while the module behind it is not installed (keeps the dashboard working at every phase)."""
    out = {}
    for n in names:
        try:
            out[n] = reverse(n)
        except NoReverseMatch:
            out[n] = None
    return out


def health(request):
    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
        db = "ok"
    except Exception:  # noqa: BLE001
        db = "error"
    return JsonResponse({"status": "ok" if db == "ok" else "degraded", "database": db,
                         "university": settings.UNIVERSITY_SLUG, "version": settings.CODE_VERSION},
                        status=200 if db == "ok" else 503)


@login_required
def home(request):
    user = request.user
    if S.kind(user) == "self":                      # teachers and students only ever want their own timetable
        try:
            return redirect(reverse("timetable"))
        except NoReverseMatch:
            pass
    ctx = {"title": _("Dashboard"), "stats": selectors.overview(user), "status": selectors.timetable_status(user),
           "can_analytics": has_perm(user, "analytics.view") or has_perm(user, "directory.view"), "links": _links("generator", "timetable")}
    if ctx["can_analytics"]:
        ctx["charts"] = {"students": selectors.students_by_faculty(user), "rooms": selectors.seats_by_room_type(),
                         "load": selectors.teacher_load(user)}
    return render(request, "home.html", ctx)


@permission_required("settings.manage")
def settings_page(request):
    profile = UniversityProfile.objects.first() or UniversityProfile(slug=settings.UNIVERSITY_SLUG, name=settings.UNIVERSITY_NAME)
    cfg = InstanceSettings.load()
    which = request.POST.get("form") if request.method == "POST" else None
    pform = UniversityProfileForm(request.POST if which == "profile" else None, request.FILES if which == "profile" else None, instance=profile)
    sform = SettingsForm(request.POST if which == "settings" else None, instance=cfg)
    if which == "profile" and pform.is_valid():
        before = snapshot(profile) if profile.pk else {}
        obj = pform.save()
        record("update", obj, changes=diff(before, snapshot(obj)))
        messages.success(request, _("University profile saved."))
        return redirect("settings_page")
    if which == "settings" and sform.is_valid():
        before = snapshot(cfg)
        obj = sform.save()
        record("update", obj, changes=diff(before, snapshot(obj)))
        if sform.cleaned_data.get("rebuild_times"):
            from apps.academic_years.services import rebuild_timeslots

            n = rebuild_timeslots(request.user)
            messages.success(request, _("Settings saved and %(n)s lesson times rebuilt.") % {"n": n})
        else:
            messages.success(request, _("Settings saved."))
        return redirect("settings_page")
    return render(request, "settings.html", {"title": _("Settings"), "pform": pform, "sform": sform, "profile": profile,
                                              "active": which or "profile"})


@require_POST
def choose_language(request):
    """The language switcher. Django's own ``set_language`` validates the code and the ``next`` address and sets the cookie; on top of that a
    signed-in person's choice is remembered on their account, so it follows them to another device. A platform support identity is a guest:
    it only gets the cookie, nothing is written."""
    response = set_language(request)
    code = request.POST.get("language", "")
    user = request.user
    if user.is_authenticated and getattr(user, "role", "") != "support" and code in dict(settings.LANGUAGES) and user.language != code:
        user.language = code
        user.save(update_fields=["language"])
    return response
