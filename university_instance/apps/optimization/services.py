"""Generator runs: start, execute (several variants), pick the best valid one, store it as draft versions.

Flow of ``execute_run`` (stage names are what the live progress bar shows)::

    Collecting data -> Pre-checks -> Solving variant k/n (profiles rotate: balanced / compact students / compact teachers)
    -> [Searching a partial solution when no complete one exists] -> Validating -> Saving

* Every variant with a solution is validated by the independent validator and stored as a DRAFT/VALIDATED version of the
  semester; the best *valid* one (fewest unplaced lessons, then lowest common-yardstick objective) is flagged recommended.
* No complete solution -> the solver is run once more in "partial" mode so the planner sees exactly which lessons could not be
  placed, plus the plain-language pre-check findings (``run.conflicts``). The partial draft is saved but can never be approved.
* The task is idempotent: a finished run is never executed again, a live one is not started twice, a crashed one (stale
  heartbeat) is taken over.
"""
from __future__ import annotations

import logging
import time as _time
import traceback
from datetime import datetime, timedelta

from django.conf import settings
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.i18n import language_of, pick
from apps.core.services import UserFacingError
from apps.scheduling import services as VS
from apps.scheduling import validator as V

from . import diagnostics, engine as E
from .builder import build_problem
from .models import ScheduleRun
from django.utils.translation import gettext as _, gettext_lazy

log = logging.getLogger(__name__)
R = ScheduleRun.Status
MAX_TIME_LIMIT, MAX_VARIANTS = 3600, 5
STALE_AFTER = timedelta(seconds=120)
PROFILE_LABEL = {"balanced": gettext_lazy("Balanced"), "compact_students": gettext_lazy("Compact for students"),
                 "compact_teachers": gettext_lazy("Compact for teachers")}


# --------------------------------------------------------------------------------------------- start / stop
def active_run(semester):
    return ScheduleRun.objects.filter(semester=semester, status__in=(R.QUEUED, R.RUNNING)).first()


@transaction.atomic
def start_run(user, semester, *, group_ids=None, time_limit=60, variants=1, base_version=None, seed=1):
    """Create a queued run and hand it to Celery once the transaction commits."""
    from apps.groups.models import Group
    from apps.workloads.models import LessonRequirement

    time_limit, variants = int(time_limit), int(variants)
    if not 5 <= time_limit <= MAX_TIME_LIMIT:
        raise UserFacingError(_("The calculation time must be between 5 and %(MAX_TIME_LIMIT)s seconds.") % {"MAX_TIME_LIMIT": MAX_TIME_LIMIT})
    if not 1 <= variants <= MAX_VARIANTS:
        raise UserFacingError(_("Choose between 1 and %(MAX_VARIANTS)s variants.") % {"MAX_VARIANTS": MAX_VARIANTS})
    if active_run(semester):
        raise UserFacingError(_("A generator run for this semester is already in progress."))
    reqs = LessonRequirement.objects.filter(semester=semester)
    if group_ids is not None:
        group_ids = sorted({int(g) for g in group_ids})
        if not group_ids:
            raise UserFacingError(_("Select at least one group, or schedule all groups."))
        if Group.objects.filter(pk__in=group_ids).count() != len(group_ids):
            raise UserFacingError(_("Unknown group in the selection."))
        reqs = reqs.filter(groups__in=group_ids).distinct()
    if not reqs.exists():
        raise UserFacingError(_("There are no lesson requirements for the selection. Generate them from the curriculum first."))
    base = resolve_base(semester, group_ids, base_version)
    run = ScheduleRun.objects.create(semester=semester, time_limit_seconds=time_limit, variants=variants, created_by=user,
                                     params={"seed": int(seed), "base_version": base.pk if base else None})
    if group_ids is not None:
        run.groups.set(group_ids)
    record("generator.start", run, user=user, changes={"groups": group_ids, "time_limit": time_limit, "variants": variants})
    transaction.on_commit(lambda: _enqueue(run.pk, time_limit * variants))
    return run


def resolve_base(semester, group_ids, base_version=None):
    """The version a partial run builds on (the other groups keep their lessons from it); ``None`` for a full run."""
    from apps.scheduling.models import ScheduleVersion

    if group_ids is None:
        return None
    qs = ScheduleVersion.objects.filter(schedule__semester=semester)
    if base_version:
        return qs.filter(pk=base_version).first()
    return qs.filter(status=ScheduleVersion.Status.PUBLISHED).first()


