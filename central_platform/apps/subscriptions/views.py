from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from apps.universities.models import UniversityRegistry

from . import services
from .forms import ChangeForm, ExtendForm
from django.utils.formats import date_format
from django.utils.translation import gettext as _


@login_required
def subscription_list(request):
    state = request.GET.get("state", "")
    rows = []
    for uni in UniversityRegistry.objects.exclude(status="failed").order_by("short_name"):
        info = services.describe(uni)
        if state and info["state"] != state:
            continue
        rows.append({"university": uni, **info})
    return render(request, "central/subscription_list.html",
                  {"rows": rows, "state": state, "states": list(services.STATE_LABEL.items())})


@login_required
@require_POST
def subscription_change(request, slug):
    uni = get_object_or_404(UniversityRegistry, slug=slug)
    form = ChangeForm(request.POST)
    if not form.is_valid():
        messages.error(request, "; ".join(f"{k}: {', '.join(v)}" for k, v in form.errors.items()))
    else:
        try:
            services.change(uni, plan=form.cleaned_data["plan"], ends_on=form.cleaned_data["ends_on"], user=request.user, request=request)
            messages.success(request, _("Subscription of %(short_name)s updated.") % {"short_name": uni.short_name})
        except services.SubscriptionError as exc:
            messages.error(request, str(exc))
    return redirect("university_detail", slug=slug)


@login_required
@require_POST
def subscription_extend(request, slug):
    uni = get_object_or_404(UniversityRegistry, slug=slug)
    form = ExtendForm(request.POST)
    if not form.is_valid():
        messages.error(request, _("Choose between 1 and 3660 days."))
    else:
        try:
            sub = services.extend(uni, form.cleaned_data["days"], user=request.user, request=request)
            messages.success(request, _("%(short_name)s renewed until %(date)s.") % {"short_name": uni.short_name, "date": date_format(sub.ends_on, "j E Y")})
        except services.SubscriptionError as exc:
            messages.error(request, str(exc))
    return redirect("university_detail", slug=slug)
