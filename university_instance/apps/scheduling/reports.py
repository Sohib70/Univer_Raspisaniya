"""Read models for the version detail screen: validation report, quality charts, change history and version comparison.

Only planners open that screen (see ``version_views``), so nothing here applies a data scope: it describes ONE stored version.
All lookups are batched (a fixed number of queries whatever the size of the report).
"""
from __future__ import annotations

from collections import Counter, defaultdict

from django.urls import NoReverseMatch, reverse
from django.utils.translation import gettext as _, gettext_lazy

from apps.core.models import WEEKDAY_NAMES, WEEKDAY_SHORT

from apps.core.i18n import pick

from .models import LessonSession, ScheduleVersion
from .validator import kind_name


def status_label(code):
    """A version status code (DRAFT ...) as a word in the current language."""
    return str(dict(ScheduleVersion.Status.choices).get(str(code).upper(), str(code).capitalize()))

SHORT_DAY = WEEKDAY_SHORT


# ------------------------------------------------------------------------------------------- validation report
def _session_info(version, ids):
    """``{session id: {"label", "when", "link"}}`` for the lessons an issue refers to."""
    if not ids:
        return {}
    rows = (LessonSession.objects.filter(version=version, pk__in=ids).select_related("subject").prefetch_related("groups"))
    info = {}
    for s in rows:
        groups = sorted(s.groups.all(), key=lambda g: g.name)
        link = None
        try:
            base = reverse("timetable")
            link = f"{base}?version={version.pk}&mode=group&entity={groups[0].pk}&focus={s.pk}" if groups else f"{base}?version={version.pk}&focus={s.pk}"
        except NoReverseMatch:
            pass
        info[s.pk] = {"id": s.pk, "label": f"{s.subject.code} {kind_name(s.kind)} · {', '.join(g.name for g in groups) or _('no group')}",
                      "when": _("%(day)s lesson %(slot)s") % {"day": SHORT_DAY.get(s.weekday, s.weekday), "slot": f"{s.start_slot}" + (f"–{s.start_slot + s.span - 1}" if s.span > 1 else "")},
                      "link": link}
    return info


def validation_report(version):
    """Errors and warnings grouped by rule, each with the offending lessons (``items`` keep the validator's own messages)."""
    errors, warnings = version.validation_errors or [], version.validation_warnings or []
    wanted = {sid for issue in (*errors, *warnings) for sid in issue.get("sessions", [])}
    info = _session_info(version, list(wanted))

    def group(issues):
        by_code = defaultdict(list)
        for issue in issues:
            by_code[issue.get("code", "?")].append(issue)
        out = []
        for code, items in sorted(by_code.items(), key=lambda kv: (-len(kv[1]), kv[0])):
            out.append({"code": code, "title": _(items[0].get("title", code)), "count": len(items),
                        "items": [{"message": pick(i.get("i18n") or {}, i["message"]), "sessions": [info[s] for s in i.get("sessions", []) if s in info]} for i in items]})
        return out

    return {"errors": group(errors), "warnings": group(warnings), "error_count": len(errors), "warning_count": len(warnings)}


# ------------------------------------------------------------------------------------------- quality figures
METRIC_LABELS = [("group_gaps", gettext_lazy("Group gaps"), gettext_lazy("empty lessons inside a group's day"), "bi-hourglass-split"),
                 ("teacher_gaps", gettext_lazy("Teacher gaps"), gettext_lazy("empty lessons inside a teacher's day"), "bi-person-dash"),
                 ("rooms_used", gettext_lazy("Rooms used"), gettext_lazy("different classrooms"), "bi-door-open"),
                 ("teachers_used", gettext_lazy("Teachers used"), gettext_lazy("different teachers"), "bi-person-workspace"),
                 ("avg_room_fill_percent", gettext_lazy("Room fill"), gettext_lazy("average percentage of seats taken"), "bi-pie-chart"),
                 ("teacher_preference_misses", gettext_lazy("Preference misses"), gettext_lazy("lessons outside preferred hours"), "bi-hand-thumbs-down")]


