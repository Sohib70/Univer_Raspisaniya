from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.audit.models import PlatformAuditLog
from apps.instance_manager.models import InstanceRegistry
from apps.provisioning.models import ProvisioningJob
from apps.universities.selectors import recent_universities, university_stats

from . import selectors, services
from django.utils.translation import gettext as _


@login_required
def dashboard(request):
    ctx = {
        "stats": university_stats(),
        "metrics": services.system_metrics(),
        "instances": selectors.instances_with_latest_health(),
        "instance_total": InstanceRegistry.objects.count(),
        "running_total": InstanceRegistry.objects.filter(state="running").count(),
        "recent": recent_universities(),
        "failed_jobs": ProvisioningJob.objects.filter(status="failed").select_related("university")[:5],
        "audit": PlatformAuditLog.objects.select_related("actor")[:8],
        "usage": selectors.usage_totals(), "attention": selectors.attention(),
    }
    return render(request, "central/dashboard.html", ctx)


@login_required
@require_POST
def check_health(request, slug):
    inst = get_object_or_404(InstanceRegistry, university__slug=slug)
    h = services.check_instance(inst)
    messages.success(request, _("Healthy.") if h.healthy else _("Unhealthy: %(detail)s") % {"detail": h.detail or _("check failed")})
    return redirect("university_detail", slug=slug)


@login_required
@require_POST
def check_all(request):
    services.check_all()
    messages.success(request, _("Health checks completed."))
    return redirect("dashboard")
