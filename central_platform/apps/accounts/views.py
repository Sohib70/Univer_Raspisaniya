from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import AuthenticationForm
from django.core.exceptions import ValidationError

from apps.audit.services import record
from apps.audit.utils import client_ip

from . import services
from django.utils.translation import gettext as _


class LockoutAuthenticationForm(AuthenticationForm):
    """After LOGIN_MAX_FAILURES wrong passwords for one username (or four times as many from one address) within LOGIN_LOCK_MINUTES, sign-in is
    refused for that username / address - even with the right password. The message never says whether the username exists."""

    def clean(self):
        username = (self.cleaned_data.get("username") or "").strip()
        ip = client_ip(self.request)
        if username and services.is_locked_out(username, ip):
            record("login.locked", request=self.request, target=username[:150])
            raise ValidationError(_("Too many failed attempts. Try again in a few minutes."), code="locked")
        try:
            return super().clean()
        except ValidationError:
            if username:
                services.register_failure(username, ip)
                record("login.failed", request=self.request, target=username[:150])
            raise


class LoginView(auth_views.LoginView):
    template_name = "registration/login.html"
    authentication_form = LockoutAuthenticationForm
    redirect_authenticated_user = True

    def form_valid(self, form):
        services.clear_failures(form.get_user().username)
        return super().form_valid(form)
