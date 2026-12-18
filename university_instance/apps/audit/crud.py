"""Read-only audit log screen (who changed what, when, from where)."""
from apps.core.crud import Column, Crud, Filter

from .models import AuditLog
from django.utils.translation import gettext_lazy

# the form is never used: manage_perm is empty, so no create / edit / delete endpoint accepts a request
AUDIT = Crud(
    key="audit", prefix="audit-log", model=AuditLog, form_class=None, title=gettext_lazy("Audit log"), singular=gettext_lazy("entry"), icon="bi-clipboard-data",
    subtitle=gettext_lazy("An append-only record of changes made in this university."), view_perm="audit.view", manage_perm="",
    select_related=("user",), per_page=30,
    columns=[Column(gettext_lazy("When"), lambda o: o.created_at.astimezone().strftime("%Y-%m-%d %H:%M:%S")), Column(gettext_lazy("User"), lambda o: o.username or "system"),
             Column(gettext_lazy("Action"), "action", badge=True), Column(gettext_lazy("Object"), lambda o: o.object_repr or o.model), Column(gettext_lazy("Model"), "model"),
             Column(gettext_lazy("IP"), lambda o: o.ip_address or "")],
    search_fields=["username", "action", "object_repr", "model"],
)
