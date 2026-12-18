from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render

from apps.backups import selectors as backup_selectors
from apps.monitoring.models import InstanceHealth
from apps.subscriptions import services as subscription_services
from apps.subscriptions.models import Subscription

from . import selectors, services
from .forms import UniversityRegistrationForm
from .models import UniversityRegistry
from django.utils.translation import gettext as _


@login_required
def university_list(request):
    q = request.GET.get("q", "").strip()
    return render(request, "central/university_list.html", {"universities": selectors.university_list(q), "q": q})


@login_required
def university_create(request):
    form = UniversityRegistrationForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        uni, _job = services.register_university(form, request=request)
        messages.success(request, _("%(short_name)s registered. Provisioning started in the background.") % {"short_name": uni.short_name})
        return redirect("university_detail", slug=uni.slug)
    return render(request, "central/university_form.html", {"form": form})


@login_required
def university_detail(request, slug):
    uni = get_object_or_404(UniversityRegistry.objects.select_related("instance"), slug=slug)
    inst = getattr(uni, "instance", None)
    job = uni.jobs.first()
    from apps.provisioning.services import STEPS

    ctx = {
        "uni": uni, "inst": inst, "job": job, "steps": [s for s, __ in STEPS],
        "health": InstanceHealth.objects.filter(instance=inst).first() if inst else None,
        "last_backup": backup_selectors.last_success(uni), "sub": subscription_services.describe(uni), "plans": Subscription.Plan.choices,
        "auto_refresh": uni.status in ("pending", "provisioning"),
    }
    return render(request, "central/university_detail.html", ctx)
