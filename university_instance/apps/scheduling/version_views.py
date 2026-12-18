"""Schedule versions: list, detail (validation report, quality charts, history, comparison) and the status actions.

Rules
* every action is a POST (CSRF) answering JSON ``{"ok", "message", "redirect"?}``, the contract of ``data-post`` in app.js;
* each action has its own permission (validate/clone/archive: edit or generate, approve + revoke: approve, publish: publish);
* a hidden version looks exactly like a missing one (``selectors.get_version``): non-planners only ever see the PUBLISHED version;
* the detail screen (validation report, comparison, history) is for planners only - it names lessons, teachers and groups of the
  WHOLE university, which a Dean or Teacher must not read;
* publishing never deletes: the previously published version is archived, and the confirmation says so.
"""
from __future__ import annotations

from django.http import Http404, HttpResponseForbidden, JsonResponse
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.utils.cache import patch_vary_headers
from django.views.decorators.http import require_GET, require_POST

from apps.accounts.permissions import has_perm
from apps.core.decorators import permission_required
from apps.core.services import UserFacingError

from . import reports, selectors, services
from .grid import load_grid
from .models import ScheduleVersion
from django.utils.translation import gettext as _, ngettext

S = ScheduleVersion.Status
LIST_PERMS = ("schedule.view_all", "schedule.generate", "schedule.approve", "schedule.edit", "schedule.publish")
EDITOR_PERMS = ("schedule.edit", "schedule.generate")
APPROVE_PERMS = ("schedule.approve",)
PUBLISH_PERMS = ("schedule.publish",)
ARCHIVE_PERMS = ("schedule.publish", "schedule.edit")


def _url(name, *args):
    try:
        return reverse(name, args=args)
    except NoReverseMatch:
        return None


def _json_error(message, status=409):
    return JsonResponse({"ok": False, "message": message}, status=status)


def _any(user, perms):
    return any(has_perm(user, p) for p in perms)


# ------------------------------------------------------------------------------------------------ action catalogue
def available_actions(user, version, published=None):
    """Buttons the user may press on ``version`` right now: ``[{key, label, icon, url, tone, confirm...}]``."""
    out = []
    st = version.status
    published = published if published is not None else ScheduleVersion.objects.filter(schedule=version.schedule, status=S.PUBLISHED).exclude(pk=version.pk).first()

    def add(key, label, icon, tone, confirm, text, button):
        out.append({"key": key, "label": label, "icon": icon, "tone": tone, "url": reverse(f"version_{key}", args=[version.pk]),
                    "confirm": confirm, "text": text, "button": button, "danger": tone == "danger"})

    if st in (S.DRAFT, S.VALIDATED, S.APPROVED) and _any(user, EDITOR_PERMS + APPROVE_PERMS):
        add("validate", _("Re-validate"), "bi-arrow-repeat", "outline", _("Re-validate %(title)s?") % {"title": version.title},
            _("Every rule is checked again against the current data (teachers, rooms, groups). The status follows the result."), _("Re-validate"))
    if st == S.VALIDATED and _any(user, APPROVE_PERMS):
        add("approve", _("Approve"), "bi-patch-check", "primary", _("Approve %(title)s?") % {"title": version.title},
            _("The version is checked once more and then locked for editing. Only an approved version can be published."), _("Approve"))
    if st == S.APPROVED and _any(user, APPROVE_PERMS):
        add("revoke", _("Revoke approval"), "bi-arrow-counterclockwise", "outline", _("Revoke the approval of %(title)s?") % {"title": version.title},
            _("It becomes editable again (status Validated)."), _("Revoke"))
    if st == S.APPROVED and _any(user, PUBLISH_PERMS):
        replaced = (_("%(title)s is published now: it will be ARCHIVED (kept in the history, never deleted) and can still be cloned back into a draft.") % {"title": published.title}
                    if published else _("Nothing is published for this semester yet."))
        add("publish", _("Publish"), "bi-broadcast", "success", _("Publish %(title)s?") % {"title": version.title},
            replaced + " " + _("Teachers and students will see the new timetable and get a notification about what changed."), _("Publish"))
    if st in (S.DRAFT, S.VALIDATED, S.APPROVED) and _any(user, ARCHIVE_PERMS):
        add("archive", _("Archive"), "bi-archive", "outline", _("Archive %(title)s?") % {"title": version.title},
            _("It disappears from the working list but is kept for the history. Nothing is deleted."), _("Archive"))
    if _any(user, EDITOR_PERMS):
        add("clone", _("Clone as draft"), "bi-copy", "outline", _("Clone %(title)s as a new draft?") % {"title": version.title},
            _("The copy is a separate editable version. The original stays exactly as it is."), _("Clone"))
    return out