def version_stats(version, working_days=None, slots=None):
    """Numbers for the charts: lessons per weekday, lessons per lesson number, lessons per kind."""
    per_day, per_slot, per_kind = Counter(), Counter(), Counter()
    for weekday, start, span, kind in LessonSession.objects.filter(version=version).values_list("weekday", "start_slot", "span", "kind"):
        per_day[weekday] += span
        per_kind[kind] += 1
        for slot in range(start, start + span):
            per_slot[slot] += 1
    days = sorted(set(working_days or ()) | set(per_day))
    nums = sorted(set(slots or ()) | set(per_slot))
    return {"days": [str(WEEKDAY_NAMES.get(d, d)) for d in days], "per_day": [per_day.get(d, 0) for d in days],
            "slots": [str(n) for n in nums], "per_slot": [per_slot.get(n, 0) for n in nums],
            "kinds": dict(per_kind), "total": sum(per_day.values())}


def metric_cards(version):
    m = version.metrics or {}
    cards = []
    for key, label, hint, icon in METRIC_LABELS:
        if key in m:
            value = f"{m[key]}%" if key == "avg_room_fill_percent" else m[key]
            cards.append({"key": key, "label": label, "hint": hint, "icon": icon, "value": value})
    return cards


# ------------------------------------------------------------------------------------------- change history
ACTION_STYLE = {
    "created": ("bi-plus-circle", "indigo", gettext_lazy("Version created")), "validated": ("bi-shield-check", "indigo", gettext_lazy("Validated")),
    "approved": ("bi-patch-check", "cyan", gettext_lazy("Approved")), "approval_revoked": ("bi-arrow-counterclockwise", "amber", gettext_lazy("Approval revoked")),
    "published": ("bi-broadcast", "green", gettext_lazy("Published")), "archived": ("bi-archive", "gray", gettext_lazy("Archived")),
    "cloned": ("bi-copy", "indigo", gettext_lazy("Copied")),
    "session_edited": ("bi-pencil-square", "amber", gettext_lazy("Lesson changed")), "session_added": ("bi-plus-square", "green", gettext_lazy("Lesson added")),
    "session_deleted": ("bi-trash", "red", gettext_lazy("Lesson deleted")),
}


def _ids(changes, key):
    out = set()
    for ch in changes:
        for side in (ch.before or {}, ch.after or {}):
            v = side.get(key)
            if isinstance(v, int):
                out.add(v)
            elif isinstance(v, list):
                out.update(x for x in v if isinstance(x, int))
    return out