def preflight(semester, group_ids=None):
    """Explain BEFORE solving what the solver will be given and what can never work (no teacher, no room, overloaded person...).

    Same inputs as ``start_run`` so the answer matches the run that would follow; writes nothing.
    """
    from apps.groups.models import Group
    from apps.workloads.models import LessonRequirement

    if group_ids is not None:
        group_ids = sorted({int(g) for g in group_ids})
        if not group_ids:
            raise UserFacingError(_("Select at least one group, or schedule all groups."))
        if Group.objects.filter(pk__in=group_ids).count() != len(group_ids):
            raise UserFacingError(_("Unknown group in the selection."))
    reqs = LessonRequirement.objects.filter(semester=semester)
    if group_ids is not None:
        reqs = reqs.filter(groups__in=group_ids)
    if not reqs.exists():
        raise UserFacingError(_("There are no lesson requirements for the selection. Generate them from the curriculum first."))
    built = build_problem(semester, group_ids, base=resolve_base(semester, group_ids))
    problem = built.problem
    findings = [{"code": f["code"], "severity": f["severity"], "message": pick(f.get("i18n"), f["message"])} for f in diagnostics.diagnose(problem)]
    return {"requirements": len(problem.requirements), "sessions": sum(r.sessions for r in problem.requirements),
            "groups": len(problem.groups), "teachers": len(problem.teachers), "rooms": len(problem.rooms),
            "fixed": len(built.fixed), "notes": list(built.notes), "findings": findings,
            "errors": sum(f["severity"] == "error" for f in findings), "warnings": sum(f["severity"] == "warning" for f in findings)}


def _enqueue(run_id, solver_seconds):
    from .tasks import run_generator

    try:
        res = run_generator.apply_async((run_id,), time_limit=int(solver_seconds) + 300, soft_time_limit=int(solver_seconds) + 240)
        ScheduleRun.objects.filter(pk=run_id).update(celery_task_id=str(getattr(res, "id", "") or ""))
    except Exception as exc:  # noqa: BLE001 - e.g. broker down: tell the planner instead of leaving a run queued forever
        log.exception("could not queue run %s", run_id)
        ScheduleRun.objects.filter(pk=run_id, status=R.QUEUED).update(
            status=R.FAILED, stage=_("Could not start"), finished_at=timezone.now(),
            log=_("The background worker could not be reached (%(error)s). Check that Celery and Redis are running.") % {"error": type(exc).__name__} + "\n")


def request_cancel(run, user=None):
    if run.status not in (R.QUEUED, R.RUNNING):
        raise UserFacingError(_("This run has already finished."))
    ScheduleRun.objects.filter(pk=run.pk).update(cancel_requested=True)
    if run.status == R.QUEUED:        # not claimed by a worker yet: cancel right away
        ScheduleRun.objects.filter(pk=run.pk, status=R.QUEUED).update(status=R.CANCELLED, stage=_("Cancelled"), finished_at=timezone.now())
    record("generator.cancel", run, user=user)


# --------------------------------------------------------------------------------------------- execution
def _claim(run_id):
    with transaction.atomic():
        run = ScheduleRun.objects.select_for_update().get(pk=run_id)
        if run.status in (R.SUCCEEDED, R.FAILED, R.CANCELLED):
            return None
        if run.status == R.RUNNING:
            beat = run.params.get("heartbeat")
            fresh = beat and timezone.now() - datetime.fromisoformat(beat) < STALE_AFTER
            if fresh:
                return None            # another worker is on it
        run.status, run.started_at = R.RUNNING, timezone.now()
        run.params = {**run.params, "heartbeat": timezone.now().isoformat()}
        run.stage, run.progress, run.log = _("Collecting data"), 2, ""
        run.save()
        return run


class _Progress:
    """Writes progress without clobbering ``cancel_requested`` (column-level updates only)."""

    def __init__(self, run):
        self.run, self.lines = run, []

    def log(self, line):
        self.lines.append(line)
        log.info("run %s: %s", self.run.pk, line)

    def push(self, stage=None, progress=None):
        fields = {"log": "\n".join(self.lines) + "\n", "params": {**self.run.params, "heartbeat": timezone.now().isoformat()}}
        if stage is not None:
            fields["stage"] = stage
        if progress is not None:
            fields["progress"] = min(99, max(0, int(progress)))
        ScheduleRun.objects.filter(pk=self.run.pk).update(**fields)

    def cancel_requested(self):
        return ScheduleRun.objects.filter(pk=self.run.pk, cancel_requested=True).exists()


