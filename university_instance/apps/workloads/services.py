"""Lesson requirements: generated from the curriculum, plus teacher assignment.

``generate_requirements`` is idempotent: running it twice changes nothing. Rules
-------------------------------------------------------------------------------
* every ``CurriculumItem`` of the semester yields one AUTO requirement per kind (lecture / practice / lab) that has lessons;
  ``sessions_per_week = <kind>s_per_week // <kind>_block`` and ``block_size = <kind>_block``;
* the groups of an item are the ACTIVE groups of the item's programme and course. A group whose ``semester_number`` is set
  and differs from the item's expected number ((course - 1) * 2 + term) is ignored (it studies another semester);
* ``lecture_stream`` -> ONE joint lecture requirement for all those groups; everything else -> one requirement per group;
* re-running updates changed rows in place (so Workload / locked teachers survive), creates missing rows and deletes AUTO
  rows that are no longer wanted. MANUAL rows are never touched;
* when ``groups`` is given only items that have one of those groups are processed (a stream always keeps its whole group set).
"""
from django.db import transaction

from apps.audit.services import record
from apps.core.services import UserFacingError
from apps.scheduling.validator import kind_name

from . import validators
from .models import LessonRequirement, Workload
from django.utils.translation import gettext as _

KINDS = (("lecture", "lectures_per_week", "lecture_block"),
         ("practice", "practices_per_week", "practice_block"),
         ("lab", "labs_per_week", "lab_block"))


def expected_semester_number(item):
    return (item.course - 1) * 2 + item.semester.term


def item_groups(item):
    from apps.groups.models import Group

    groups = Group.objects.filter(is_active=True, program_id=item.program_id, course=item.course).order_by("name")
    expected = expected_semester_number(item)
    return [g for g in groups if g.semester_number in (None, expected)]


def _req_key(req, item):
    """Identity of an existing AUTO requirement: (item, kind, 'stream' | group id)."""
    ids = sorted(g.pk for g in req.groups.all())
    if req.kind == "lecture" and item.lecture_stream:
        return (item.pk, req.kind, "stream")
    return (item.pk, req.kind, ids[0] if len(ids) == 1 else tuple(ids))


@transaction.atomic
def generate_requirements(semester, *, groups=None, user=None):
    from apps.curriculum.models import CurriculumItem

    items = list(CurriculumItem.objects.filter(semester=semester).select_related("subject", "program", "semester"))
    scope = {g.pk if hasattr(g, "pk") else g for g in groups} if groups is not None else None
    created = updated = deleted = 0
    skipped = []

    wanted = {}   # key -> dict(item, kind, groups, sessions, block)
    processed_items = set()
    for item in items:
        item_grps = item_groups(item)
        label = _("%(subject)s (%(programme)s, course %(course)s)") % {"subject": item.subject.name, "programme": item.program.code, "course": item.course}
        if scope is not None and not any(g.pk in scope for g in item_grps):
            continue
        processed_items.add(item.pk)
        if not item_grps:
            skipped.append({"item_id": item.pk, "subject": item.subject.name,
                            "reason": _("No active groups for programme %(programme)s, course %(course)s.") % {"programme": item.program.code, "course": item.course}})
            continue
        for kind, per_week_attr, block_attr in KINDS:
            per_week, block = getattr(item, per_week_attr), max(1, getattr(item, block_attr))
            if per_week <= 0:
                continue
            sessions = per_week // block
            if per_week % block or sessions == 0:
                skipped.append({"item_id": item.pk, "subject": item.subject.name,
                                "reason": _("%(label)s: %(n)s %(kind)s lessons per week cannot be split into blocks of %(block)s.") % {
                                    "label": label, "n": per_week, "kind": kind_name(kind), "block": block}})
                continue
            spec = {"item": item, "kind": kind, "sessions": sessions, "block": block}
            if kind == "lecture" and item.lecture_stream:
                wanted[(item.pk, kind, "stream")] = {**spec, "groups": item_grps}
            else:
                for g in item_grps:
                    wanted[(item.pk, kind, g.pk)] = {**spec, "groups": [g]}

    existing = {}
    auto_qs = (LessonRequirement.objects.filter(semester=semester, source=LessonRequirement.Source.AUTO)
               .select_related("curriculum_item").prefetch_related("groups"))
    for req in auto_qs:
        if req.curriculum_item_id is None:
            deleted += 1
            req.delete()
            continue
        if req.curriculum_item_id not in processed_items:
            if scope is None:        # item vanished from processing (no lessons left): stale
                pass
            else:
                continue
        existing[_req_key(req, req.curriculum_item)] = req

    for key, spec in wanted.items():
        req = existing.pop(key, None)
        gids = {g.pk for g in spec["groups"]}
        if req is None:
            req = LessonRequirement.objects.create(
                semester=semester, curriculum_item=spec["item"], subject=spec["item"].subject, kind=spec["kind"],
                sessions_per_week=spec["sessions"], block_size=spec["block"], source=LessonRequirement.Source.AUTO)
            req.groups.set(gids)
            created += 1
            continue
        changed = False
        for attr, value in (("subject_id", spec["item"].subject_id), ("sessions_per_week", spec["sessions"]),
                            ("block_size", spec["block"])):
            if getattr(req, attr) != value:
                setattr(req, attr, value)
                changed = True
        if changed:
            req.save()
        if {g.pk for g in req.groups.all()} != gids:
            req.groups.set(gids)
            changed = True
        updated += int(changed)

    for req in existing.values():    # AUTO rows nobody wants any more
        if scope is None or req.curriculum_item_id in processed_items:
            req.delete()
            deleted += 1

    record("requirements.generate", None, user=user, model="workloads.LessonRequirement", object_id=str(semester.pk),
           repr_=f"Requirements for {semester}",
           changes={"created": created, "updated": updated, "deleted": deleted, "skipped": len(skipped)})
    return {"created": created, "updated": updated, "deleted": deleted, "skipped": skipped}


@transaction.atomic
def assign_teacher(requirement, teacher, *, locked=True, user=None):
    """Give a requirement a teacher. Checks the qualification always, and the weekly load for locked assignments."""
    validators.validate_teacher_for_requirement(requirement, teacher)
    if locked:
        validators.validate_teacher_load(requirement, teacher)
    workload, created = Workload.objects.update_or_create(requirement=requirement,
                                                          defaults={"teacher": teacher, "locked": locked})
    record("workload.assign", workload, user=user,
           changes={"requirement": requirement.pk, "teacher": teacher.pk, "locked": locked, "created": created})
    return workload


@transaction.atomic
def clear_teacher(requirement, *, user=None):
    workload = Workload.objects.filter(requirement=requirement).first()
    if workload is None:
        raise UserFacingError(_("This requirement has no teacher assigned."))
    snapshot = {"requirement": requirement.pk, "teacher": workload.teacher_id, "locked": workload.locked}
    workload.delete()
    record("workload.clear", None, user=user, model="workloads.Workload", object_id=str(requirement.pk),
           repr_=f"Teacher cleared from {requirement}", changes=snapshot)
