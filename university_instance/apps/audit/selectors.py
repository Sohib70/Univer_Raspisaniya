from django.db.models import Q

from .models import AuditLog


def logs(query="", model=""):
    qs = AuditLog.objects.select_related("user")
    if model:
        qs = qs.filter(model=model)
    if query:
        qs = qs.filter(Q(username__icontains=query) | Q(object_repr__icontains=query) | Q(action__icontains=query))
    return qs
