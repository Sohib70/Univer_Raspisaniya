"""User administration (University Admin): create accounts, assign roles and scope, reset passwords."""
from django import forms
from django.contrib.auth.password_validation import validate_password
from django.urls import reverse

from apps.core import scoping
from apps.core.crud import Column, Crud, Filter
from apps.core.forms import BootstrapFormMixin
from apps.departments.models import Department
from apps.faculties.models import Faculty

from . import services
from .models import User
from django.utils.translation import gettext as _, gettext_lazy


class UserForm(BootstrapFormMixin, forms.ModelForm):
    password = forms.CharField(required=False, label=gettext_lazy("Password"), widget=forms.PasswordInput(render_value=False, attrs={"autocomplete": "new-password"}),
                               help_text=gettext_lazy("Leave empty to generate one (shown once). The user must change it at first sign-in."))

    class Meta:
        model = User
        fields = ["username", "first_name", "last_name", "email", "phone", "role", "faculty", "department", "is_active"]
        labels = {"username": gettext_lazy("Username (email)"), "faculty": gettext_lazy("Faculty (for a Dean)"), "department": gettext_lazy("Department (for a Department Head)")}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._generated = None
        self.fields["role"].choices = [(v, l) for v, l in User.Role.choices if v != User.Role.SUPPORT]
        self.fields["faculty"].queryset = Faculty.objects.all()
        self.fields["department"].queryset = Department.objects.select_related("faculty")
        if not self.instance.pk:
            self.fields["is_active"].initial = True

    def clean_username(self):
        return self.cleaned_data["username"].strip().lower()

    def clean_password(self):
        pw = self.cleaned_data.get("password")
        if pw:
            validate_password(pw, self.instance if self.instance.pk else None)
        return pw

    def clean(self):
        data = super().clean()
        if not data:
            return data
        role = data.get("role")
        if role == User.Role.DEAN and not data.get("faculty"):
            self.add_error("faculty", _("A Dean needs a faculty: that is the data they may manage."))
        if role == User.Role.DEPARTMENT_HEAD and not data.get("department"):
            self.add_error("department", _("A Department Head needs a department."))
        me = self.user
        if me is not None and self.instance.pk == me.pk:
            if not data.get("is_active", True):
                self.add_error("is_active", _("You cannot deactivate your own account."))
            if role != me.role:
                self.add_error("role", _("You cannot change your own role."))
        return data

    def save(self, commit=True):
        user = super().save(commit=False)
        pw = self.cleaned_data.get("password")
        if not user.pk and not pw:
            pw = self._generated = services.generate_password()
        if pw:
            user.set_password(pw)
            user.must_change_password = True
        if user.role == User.Role.UNIVERSITY_ADMIN:
            user.is_staff = True
        if commit:
            user.save()
        return user


def after_save(obj, created, user, form):
    if form._generated:
        return {"secret": {"title": _("Account created"), "label": _("Password for %(username)s") % {"username": obj.username}, "value": form._generated,
                           "note": _("The user must change it at first sign-in. It will not be shown again.")}}
    return None


def faculty_choices(user):
    return [(f.pk, f.name) for f in scoping.faculties(user, Faculty.objects.all())]


USER = Crud(
    key="user", prefix="users", model=User, form_class=UserForm, title=gettext_lazy("Users"), singular=gettext_lazy("user"), icon="bi-person-gear",
    subtitle=gettext_lazy("Accounts and roles of this university. Teachers and students get accounts from their own screens."),
    view_perm="user.manage", manage_perm="user.manage", select_related=("faculty", "department"), ordering=("username",),
    columns=[Column(gettext_lazy("Username"), "username"), Column(gettext_lazy("Name"), lambda o: o.get_full_name() or "—"), Column(gettext_lazy("Role"), "role", badge=True),
             Column(gettext_lazy("Scope"), lambda o: (o.faculty.name if o.faculty else (o.department.name if o.department else "—"))),
             Column(gettext_lazy("Active"), "is_active", boolean=True), Column(gettext_lazy("Last sign-in"), lambda o: o.last_login.strftime("%Y-%m-%d %H:%M") if o.last_login else "never")],
    search_fields=["username", "first_name", "last_name", "email"],
    filters=[Filter("role", gettext_lazy("Role"), "role", [(v, l) for v, l in User.Role.choices if v != User.Role.SUPPORT]), Filter("active", gettext_lazy("Status"), "is_active", [("true", gettext_lazy("Active")), ("false", gettext_lazy("Inactive"))])],
    after_save=after_save, base_filter=lambda qs: qs.exclude(role=User.Role.SUPPORT),
    row_actions=[(gettext_lazy("Reset password"), "bi-key", lambda o: reverse("user_reset_password", args=[o.pk]),
                  gettext_lazy("Reset this user's password? A new one is generated and shown once."), None)],
)
