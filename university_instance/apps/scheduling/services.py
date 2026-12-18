"""Timetable versions: creation, validation, status workflow, manual edits, comparison and publishing.

Status workflow (``ScheduleVersion.status``)::

    DRAFT --validate ok--> VALIDATED --approve--> APPROVED --publish--> PUBLISHED --(newer one published | archive)--> ARCHIVED
      ^                        |  \\--- revoke ----/
      +---- edit / new errors -+      any status except PUBLISHED can be archived

* Only a VALIDATED version can be approved, only an APPROVED one published (both re-run the validator first), so an invalid
  timetable can never reach the students.
* Publishing archives the previously published version of the semester; nothing is ever deleted.
* DRAFT / VALIDATED versions can be edited. A manual edit is checked against ALL rules and is refused when it introduces a
  new violation (``EditConflict`` carries the readable list). Approved / published / archived versions are edited through
  ``clone_version`` so the history stays intact.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.core.services import UserFacingError

from . import validator as V
from .models import LessonSession, Schedule, ScheduleChange, ScheduleVersion
from django.utils.translation import gettext as _, gettext_lazy

S = ScheduleVersion.Status
EDITABLE = (S.DRAFT, S.VALIDATED)


class EditConflict(UserFacingError):
    """A manual edit would break rules. ``errors`` holds the new violations (validator issue dicts)."""

    def __init__(self, errors):
        self.errors = errors
        super().__init__("; ".join(e["message"] for e in errors[:3]) + (f" (+{len(errors) - 3} more)" if len(errors) > 3 else ""))


# ------------------------------------------------------------------------------------------- helpers
def get_schedule(semester):
    return Schedule.objects.get_or_create(semester=semester)[0]


def _next_number(schedule):
    last = schedule.versions.order_by("-number").values_list("number", flat=True).first()
    return (last or 0) + 1


def log_change(version, action, *, user=None, session_id=None, before=None, after=None, note=""):
    return ScheduleChange.objects.create(version=version, action=action, session_id=session_id, before=before or {},
                                         after=after or {}, note=note[:300], user=user)


def session_row(s):
    return {"weekday": s.weekday, "start_slot": s.start_slot, "span": s.span, "classroom": s.classroom_id,
            "teacher": s.teacher_id, "subject": s.subject_id, "kind": s.kind, "groups": sorted(g.pk for g in s.groups.all())}


def _ensure_state(version, *allowed, action):
    """``action`` is one of ``approved`` / ``revoked`` / ``published`` / ``edited``: each has its own translated sentence."""
    if version.status not in allowed:
        names = ", ".join(str(a.label) for a in allowed)
        status = version.get_status_display().lower()
        text = {
            "approved": _("A %(status)s version cannot be approved. It must be: %(names)s."),
            "revoked": _("The approval of a %(status)s version cannot be revoked. It must be: %(names)s."),
            "published": _("A %(status)s version cannot be published. It must be: %(names)s."),
            "edited": _("A %(status)s version cannot be edited; create an editable copy first. It must be: %(names)s."),
        }[action]
        raise UserFacingError(text % {"status": status, "names": names})


def _apply_report(version, report):
    version.validation_errors = report.errors
    version.validation_warnings = report.warnings
    version.metrics = report.metrics
    version.validated_at = timezone.now()


# ------------------------------------------------------------------------------------------- creation
@transaction.atomic
def create_version(semester, rows, *, run=None, variant=None, label="", user=None, scope=None, solver_status="",
                   objective=None, based_on=None, recommended=False, report=None):
    """Store ``rows`` (dicts with req_id, subject_id, kind, teacher_id, room_id, group_ids, day, start, span) as a new version.

    The validator runs on the stored lessons (unless a fresh ``report`` is passed); the status becomes VALIDATED when the
    result is clean, else DRAFT with the violations attached."""
    schedule = get_schedule(semester)
    version = ScheduleVersion.objects.create(
        schedule=schedule, number=_next_number(schedule), label=label[:120], run=run, variant=variant, solver_status=solver_status,
        objective_score=objective, scope_group_ids=scope, based_on=based_on, created_by=user, is_recommended=recommended)
    sessions = [LessonSession(version=version, requirement_id=r.get("req_id"), subject_id=r["subject_id"], kind=r["kind"],
                              teacher_id=r["teacher_id"], classroom_id=r["room_id"], weekday=r["day"], start_slot=r["start"],
                              span=r["span"]) for r in rows]
    LessonSession.objects.bulk_create(sessions)
    Through = LessonSession.groups.through
    Through.objects.bulk_create([Through(lessonsession_id=s.pk, group_id=g) for s, r in zip(sessions, rows) for g in r["group_ids"]])
    report = report or V.validate_version(version)
    _apply_report(version, report)
    version.status = S.VALIDATED if report.ok else S.DRAFT
    version.save()
    log_change(version, "created", user=user, note=label or (_("Generator run #%(pk)s") % {"pk": run.pk} if run else _("Created")),
               after={"sessions": len(sessions), "errors": len(report.errors), "status": version.status})
    record("schedule.version_create", version, user=user, changes={"sessions": len(sessions), "status": version.status})
    return version


@transaction.atomic
def clone_version(version, user=None, label=""):
    """Editable DRAFT copy of any version (the way to change an approved / published timetable)."""
    rows = [{"req_id": s.requirement_id, "subject_id": s.subject_id, "kind": s.kind, "teacher_id": s.teacher_id,
             "room_id": s.classroom_id, "group_ids": [g.pk for g in s.groups.all()], "day": s.weekday, "start": s.start_slot,
             "span": s.span} for s in version.sessions.prefetch_related("groups")]
    new = create_version(version.schedule.semester, rows, label=label or _("Copy of v%(number)s") % {"number": version.number}, user=user,
                         scope=version.scope_group_ids, based_on=version, solver_status=version.solver_status)
    log_change(version, "cloned", user=user, note=_("Copied to v%(number)s") % {"number": new.number})
    return new


# ------------------------------------------------------------------------------------------- validation + workflow
def revalidate(version, user=None, *, note=""):
    """Run the validator and store the outcome. DRAFT <-> VALIDATED follows the result; other statuses keep theirs."""
    report = V.validate_version(version)
    before = version.status
    _apply_report(version, report)
    if version.status in EDITABLE:
        version.status = S.VALIDATED if report.ok else S.DRAFT
    version.save()
    log_change(version, "validated", user=user, note=note or ("Valid" if report.ok else f"{len(report.errors)} violation(s)"),
               before={"status": before}, after={"status": version.status, "errors": len(report.errors)})
    return report


@transaction.atomic
def approve(version, user):
    version = ScheduleVersion.objects.select_for_update().get(pk=version.pk)
    _ensure_state(version, S.VALIDATED, action="approved")
    report = revalidate(version, user)
    if not report.ok:
        raise UserFacingError(_("The timetable no longer passes validation (%(count)s violation(s)); it was moved back to draft.") % {"count": len(report.errors)})
    version.status, version.approved_by = S.APPROVED, user
    version.save(update_fields=["status", "approved_by"])
    log_change(version, "approved", user=user, before={"status": "VALIDATED"}, after={"status": "APPROVED"})
    record("schedule.approve", version, user=user)
    return version


@transaction.atomic
def revoke_approval(version, user):
    version = ScheduleVersion.objects.select_for_update().get(pk=version.pk)
    _ensure_state(version, S.APPROVED, action="revoked")
    version.status, version.approved_by = S.VALIDATED, None
    version.save(update_fields=["status", "approved_by"])
    log_change(version, "approval_revoked", user=user, before={"status": "APPROVED"}, after={"status": "VALIDATED"})
    return version


@transaction.atomic
def archive(version, user=None, note=""):
    version = ScheduleVersion.objects.select_for_update().get(pk=version.pk)
    if version.status == S.PUBLISHED:
        raise UserFacingError(_("The published timetable cannot be archived directly: publish another version, which archives it."))
    if version.status == S.ARCHIVED:
        return version
    before = version.status
    version.status = S.ARCHIVED
    version.is_recommended = False
    version.save(update_fields=["status", "is_recommended"])
    log_change(version, "archived", user=user, before={"status": before}, after={"status": "ARCHIVED"}, note=note)
    record("schedule.archive", version, user=user)
    return version


@transaction.atomic
def publish(version, user):
    """Publish an APPROVED version; the previously published one is archived (never deleted) and the audience notified."""
    schedule = Schedule.objects.select_for_update().get(pk=version.schedule_id)
    version = ScheduleVersion.objects.select_for_update().get(pk=version.pk)
    _ensure_state(version, S.APPROVED, action="published")
    report = revalidate(version, user)
    if not report.ok:
        raise UserFacingError(_("The timetable no longer passes validation (%(count)s violation(s)); it was moved back to draft.") % {"count": len(report.errors)})
    previous = schedule.versions.filter(status=S.PUBLISHED).exclude(pk=version.pk).first()
    if previous:
        previous.status = S.ARCHIVED
        previous.save(update_fields=["status"])
        log_change(previous, "archived", user=user, before={"status": "PUBLISHED"}, after={"status": "ARCHIVED"},
                   note=_("Replaced by v%(number)s") % {"number": version.number})
    version.status, version.published_at = S.PUBLISHED, timezone.now()
    version.save(update_fields=["status", "published_at"])
    log_change(version, "published", user=user, before={"status": "APPROVED"}, after={"status": "PUBLISHED"})
    record("schedule.publish", version, user=user, changes={"replaced": previous.number if previous else None})
    diff = compare_versions(previous, version) if previous else None
    transaction.on_commit(lambda: _notify_published(version.pk, previous.pk if previous else None))
    return version, diff


# ------------------------------------------------------------------------------------------- manual edits
def _vsessions_with(version, target_id, **changes):
    sessions = V.load_sessions(version)
    out = []
    for s in sessions:
        if s.id == target_id:
            s = V.VSession(**{**s.__dict__, **changes})
        out.append(s)
    return sessions, out


@transaction.atomic
def edit_session(version, session, *, weekday=None, start_slot=None, classroom_id=None, teacher_id=None, user=None):
    """Move / re-room / re-assign one lesson. Refused (``EditConflict``) when it creates a rule violation."""
    version = ScheduleVersion.objects.select_for_update().get(pk=version.pk)
    _ensure_state(version, *EDITABLE, action="edited")
    session = version.sessions.prefetch_related("groups").get(pk=session.pk)
    changes = {k: v for k, v in (("day", weekday), ("start", start_slot), ("room_id", classroom_id), ("teacher_id", teacher_id))
               if v is not None}
    if not changes:
        raise UserFacingError(_("Nothing to change."))
    before_row = session_row(session)
    old, new = _vsessions_with(version, session.pk, **changes)
    ctx = V.load_context(version.schedule.semester, version.scope_group_ids, old + new)
    before_sig = V.check(ctx, old).signatures()
    report = V.check(ctx, new)
    introduced = [e for e in report.errors if V.signature(e) not in before_sig]
    if introduced:
        raise EditConflict(introduced)
    for attr, value in (("weekday", weekday), ("start_slot", start_slot), ("classroom_id", classroom_id), ("teacher_id", teacher_id)):
        if value is not None:
            setattr(session, attr, value)
    session.save()
    session = version.sessions.prefetch_related("groups").get(pk=session.pk)
    _apply_report(version, report)
    version.status = S.VALIDATED if report.ok else S.DRAFT
    version.save()
    log_change(version, "session_edited", user=user, session_id=session.pk, before=before_row, after=session_row(session))
    record("schedule.session_edit", version, user=user, changes={"session": session.pk})
    return session, report


@transaction.atomic
def add_session(version, requirement, *, weekday, start_slot, classroom_id, teacher_id, user=None):
    """Place one more lesson of a requirement (used to finish a draft that has unplaced lessons)."""
    version = ScheduleVersion.objects.select_for_update().get(pk=version.pk)
    _ensure_state(version, *EDITABLE, action="edited")
    sessions = V.load_sessions(version)
    new_id = -1
    added = V.VSession(id=new_id, req_id=requirement.pk, subject_id=requirement.subject_id, kind=requirement.kind, teacher_id=teacher_id,
                       room_id=classroom_id, group_ids=tuple(sorted(g.pk for g in requirement.groups.all())), day=weekday,
                       start=start_slot, span=requirement.block_size)
    ctx = V.load_context(version.schedule.semester, version.scope_group_ids, sessions + [added])
    before_sig = V.check(ctx, sessions).signatures()
    introduced = [e for e in V.check(ctx, sessions + [added]).errors if V.signature(e) not in before_sig]
    if introduced:
        raise EditConflict(introduced)
    obj = LessonSession.objects.create(version=version, requirement=requirement, subject_id=requirement.subject_id, kind=requirement.kind,
                                       teacher_id=teacher_id, classroom_id=classroom_id, weekday=weekday, start_slot=start_slot,
                                       span=requirement.block_size)
    obj.groups.set(requirement.groups.all())
    report = V.validate_version(version)
    _apply_report(version, report)
    version.status = S.VALIDATED if report.ok else S.DRAFT
    version.save()
    obj = version.sessions.prefetch_related("groups").get(pk=obj.pk)
    log_change(version, "session_added", user=user, session_id=obj.pk, after=session_row(obj))
    return obj, report


@transaction.atomic
def delete_session(version, session, *, user=None):
    version = ScheduleVersion.objects.select_for_update().get(pk=version.pk)
    _ensure_state(version, *EDITABLE, action="edited")
    session = version.sessions.prefetch_related("groups").get(pk=session.pk)
    before = session_row(session)
    sid = session.pk
    session.delete()
    report = V.validate_version(version)
    _apply_report(version, report)
    version.status = S.VALIDATED if report.ok else S.DRAFT
    version.save()
    log_change(version, "session_deleted", user=user, session_id=sid, before=before)
    return report


# ------------------------------------------------------------------------------------------- comparison
@dataclass
class Change:
    kind: str            # added | removed | time | room | teacher (a session can carry several)
    key: tuple
    before: dict | None
    after: dict | None
    kinds: tuple = ()


def _snapshot(s):
    return {"id": s.pk, "req": s.requirement_id, "subject": s.subject_id, "subject_code": s.subject.code, "kind": s.kind,
            "day": s.weekday, "start": s.start_slot, "span": s.span, "room": s.classroom_id, "room_label": str(s.classroom),
            "teacher": s.teacher_id, "teacher_name": s.teacher.full_name,
            "groups": sorted(g.pk for g in s.groups.all()), "group_names": sorted(g.name for g in s.groups.all())}


def compare_versions(old, new):
    """Differences from ``old`` to ``new``: sessions are matched per requirement (in time order); the rest are added / removed."""
    def load(v):
        return list(v.sessions.select_related("subject", "classroom__building", "teacher").prefetch_related("groups")) if v else []

    def bucket(rows):
        out = defaultdict(list)
        for s in rows:
            out[s.requirement_id if s.requirement_id else ("x", s.subject_id, s.kind, tuple(sorted(g.pk for g in s.groups.all())))].append(s)
        for lst in out.values():
            lst.sort(key=lambda s: (s.weekday, s.start_slot, s.pk))
        return out

    a, b = bucket(load(old)), bucket(load(new))
    changes = []
    for key in set(a) | set(b):
        la, lb = a.get(key, []), b.get(key, [])
        for x, y in zip(la, lb):
            kinds = tuple(k for k, differs in (("time", (x.weekday, x.start_slot, x.span) != (y.weekday, y.start_slot, y.span)),
                                               ("room", x.classroom_id != y.classroom_id),
                                               ("teacher", x.teacher_id != y.teacher_id)) if differs)
            if kinds:
                changes.append(Change("changed", (key, x.pk), _snapshot(x), _snapshot(y), kinds))
        for x in la[len(lb):]:
            changes.append(Change("removed", (key, x.pk), _snapshot(x), None, ("removed",)))
        for y in lb[len(la):]:
            changes.append(Change("added", (key, y.pk), None, _snapshot(y), ("added",)))
    changes.sort(key=lambda c: ((c.after or c.before)["day"], (c.after or c.before)["start"]))
    summary = defaultdict(int)
    for c in changes:
        for k in c.kinds:
            summary[k] += 1
    return {"changes": changes, "summary": dict(summary), "total": len(changes),
            "same": (len(load(new)) - sum(1 for c in changes if c.kind in ("changed", "added")))}


# ------------------------------------------------------------------------------------------- notifications
def _notify_published(version_id, previous_id):
    """Tell students and teachers what the published timetable means for them. Never raises into the caller."""
    import logging

    from apps.notifications import services as N
    from apps.notifications.models import Notification

    log = logging.getLogger(__name__)
    try:
        from apps.teachers.models import Teacher

        version = ScheduleVersion.objects.select_related("schedule__semester").get(pk=version_id)
        previous = ScheduleVersion.objects.filter(pk=previous_id).first() if previous_id else None
        url = f"/timetable/?version={version.pk}"
        sem = version.schedule.semester
        if previous is None:
            group_ids, teacher_ids = set(), set()
            for s in version.sessions.prefetch_related("groups"):
                teacher_ids.add(s.teacher_id)
                group_ids.update(g.pk for g in s.groups.all())
            from apps.groups.models import Group

            users = list(N.users_for_groups(Group.objects.filter(pk__in=group_ids))) + list(N.users_for_teachers(Teacher.objects.filter(pk__in=teacher_ids)))
            N.notify(users, Notification.Kind.SCHEDULE_PUBLISHED, lambda: _("New timetable published: %(semester)s") % {"semester": sem},
                     lambda: _("Timetable v%(number)s for %(semester)s is now available.") % {"number": version.number, "semester": sem}, url)
            return
        diff = compare_versions(previous, version)
        by_user = defaultdict(lambda: defaultdict(list))
        from apps.groups.models import Group

        for ch in diff["changes"]:
            snaps = [x for x in (ch.before, ch.after) if x]
            groups = Group.objects.filter(pk__in={g for x in snaps for g in x["groups"]})
            teachers = Teacher.objects.filter(pk__in={x["teacher"] for x in snaps})
            audience = list(N.users_for_groups(groups)) + list(N.users_for_teachers(teachers))
            ref = ch.after or ch.before
            what = (ref["subject_code"], ref["kind"], ", ".join(ref["group_names"]))
            for u in audience:
                for k in ch.kinds:
                    by_user[u][k].append(what)
        kind_map = {"time": (Notification.Kind.TIME_CHANGED, gettext_lazy("Lesson time changed")),
                    "room": (Notification.Kind.ROOM_CHANGED, gettext_lazy("Classroom changed")),
                    "teacher": (Notification.Kind.TEACHER_ASSIGNED, gettext_lazy("Teacher assigned")),
                    "added": (Notification.Kind.SCHEDULE_CHANGED, gettext_lazy("Lesson added")),
                    "removed": (Notification.Kind.SCHEDULE_CHANGED, gettext_lazy("Lesson removed"))}
        for user, kinds in by_user.items():
            for k, items in kinds.items():
                nk, title = kind_map[k]

                def subject(k=k, items=items, title=title):
                    return _("%(title)s: %(n)s lesson(s)") % {"title": title, "n": len(items)}

                def body(items=items):
                    listed = ", ".join(f"{code} {V.kind_name(kind)} ({groups})" for code, kind, groups in items[:5])
                    more = _(" and %(n)s more") % {"n": len(items) - 5} if len(items) > 5 else ""
                    return _("%(items)s%(more)s. Timetable v%(new)s replaces v%(old)s.") % {"items": listed, "more": more, "new": version.number, "old": previous.number}
                N.notify([user], nk, subject, body, url)
    except Exception:  # noqa: BLE001
        log.exception("could not send publish notifications for version %s", version_id)
