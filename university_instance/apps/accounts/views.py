from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.services import record
from apps.core.decorators import login_required_json, permission_required
from apps.core.utils import client_ip

from . import permissions, services
from .models import User
from django.utils.translation import gettext as _


class LockoutAuthenticationForm(AuthenticationForm):
    """Five failures per username (or twenty per IP) in ten minutes lock sign-in for that username / IP."""

    def clean(self):
        username = (self.cleaned_data.get("username") or "").strip()
        ip = client_ip(self.request)
        if username and services.is_locked_out(username, ip):
            raise ValidationError(_("Too many failed attempts. Try again in a few minutes."), code="locked")
        try:
            return super().clean()
        except ValidationError:
            if username:
                services.register_failure(username, ip)
            raise


class LoginView(auth_views.LoginView):
    template_name = "login.html"
    authentication_form = LockoutAuthenticationForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        services.clear_failures(form.get_user().username)
        response = super().form_valid(form)
        record("login", form.get_user(), user=form.get_user())
        return response


class PasswordChangeView(auth_views.PasswordChangeView):
    template_name = "password_change.html"
    success_url = "/"

    def form_valid(self, form):
        response = super().form_valid(form)
        user = form.user
        if user.must_change_password:
            user.must_change_password = False
            user.save(update_fields=["must_change_password"])
        record("password.change", user, user=user)
        messages.success(self.request, _("Your password was changed."))
        return response


@permission_required("user.manage")
@require_POST
def reset_password(request, pk):
    target = get_object_or_404(User, pk=pk)
    if target.pk == request.user.pk:
        return JsonResponse({"ok": False, "message": _("Use 'Change password' for your own account.")}, status=409)
    pw = services.reset_password(target)
    return JsonResponse({"ok": True, "message": _("Password of %(username)s was reset.") % {"username": target.username},
                         "secret": {"title": _("New password"), "label": _("Password for %(username)s") % {"username": target.username}, "value": pw,
                                    "note": _("The user must change it at first sign-in. It will not be shown again.")}})


@permission_required("permission.manage")
def permission_matrix(request):
    import json

    roles = [(value, label) for value, label in User.Role.choices if value != User.Role.SUPPORT]
    current = {r: permissions.role_permissions(r) for r, _ in roles}
    if request.method == "POST":
        try:
            payload = json.loads(request.body or b"{}")
            matrix = {r: set(map(str, codes)) for r, codes in payload["matrix"].items() if r in dict(roles)}
        except (ValueError, KeyError, TypeError, AttributeError):
            return JsonResponse({"ok": False, "message": _("Malformed request.")}, status=400)
        permissions.save_matrix(matrix)
        record("permissions.save", None, model="accounts.RolePermission", repr_="Role permission matrix",
               changes={r: sorted(c) for r, c in matrix.items()})
        return JsonResponse({"ok": True, "message": _("Permissions saved."), "reload": False})
    groups = [(section, [(code, label) for code, label in items]) for section, items in permissions.PERMISSIONS.items()]
    return render(request, "permission_matrix.html", {
        "title": _("Permissions"), "roles": roles, "groups": groups, "current": current,
        "protected": [f"{r}:{c}" for r, c in permissions.PROTECTED]})
