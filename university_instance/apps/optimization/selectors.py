"""Read-only queries of the generator screens (nothing here writes)."""
from __future__ import annotations

from django.db.models import Count, F, Sum
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _, gettext_lazy, ngettext

from apps.core.i18n import pick

from .models import ScheduleRun

R = ScheduleRun.Status
ACTIVE = (R.QUEUED, R.RUNNING)
STATUS_TONE = {R.QUEUED: "gray", R.RUNNING: "cyan", R.SUCCEEDED: "green", R.FAILED: "red", R.CANCELLED: "amber"}
SOURCE_LABEL = {"pre-check": gettext_lazy("Before solving"), "validator": gettext_lazy("Checked after solving"), "solver": gettext_lazy("Solver")}
TERM_LABEL = {"group_gaps": gettext_lazy("Group gaps"), "teacher_gaps": gettext_lazy("Teacher gaps"), "group_balance": gettext_lazy("Group balance"),
              "subject_spread": gettext_lazy("Subject spread"), "req_spread": gettext_lazy("Requirement spread"),
              "teacher_preferred": gettext_lazy("Teacher preferences"), "earliness": gettext_lazy("Early start"), "room_fit": gettext_lazy("Room fit"),
              "transfers": gettext_lazy("Building changes"), "teacher_balance": gettext_lazy("Teacher balance"), "unplaced": gettext_lazy("Unplaced lessons")}


def semester_choices():
    from apps.scheduling.selectors import semester_choices as choices

    return choices()


def pick_semester(raw=None):
    from apps.scheduling.selectors import pick_semester as pick

    return pick(raw)


def requirement_summary(semester):
    """What the generator will be given for the whole semester (numbers on the start card)."""
    from apps.workloads.models import LessonRequirement, Workload

    qs = LessonRequirement.objects.filter(semester=semester)
    agg = qs.aggregate(n=Count("id"), lessons=Sum(F("sessions_per_week") * F("block_size")))
    from apps.groups.models import Group

    return {"requirements": agg["n"] or 0, "lessons": agg["lessons"] or 0,
            "groups": Group.objects.filter(requirements__semester=semester).distinct().count(),
            "with_teacher": Workload.objects.filter(requirement__semester=semester).count()}


def group_choices(semester):
    """Groups that have at least one lesson requirement in the semester, with what the picker shows about them."""
    from apps.groups.models import Group

    rows = (Group.objects.filter(requirements__semester=semester, is_active=True).select_related("faculty")
            .annotate(n_req=Count("requirements", distinct=True)).order_by("faculty__name", "name"))
    return [{"id": g.pk, "name": g.name, "faculty_id": g.faculty_id, "faculty": g.faculty.name, "course": g.course,
             "students": g.student_count, "requirements": g.n_req} for g in rows]


def published_version(semester):
    from apps.scheduling.models import ScheduleVersion

    return ScheduleVersion.objects.filter(schedule__semester=semester, status=ScheduleVersion.Status.PUBLISHED).first()


def runs(semester=None, status=None):
    qs = ScheduleRun.objects.select_related("semester__academic_year", "created_by")
    if semester is not None:
        qs = qs.filter(semester=semester)
    if status in {s for s, _ in R.choices}:
        qs = qs.filter(status=status)
    return qs


def get_run(pk):
    return ScheduleRun.objects.select_related("semester__academic_year", "created_by").filter(pk=pk).first()


def run_row(run):
    return {"run": run, "tone": STATUS_TONE.get(run.status, "gray"), "active": run.status in ACTIVE,
            "url": reverse("run_detail", args=[run.pk]), "scope": scope_label(run), "unplaced_n": len(run.unplaced or [])}


def scope_label(run):
    n = run.groups.count() if run.pk else 0
    return _("All groups") if n == 0 else ngettext("%(n)s group", "%(n)s groups", n) % {"n": n}


def elapsed_seconds(run):
    if run.started_at is None:
        return 0
    return max(0, int(((run.finished_at or timezone.now()) - run.started_at).total_seconds()))


def log_tail(run, n=60):
    lines = (run.log or "").splitlines()
    return lines[-n:], len(lines)


def status_payload(run):
    """JSON the progress bar polls. Cheap on purpose: one row, no joins."""
    lines, total = log_tail(run)
    done = run.status not in ACTIVE
    return {"ok": True, "id": run.pk, "status": run.status, "status_label": run.get_status_display(), "stage": run.stage,
            "progress": 100 if run.status == R.SUCCEEDED else run.progress, "finished": done, "cancel_requested": run.cancel_requested,
            "elapsed": elapsed_seconds(run), "budget": run.time_limit_seconds, "solutions": run.params.get("solutions"),
            "log": lines, "log_lines": total}


def variant_cards(run):
    out = []
    for v in run.variants_info or []:
        vid = v.get("version_id")
        out.append({**v, "timetable_url": f"{reverse('timetable')}?version={vid}" if vid else None,
                    "detail_url": reverse("version_detail", args=[vid]) if vid else None,
                    "terms": [(str(TERM_LABEL.get(k, k.replace("_", " ").capitalize())), n) for k, n in
                            sorted((v.get("breakdown") or {}).items(), key=lambda kv: -abs(kv[1])) if n][:6]})
    return out


def conflict_groups(run):
    """Pre-check and validator findings, grouped by where they came from, each group split into errors and the rest."""
    groups = {}
    for c in run.conflicts or []:
        groups.setdefault(c.get("source", "solver"), []).append(c)
    order = ("pre-check", "solver", "validator")
    def shown(c):
        return {**c, "message": pick(c.get("i18n"), c.get("message", ""))}

    return [{"source": k, "label": SOURCE_LABEL.get(k, k.title()), "items": [shown(c) for c in groups[k]]} for k in order if k in groups]


