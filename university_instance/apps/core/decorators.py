from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.http import JsonResponse

from apps.accounts.permissions import has_perm
from django.utils.translation import gettext as _


def login_required_json(view):
    """Like login_required, but AJAX callers get a 401 JSON (the JS layer redirects to the login page)."""

    @wraps(view)
    def inner(request, *a, **kw):
        if not request.user.is_authenticated:
            if request.headers.get("X-Requested-With") == "XMLHttpRequest":
                return JsonResponse({"ok": False, "message": _("Please sign in again.")}, status=401)
            return redirect_to_login(request.get_full_path())
        return view(request, *a, **kw)

    return inner


def permission_required(*codes):
    """User needs ANY of the given permissions; otherwise 403."""

    def deco(view):
        @wraps(view)
        @login_required_json
        def inner(request, *a, **kw):
            if not any(has_perm(request.user, c) for c in codes):
                from django.http import HttpResponseForbidden

                return HttpResponseForbidden(_("You do not have access to this page."))
            return view(request, *a, **kw)

        return inner

    return deco