def _scope(group_ids, affected, base):
    """Groups the new version covers: everything for a full run, otherwise the base version's scope plus the affected groups."""
    if group_ids is None:
        return None
    if base is not None:
        return None if base.scope_group_ids is None else sorted(set(base.scope_group_ids) | set(affected))
    return sorted(affected)


def _vsessions_from(built, placements):
    """Engine placements + the untouched lessons of the base version -> validator sessions (negative ids = not stored yet)."""
    out, i = [], 0
    for p in placements:
        i += 1
        req = built.requirements[p.req_id]
        out.append(V.VSession(id=-i, req_id=req.pk, subject_id=req.subject_id, kind=req.kind, teacher_id=p.teacher_id, room_id=p.room_id,
                              group_ids=tuple(sorted(g.pk for g in req.groups.all())), day=p.day, start=p.slot, span=p.span))
    for s in built.fixed:
        i += 1
        out.append(V.VSession(id=-i, req_id=s.requirement_id, subject_id=s.subject_id, kind=s.kind, teacher_id=s.teacher_id,
                              room_id=s.classroom_id, group_ids=tuple(sorted(g.pk for g in s.groups.all())), day=s.weekday,
                              start=s.start_slot, span=s.span))
    return out


def _rows(vsessions):
    return [{"req_id": s.req_id, "subject_id": s.subject_id, "kind": s.kind, "teacher_id": s.teacher_id, "room_id": s.room_id,
             "group_ids": list(s.group_ids), "day": s.day, "start": s.start, "span": s.span} for s in vsessions]


def execute_run(run_id):
    """Run the generator. Safe to call repeatedly (see module docstring). Returns the run."""
    close_old_connections()
    initial = ScheduleRun.objects.select_related("created_by").filter(pk=run_id).first()
    with language_of(initial.created_by if initial else None):       # stage names, log lines and titles come out in the planner's language
        return _execute_run(run_id)


def _execute_run(run_id):
    run = _claim(run_id)
    if run is None:
        return ScheduleRun.objects.get(pk=run_id)
    prog = _Progress(run)
    t0 = _time.monotonic()
    try:
        _execute(run, prog)
    except Exception as exc:  # noqa: BLE001 - recorded, never raised into Celery's retry loop
        log.exception("generator run %s crashed", run_id)
        prog.log(_("Unexpected error: %(error)s. The technical details are in the server log.") % {"error": type(exc).__name__})
        if settings.DEBUG:
            prog.log(traceback.format_exc())
        run.refresh_from_db()
        run.status, run.stage, run.solver_status = R.FAILED, _("Failed"), run.solver_status or "UNKNOWN"
        run.log = "\n".join(prog.lines) + "\n"
        run.finished_at, run.duration_seconds = timezone.now(), _time.monotonic() - t0
        run.save()
    finally:
        try:
            from apps.notifications.services import notify_generator_result

            run.refresh_from_db()
            if run.status in (R.SUCCEEDED, R.FAILED):
                notify_generator_result(run)
        except Exception:  # noqa: BLE001
            log.exception("could not notify about run %s", run_id)
    return ScheduleRun.objects.get(pk=run_id)


