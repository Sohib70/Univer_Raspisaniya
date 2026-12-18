from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import redirect
from django.utils import translation
from django.utils.translation import gettext as _

EXEMPT_PREFIXES = ("/account/password/", "/logout/", "/static/", "/media/", "/health/", "/i18n/", "/jsi18n/")


class UserLanguageMiddleware:
    """A signed-in person sees the language they chose last - on a new device or browser too, not only where the cookie is."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        lang = getattr(user, "language", "") if user is not None and user.is_authenticated else ""
        if lang and lang in dict(settings.LANGUAGES):
            translation.activate(lang)
            request.LANGUAGE_CODE = lang
        return self.get_response(request)


class ForcePasswordChangeMiddleware:
    """A freshly provisioned admin (or a user whose password was reset) must pick their own password first."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        u = getattr(request, "user", None)
        if u is not None and u.is_authenticated and u.must_change_password and not request.path.startswith(EXEMPT_PREFIXES):
            return redirect("password_change")
        return self.get_response(request)


class SupportSessionMiddleware:
    """The temporary identity of a platform support engineer: READ-ONLY, time-limited, fully audited.

    * the grant behind the session must still be live (not revoked / ended / expired) on EVERY request, otherwise the session is closed;
    * every request that could change something (anything but GET / HEAD / OPTIONS) is refused, whatever the permissions say;
    * every page the engineer opens is written to this university's audit log (``support.view``).
    """

    SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
    ALLOWED_UNSAFE = ("/support/end/", "/i18n/setlang/")      # ending the session; choosing a display language (only a cookie, nothing stored)
    UNAUDITED_PREFIXES = ("/static/", "/media/", "/health/")

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated or user.role != "support":
            return self.get_response(request)
        from apps.audit.services import record

        from . import support

        grant = support.active_grant(request)
        if grant is None:
            logout(request)
            messages.info(request, _("The support session has ended."))
            return redirect("login")
        request.support_grant = grant
        if request.method not in self.SAFE_METHODS and request.path not in self.ALLOWED_UNSAFE:
            record("support.blocked", None, user=user, model="support", repr_=f"{request.method} {request.path}"[:255])
            msg = _("Support sessions are read-only: nothing can be changed.")
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse({"ok": False, "message": msg}, status=403)
            return HttpResponseForbidden(msg)
        response = self.get_response(request)
        if request.method == "GET" and not request.path.startswith(self.UNAUDITED_PREFIXES):
            record("support.view", None, user=user, model="support", repr_=request.get_full_path()[:255], changes={"status": response.status_code})
        return response