def _get_or_404(request, pk):
    version = selectors.get_version(request.user, pk)
    if version is None:
        raise Http404(_("No such version."))
    return version


# ------------------------------------------------------------------------------------------------ list
@permission_required(*LIST_PERMS)
@require_GET
def version_list(request):
    user = request.user
    semester = selectors.pick_semester(request.GET.get("semester"))
    ctx = {"title": _("Timetable versions"), "semester": semester, "semesters": selectors.semester_choices(), "is_planner": selectors.is_planner(user),
           "generator_url": _url("generator") if has_perm(user, "schedule.generate") else None, "rows": []}
    if semester is not None:
        from django.db.models import Count

        versions = list(selectors.visible_versions(user, semester, include_archived=True).annotate(n_sessions=Count("sessions")).order_by("-number"))
        published = next((v for v in versions if v.status == S.PUBLISHED), None)
        n_groups = None
        for v in versions:
            n_groups = len(v.scope_group_ids) if v.scope_group_ids is not None else None
            ctx["rows"].append({"v": v, "errors": len(v.validation_errors or []), "warnings": len(v.validation_warnings or []),
                                "scope": _("All groups") if n_groups is None else ngettext("%(n)s group", "%(n)s groups", n_groups) % {"n": n_groups},
                                "actions": available_actions(user, v, published if published and published.pk != v.pk else None) if ctx["is_planner"] else [],
                                "detail_url": _url("version_detail", v.pk) if ctx["is_planner"] else None,
                                "timetable_url": f"{reverse('timetable')}?version={v.pk}"})
        ctx["published"] = published
    return render(request, "timetable/versions.html", ctx)


# ------------------------------------------------------------------------------------------------ detail
@permission_required(*LIST_PERMS)
@require_GET
def version_detail(request, pk):
    user = request.user
    if not selectors.is_planner(user):
        return HttpResponseForbidden(_("Only planners can open the version report."))
    version = _get_or_404(request, pk)
    grid = load_grid()
    others = list(ScheduleVersion.objects.filter(schedule=version.schedule).exclude(pk=version.pk).order_by("-number"))
    compare_with = next((o for o in others if str(o.pk) == request.GET.get("compare")), None)
    report = reports.validation_report(version)
    ctx = {"title": _("Version %(title)s") % {"title": version.title}, "version": version, "semester": version.schedule.semester, "report": report,
           "metrics": reports.metric_cards(version), "stats": reports.version_stats(version, grid.days, grid.slots),
           "history": reports.history(version, limit=100 if request.GET.get("history") != "all" else 5000),
           "actions": available_actions(user, version), "others": others, "compare_with": compare_with,
           "session_count": version.sessions.count(), "scope_label": (_("All groups") if version.scope_group_ids is None
                            else ngettext("%(n)s group", "%(n)s groups", len(version.scope_group_ids)) % {"n": len(version.scope_group_ids)}),
           "timetable_url": f"{reverse('timetable')}?version={version.pk}", "list_url": f"{reverse('version_list')}?semester={version.schedule.semester_id}",
           "run": version.run, "run_url": _run_url(version.run), "can_edit": has_perm(user, "schedule.edit") and version.status in services.EDITABLE}
    if compare_with is not None:
        ctx["compare"] = _compare(compare_with, version, grid)
    return render(request, "timetable/version_detail.html", ctx)


def _run_url(run):
    """Link to the generator run that produced a version (name owned by the generator screens; falls back to its page)."""
    if run is None:
        return None
    for name in ("run_detail", "generator_run", "run_status"):
        url = _url(name, run.pk)
        if url:
            return url
    return _url("generator")


def _compare(old, new, grid):
    diff = services.compare_versions(old, new)
    times = {n: (grid.starts[n], grid.ends[n]) for n in grid.slots}
    return {"old": old, "new": new, **reports.compare_view(diff, times)}


