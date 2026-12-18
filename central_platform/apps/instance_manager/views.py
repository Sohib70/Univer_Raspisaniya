from celery.result import EagerResult
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.universities.models import UniversityRegistry

from . import releases, services, tasks
from .models import CodeRelease, InstanceRegistry, UpgradeRecord
from django.utils.translation import gettext as _


@login_required
@require_POST
def toggle_status(request, slug):
    uni = get_object_or_404(UniversityRegistry, slug=slug)
    action = request.POST.get("action")
    try:
        if action == "suspend":
            services.suspend(uni, request=request)
            messages.success(request, _("%(short_name)s suspended.") % {"short_name": uni.short_name})
        elif action == "activate":
            services.activate(uni, request=request)
            messages.success(request, _("%(short_name)s activated.") % {"short_name": uni.short_name})
        else:
            raise services.InstanceError(_("Unknown action; expected 'suspend' or 'activate'."))
    except services.InstanceError as e:
        messages.error(request, str(e))
    return redirect("university_detail", slug=slug)


# ---- code releases -------------------------------------------------------------------------------------------
@login_required
@require_GET
def release_list(request):
    from django.conf import settings

    rows = CodeRelease.objects.annotate(n=Count("instances")).order_by("-created_at", "-id")
    return render(request, "central/releases.html", {"releases": rows, "docker": settings.INSTANCE_RUNNER == "docker",
                                                     "releases_root": settings.RELEASES_ROOT})


@login_required
@require_POST
def release_create(request):
    p = request.POST
    try:
        rel = releases.register_release(p.get("version", ""), code_dir=p.get("code_dir", ""), image=p.get("image", ""), notes=p.get("notes", ""),
                                        is_default=p.get("is_default") == "on", user=request.user, request=request)
        messages.success(request, _("Release %(version)s registered.") % {"version": rel.version})
    except releases.ReleaseError as exc:
        messages.error(request, str(exc))
    return redirect("release_list")


@login_required
@require_POST
def release_default(request, pk):
    rel = get_object_or_404(CodeRelease, pk=pk)
    releases.set_default(rel, user=request.user, request=request)
    messages.success(request, _("%(version)s is now given to newly registered universities.") % {"version": rel.version})
    return redirect("release_list")


# ---- versions / upgrades of one university -------------------------------------------------------------------
def _instance(slug):
    return get_object_or_404(InstanceRegistry.objects.select_related("university", "release"), university__slug=slug)


@login_required
@require_GET
def version_page(request, slug):
    inst = _instance(slug)
    running = UpgradeRecord.objects.filter(instance=inst, status="running").exists()
    history = Paginator(UpgradeRecord.objects.filter(instance=inst).select_related("started_by", "backup"), 10).get_page(request.GET.get("page"))
    return render(request, "central/versions.html", {
        "uni": inst.university, "inst": inst, "options": CodeRelease.objects.exclude(version=inst.code_version).order_by("-created_at", "-id"),
        "history": history, "running": running, "auto_refresh": running, "rollbackable": releases.latest_rollbackable(inst),
        "can_upgrade": inst.university.status in ("active", "suspended")})


def _done(res):
    return res.get() if isinstance(res, EagerResult) else None


@login_required
@require_POST
def upgrade_start(request, slug):
    inst = _instance(slug)
    raw = request.POST.get("release", "")
    rel = CodeRelease.objects.filter(pk=int(raw)).first() if raw.isdigit() else None
    if rel is None:
        messages.error(request, _("Choose a version."))
        return redirect("version_page", slug=slug)
    try:
        rec = releases.start_upgrade(inst, rel, user=request.user)
    except releases.ReleaseError as exc:
        messages.error(request, str(exc))
        return redirect("version_page", slug=slug)
    status = _done(tasks.run_upgrade.delay(rec.pk, rel.pk))
    if status is None:
        messages.info(request, _("Upgrade to %(version)s started in the background. This page refreshes by itself.") % {"version": rel.version})
    elif status == "succeeded":
        messages.success(request, _("Upgraded to %(version)s.") % {"version": rel.version})
    else:
        rec.refresh_from_db()
        messages.error(request, rec.error or "The upgrade failed.")
    return redirect("version_page", slug=slug)


@login_required
@require_POST
def rollback_start(request, slug, pk):
    inst = _instance(slug)
    up = get_object_or_404(UpgradeRecord, pk=pk, instance=inst)
    if request.POST.get("confirm", "").strip() != inst.university.slug:
        messages.error(request, _("To roll back, type the university slug (%(slug)s) in the confirmation box. Nothing was changed.") % {"slug": inst.university.slug})
        return redirect("version_page", slug=slug)
    try:
        rb = releases.start_rollback(inst, up, user=request.user)
    except releases.ReleaseError as exc:
        messages.error(request, str(exc))
        return redirect("version_page", slug=slug)
    status = _done(tasks.run_rollback.delay(rb.pk, up.pk))
    if status is None:
        messages.info(request, _("Rollback started in the background. This page refreshes by itself."))
    elif status == "succeeded":
        messages.success(request, _("Rolled back to %(from_version)s.") % {"from_version": up.from_version})
    else:
        rb.refresh_from_db()
        messages.error(request, rb.error or "The rollback failed.")
    return redirect("version_page", slug=slug)