def history(version, limit=100):
    """Newest-first list of what happened to the version, with ids resolved to readable names."""
    from apps.classrooms.models import Classroom
    from apps.groups.models import Group
    from apps.subjects.models import Subject
    from apps.teachers.models import Teacher

    total = version.changes.count()
    changes = list(version.changes.select_related("user")[:limit])
    rooms = {r.pk: str(r) for r in Classroom.objects.filter(pk__in=_ids(changes, "classroom"))}
    teachers = dict(Teacher.objects.filter(pk__in=_ids(changes, "teacher")).values_list("pk", "full_name"))
    subjects = dict(Subject.objects.filter(pk__in=_ids(changes, "subject")).values_list("pk", "code"))
    groups = dict(Group.objects.filter(pk__in=_ids(changes, "groups")).values_list("pk", "name"))

    def when(row):
        if "weekday" not in row:
            return ""
        end = f"–{row['start_slot'] + row.get('span', 1) - 1}" if row.get("span", 1) > 1 else ""
        return _("%(day)s lesson %(slot)s") % {"day": SHORT_DAY.get(row["weekday"], row["weekday"]), "slot": f"{row['start_slot']}{end}"}

    def what(row):
        g = ", ".join(groups.get(x, f"#{x}") for x in row.get("groups", []))
        return f"{subjects.get(row.get('subject'), '?')} {kind_name(row.get('kind', ''))}" + (f" ({g})" if g else "")

    out = []
    for ch in changes:
        icon, tone, title = ACTION_STYLE.get(ch.action, ("bi-dot", "gray", ch.action.replace("_", " ").capitalize()))
        title = str(title)
        details = []
        before, after = ch.before or {}, ch.after or {}
        if ch.action == "session_edited":
            details.append(what(after or before))
            if when(before) != when(after):
                details.append(_("Time: %(before)s → %(after)s") % {"before": when(before), "after": when(after)})
            if before.get("classroom") != after.get("classroom"):
                details.append(_("Room: %(before)s → %(after)s") % {"before": rooms.get(before.get("classroom"), "?"), "after": rooms.get(after.get("classroom"), "?")})
            if before.get("teacher") != after.get("teacher"):
                details.append(_("Teacher: %(before)s → %(after)s") % {"before": teachers.get(before.get("teacher"), "?"), "after": teachers.get(after.get("teacher"), "?")})
        elif ch.action == "session_added":
            details.append(_("%(what)s at %(when)s, room %(room)s, %(teacher)s") % {"what": what(after), "when": when(after), "room": rooms.get(after.get("classroom"), "?"),
                                                                           "teacher": teachers.get(after.get("teacher"), "?")})
        elif ch.action == "session_deleted":
            details.append(_("%(what)s (was %(when)s, room %(room)s)") % {"what": what(before), "when": when(before), "room": rooms.get(before.get("classroom"), "?")})
        elif ch.action in ("approved", "approval_revoked", "published", "archived", "validated"):
            if before.get("status") and after.get("status") and before["status"] != after["status"]:
                details.append(f"{status_label(before['status'])} → {status_label(after['status'])}")
            if ch.action == "validated" and "errors" in after:
                details.append(_("%(n)s violation(s)") % {"n": after["errors"]} if after["errors"] else _("No violations"))
        elif ch.action == "created" and after:
            details.append(_("%(lessons)s lessons, %(errors)s violation(s), status %(status)s") % {
                "lessons": after.get("sessions", 0), "errors": after.get("errors", 0), "status": status_label(after.get("status", ""))})
        out.append({"id": ch.pk, "icon": icon, "tone": tone, "title": title, "details": [d for d in details if d], "note": ch.note,
                    "user": (ch.user.display_name if ch.user else _("System")), "at": ch.created_at, "session_id": ch.session_id})
    return {"items": out, "total": total, "truncated": total > len(changes)}


# ------------------------------------------------------------------------------------------- comparison
def compare_view(diff, times, limit=250):
    """Template-ready rows for ``services.compare_versions`` output (``times``: slot -> (start, end) datetime.time)."""
    def pos(snap):
        end = f"–{snap['start'] + snap['span'] - 1}" if snap["span"] > 1 else ""
        t = times.get(snap["start"])
        return f"{SHORT_DAY.get(snap['day'], snap['day'])} {snap['start']}{end}" + (f" ({t[0]:%H:%M})" if t else "")

    rows = []
    for c in diff["changes"][:limit]:
        ref = c.after or c.before
        rows.append({"kind": c.kind, "kinds": c.kinds, "subject": f"{ref['subject_code']} {kind_name(ref['kind'])}", "groups": ", ".join(ref["group_names"]),
                     "before": {"pos": pos(c.before), "room": c.before["room_label"], "teacher": c.before["teacher_name"]} if c.before else None,
                     "after": {"pos": pos(c.after), "room": c.after["room_label"], "teacher": c.after["teacher_name"]} if c.after else None})
    s = diff["summary"]
    return {"rows": rows, "total": diff["total"], "shown": len(rows), "same": diff["same"],
            "summary": [("added", s.get("added", 0), "green"), ("removed", s.get("removed", 0), "red"), ("time", s.get("time", 0), "amber"),
                        ("room", s.get("room", 0), "cyan"), ("teacher", s.get("teacher", 0), "indigo")]}