@permission_required(*LIST_PERMS)
@require_GET
def version_compare(request, pk):
    """HTML partial: what changed from ``?with=<other version>`` to this one."""
    if not selectors.is_planner(request.user):
        return HttpResponseForbidden(_("Only planners can compare versions."))
    new = _get_or_404(request, pk)
    old = selectors.get_version(request.user, request.GET.get("with"))
    if old is None or old.schedule_id != new.schedule_id:
        return _json_error(_("Pick another version of the same semester to compare with."), 400)
    response = render(request, "timetable/_compare.html", {"compare": _compare(old, new, load_grid())})
    patch_vary_headers(response, ("X-Requested-With",))
    return response


# ------------------------------------------------------------------------------------------------ actions
def _run(request, pk, perms, fn):
    """Shared shape of the status endpoints: version lookup, service call, error mapping."""
    version = _get_or_404(request, pk)
    try:
        return version, fn(version)
    except UserFacingError as exc:
        return version, exc


def _respond(result, ok_message, **extra):
    version, outcome = result
    if isinstance(outcome, UserFacingError):
        return _json_error(str(outcome))
    return JsonResponse({"ok": True, "message": ok_message(outcome) if callable(ok_message) else ok_message, **extra})


@permission_required(*EDITOR_PERMS, *APPROVE_PERMS)
@require_POST
def version_validate(request, pk):
    version = _get_or_404(request, pk)
    if version.status not in (S.DRAFT, S.VALIDATED, S.APPROVED):
        return _json_error(_("A %(status)s version cannot be re-validated.") % {"status": version.get_status_display().lower()})
    report = services.revalidate(version, request.user)
    version.refresh_from_db()
    if report.ok:
        msg = _("%(title)s passes every rule (%(n)s warning(s)).") % {"title": version.title, "n": len(report.warnings)}
    else:
        msg = _("%(n)s rule violation(s) found; %(title)s is a draft.") % {"n": len(report.errors), "title": version.title}
    return JsonResponse({"ok": True, "message": msg, "status": version.status, "errors": len(report.errors), "warnings": len(report.warnings)})


@permission_required(*APPROVE_PERMS)
@require_POST
def version_approve(request, pk):
    result = _run(request, pk, APPROVE_PERMS, lambda v: services.approve(v, request.user))
    return _respond(result, lambda v: _("%(title)s approved. It is locked now; publish it when you are ready.") % {"title": v.title})


@permission_required(*APPROVE_PERMS)
@require_POST
def version_revoke(request, pk):
    result = _run(request, pk, APPROVE_PERMS, lambda v: services.revoke_approval(v, request.user))
    return _respond(result, lambda v: _("Approval of %(title)s revoked. It can be edited again.") % {"title": v.title})


@permission_required(*PUBLISH_PERMS)
@require_POST
def version_publish(request, pk):
    previous = None
    version = _get_or_404(request, pk)
    previous = ScheduleVersion.objects.filter(schedule=version.schedule, status=S.PUBLISHED).exclude(pk=version.pk).first()
    result = _run(request, pk, PUBLISH_PERMS, lambda v: services.publish(v, request.user))
    if isinstance(result[1], UserFacingError):
        return _json_error(str(result[1]))
    published, diff = result[1]
    msg = _("%(title)s is published.") % {"title": published.title}
    if previous is not None:
        msg += " " + _("%(previous)s was archived (kept, not deleted); %(n)s lesson(s) differ.") % {"previous": previous.title, "n": diff["total"]}
    return JsonResponse({"ok": True, "message": msg, "status": published.status})


@permission_required(*ARCHIVE_PERMS)
@require_POST
def version_archive(request, pk):
    result = _run(request, pk, ARCHIVE_PERMS, lambda v: services.archive(v, request.user))
    return _respond(result, lambda v: _("%(title)s archived. It stays available in the history.") % {"title": v.title})


@permission_required(*EDITOR_PERMS)
@require_POST
def version_clone(request, pk):
    version = _get_or_404(request, pk)
    try:
        new = services.clone_version(version, request.user)
    except UserFacingError as exc:
        return _json_error(str(exc))
    return JsonResponse({"ok": True, "message": _("%(title)s created from %(title2)s. It is an editable draft.") % {"title": new.title, "title2": version.title},
                         "redirect": f"{reverse('timetable')}?version={new.pk}"})