def _execute(run, prog):
    from apps.scheduling.models import ScheduleVersion

    semester = run.semester
    group_ids = list(run.groups.values_list("pk", flat=True)) or None
    base = ScheduleVersion.objects.filter(pk=run.params.get("base_version")).first() if run.params.get("base_version") else None
    built = build_problem(semester, group_ids, base=base)
    problem = built.problem
    prog.log(_("%(requirements)s requirement(s), %(groups)s group(s), %(teachers)s teacher(s), %(rooms)s room(s); %(sessions)s lesson sessions to place.") % {
        "requirements": len(problem.requirements), "groups": len(problem.groups), "teachers": len(problem.teachers), "rooms": len(problem.rooms),
        "sessions": sum(r.sessions for r in problem.requirements)})
    prog.lines.extend(built.notes)
    if not problem.requirements:
        raise UserFacingError(_("Nothing to schedule."))

    prog.push(_("Pre-checks"), 6)
    findings = diagnostics.diagnose(problem)
    for f in findings:
        if f["severity"] == "error":
            prog.log(_("Pre-check: %(message)s") % {"message": pick(f.get("i18n"), f["message"])})

    n = run.variants
    per_variant = max(3.0, run.time_limit_seconds / n)
    results = []                       # dicts: variant, profile, result, placements, report...
    stopped = False

    def monitor_factory(k):
        lo, hi = 10 + 70 * k / n, 10 + 70 * (k + 1) / n

        def monitor(info):
            frac = min(1.0, info["elapsed"] / per_variant)
            ScheduleRun.objects.filter(pk=run.pk).update(progress=int(lo + (hi - lo) * frac),
                                                         params={**run.params, "heartbeat": timezone.now().isoformat(),
                                                                 "best": info.get("best"), "solutions": info.get("solutions")})
            return ScheduleRun.objects.filter(pk=run.pk, cancel_requested=True).exists()
        return monitor

    base_seed = int(run.params.get("seed", 1))
    for k in range(n):
        if prog.cancel_requested():
            stopped = True
            break
        profile = E.PROFILE_ORDER[k % len(E.PROFILE_ORDER)]
        prog.push(_("Solving variant %(variant)s/%(n)s (%(profile)s)") % {"variant": k + 1, "n": n, "profile": PROFILE_LABEL[profile]}, 10 + 70 * k / n)
        params = E.Params(time_limit=per_variant, seed=base_seed + k, workers=settings.SOLVER_WORKERS, profile=profile,
                          monitor=monitor_factory(k), monitor_cleanup=connection.close)
        res = E.solve(problem, params)
        prog.log(_("Variant %(variant)s (%(profile)s): %(status)s in %(seconds).1fs") % {"variant": k + 1, "profile": profile, "status": res.status, "seconds": res.wall_time}
                 + (_(", objective %(value).0f") % {"value": res.objective} if res.objective is not None else ""))
        prog.lines.extend(f"  {line}" for line in res.log)
        results.append({"variant": k + 1, "profile": profile, "result": res, "partial": False})
        if res.cancelled:
            stopped = True
            break
        if not res.has_solution and k == 0:
            break                       # no complete timetable exists (or none found in time): other emphases will not change that

    solved = [r for r in results if r["result"].has_solution]
    if not solved and not stopped:
        prog.push(_("Searching a partial solution"), 82)
        prog.log(_("No complete timetable found; searching for the best partial one to show what cannot be placed."))
        res = E.solve(problem, E.Params(time_limit=min(max(10.0, per_variant), 60.0), seed=base_seed, workers=settings.SOLVER_WORKERS,
                                        allow_unplaced=True, monitor=None, monitor_cleanup=None))
        prog.log(_("Partial search: %(status)s, %(placed)s placed, %(unplaced)s unplaced.") % {"status": res.status, "placed": len(res.placements), "unplaced": len(res.unplaced)})
        first_status = results[0]["result"].status if results else res.status
        results.append({"variant": len(results) + 1, "profile": "partial", "result": res, "partial": True, "strict_status": first_status})
        solved = [r for r in results if r["result"].has_solution]

    prog.push(_("Validating"), 86)
    scope = _scope(group_ids, built.affected_group_ids, base)
    variants_info, valid_candidates = [], []
    shared_ctx = None
    for item in solved:
        res = item["result"]
        vs = _vsessions_from(built, res.placements)
        if shared_ctx is None:
            shared_ctx = V.load_context(semester, scope, vs)
        if ({s.teacher_id for s in vs} - set(shared_ctx.teachers)) or ({s.room_id for s in vs} - set(shared_ctx.rooms)):
            shared_ctx = V.load_context(semester, scope, vs)      # a later variant used other teachers / rooms
        report = V.check(shared_ctx, vs)
        item.update(vsessions=vs, report=report)
        item["score"] = E.evaluate(problem, res.placements)["total"] if res.placements else None
        item["unplaced_n"] = len(res.unplaced)
        if report.ok and not item["partial"]:
            valid_candidates.append(item)
    best = min(valid_candidates, key=lambda r: (r["unplaced_n"], r["score"] if r["score"] is not None else 0, r["variant"]), default=None)

    prog.push(_("Saving"), 92)
    saved = {}
    with transaction.atomic():
        for item in solved:
            res, report = item["result"], item["report"]
            label = (_("Partial result - lessons missing") if item["partial"]
                     else _("Variant %(variant)s · %(profile)s") % {"variant": item["variant"], "profile": PROFILE_LABEL[item["profile"]]})
            version = VS.create_version(semester, _rows(item["vsessions"]), run=run, variant=item["variant"], label=label, user=run.created_by,
                                        scope=scope, solver_status=res.status, objective=res.objective, based_on=base,
                                        recommended=item is best)       # re-validated on the stored rows -> real session ids
            if version.status != VS.ScheduleVersion.Status.VALIDATED and item is best:
                log.warning("run %s: variant %s passed in memory but not after saving", run.pk, item["variant"])
            item["report"] = V.Report(errors=version.validation_errors, warnings=version.validation_warnings, metrics=version.metrics)
            saved[item["variant"]] = version

    # ---- the run record
    shown = best or (solved[0] if solved else None)
    unplaced = []
    if shown:
        per_req = {f["req_id"]: pick(f.get("i18n"), f["message"]) for f in findings if f.get("req_id") and f["severity"] == "error"}
        for rid, idx in shown["result"].unplaced:
            req = built.requirements[rid]
            unplaced.append({"requirement": rid, "label": next((r.label for r in problem.requirements if r.id == rid), str(req)),
                             "session": idx + 1, "reason": per_req.get(rid, _("No time slot, teacher and room fit together with the other lessons."))})
    for item in results:
        res = item["result"]
        version = saved.get(item["variant"])
        variants_info.append({
            "variant": item["variant"], "profile": item["profile"], "profile_label": str(PROFILE_LABEL.get(item["profile"], _("Partial search"))),
            "status": res.status, "objective": res.objective, "score": item.get("score"), "seconds": round(res.wall_time, 1),
            "placed": len(res.placements), "unplaced": len(res.unplaced), "valid": bool(item.get("report") and item["report"].ok and not item["partial"]),
            "violations": len(item["report"].errors) if item.get("report") else None, "recommended": item is best,
            "partial": item["partial"], "version_id": version.pk if version else None, "version_number": version.number if version else None,
            "breakdown": res.breakdown})
    conflicts = [{"source": "pre-check", **f} for f in findings if f["severity"] == "error"]
    if shown and shown.get("report"):
        conflicts += [{"source": "validator", "code": e["code"], "severity": "error", "message": e["message"], "i18n": e.get("i18n", {})}
                      for e in shown["report"].errors[:200]]
    if not solved:
        conflicts.append({"source": "solver", "code": "INFEASIBLE", "severity": "error",
                          "message": _("The solver proved that no timetable satisfies all hard rules.") if results and results[0]["result"].status == "INFEASIBLE"
                          else _("The solver found no timetable in the given time. Increase the calculation time or relax the constraints.")})

    run.refresh_from_db()
    run.variants_info, run.unplaced, run.conflicts = variants_info, unplaced, conflicts
    if shown:
        run.solver_status = ("INFEASIBLE" if shown["partial"] else shown["result"].status)
        run.objective_score = shown["result"].objective
        run.sessions_count = len(shown["result"].placements)
    else:
        run.solver_status = results[0]["result"].status if results else "UNKNOWN"
    if stopped and not solved:
        run.status, run.stage = R.CANCELLED, _("Cancelled")
    else:
        run.status = R.SUCCEEDED
        run.stage = (_("Stopped by the planner - best result kept") if stopped else _("Finished"))
    if best:
        prog.log(_("Recommended: version v%(number)s (%(unplaced)s unplaced, score %(score)s).") % {"number": saved[best["variant"]].number, "unplaced": best["unplaced_n"], "score": best["score"]})
    elif shown:
        prog.log(_("No variant passed the validator without violations; the drafts are kept for inspection but cannot be approved."))
    run.progress, run.log = 100, "\n".join(prog.lines) + "\n"
    run.finished_at = timezone.now()
    run.duration_seconds = (run.finished_at - run.started_at).total_seconds()
    run.save()
    record("generator.finish", run, user=run.created_by, changes={"status": run.status, "solver": run.solver_status, "sessions": run.sessions_count})
