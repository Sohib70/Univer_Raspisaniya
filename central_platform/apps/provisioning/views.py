from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST

from . import services
from .models import ProvisioningJob
from django.utils.translation import gettext as _


@login_required
@require_POST
def retry(request, pk):
    job = get_object_or_404(ProvisioningJob, pk=pk)
    try:
        services.retry_job(job, request=request)
        messages.info(request, _("Provisioning retry queued."))
    except ValueError as e:
        messages.error(request, str(e))
    return redirect("university_detail", slug=job.university.slug)


@never_cache
def credentials(request, token):
    """Public one-time page. GET shows a confirmation; POST reveals the password once."""
    if request.method == "POST":
        result = services.consume_credentials(token)
        if not result:
            return render(request, "central/credentials.html", {"invalid": True}, status=404)
        job, password = result
        return render(request, "central/credentials.html", {"password": password, "uni": job.university})
    if not ProvisioningJob.find_by_raw_token(token):
        return render(request, "central/credentials.html", {"invalid": True}, status=404)
    return render(request, "central/credentials.html", {"confirm": True})
