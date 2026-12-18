"""Input validation for manual timetable edits.

Choice fields are built from the user's own scope (``scoping.teachers``), so a scoped editor can neither see nor submit a
teacher outside it. Whether the CHANGE is allowed (clashes, qualification, room type, loads ...) is decided by the
independent validator inside ``services.edit_session`` / ``add_session`` - forms only check that the input is well formed.
"""
from __future__ import annotations

from django import forms

from apps.classrooms.models import Classroom
from apps.core import scoping
from apps.teachers.models import Teacher

from .grid import load_grid
from django.utils.translation import gettext as _


def room_queryset(session_kind, subject, students=0, current_id=None):
    """Active rooms that fit the lesson: the subject's room type if it names one, else laboratory vs regular room."""
    qs = Classroom.objects.select_related("building__campus", "room_type")
    need = getattr(subject, f"{session_kind}_room_type_id", None) if subject is not None else None
    base = qs.filter(status="active")
    base = base.filter(room_type_id=need) if need else base.filter(room_type__is_lab=(session_kind == "lab"))
    if current_id:
        base = qs.filter(pk=current_id) | base
    return base.distinct().order_by("building__campus__name", "building__code", "number")


def teacher_queryset(user, session_kind, subject, current_id=None):
    """Active teachers qualified for the subject and kind, within the editor's scope (the current teacher always stays listed)."""
    flag = {"lecture": "can_lecture", "practice": "can_practice", "lab": "can_lab"}.get(session_kind)
    qs = Teacher.objects.filter(is_active=True)
    if subject is not None and flag:
        qs = qs.filter(**{"qualifications__subject": subject, f"qualifications__{flag}": True})
    qs = scoping.teachers(user, qs)
    if current_id:
        qs = Teacher.objects.filter(pk=current_id) | qs
    return qs.distinct().order_by("full_name")


class PlacementForm(forms.Form):
    """Where a lesson goes. Empty room / teacher means "keep" when editing and "use the default" when adding."""

    weekday = forms.IntegerField(min_value=0, max_value=6)
    start_slot = forms.IntegerField(min_value=1, max_value=24)
    classroom = forms.ModelChoiceField(queryset=Classroom.objects.none(), required=False)
    teacher = forms.ModelChoiceField(queryset=Teacher.objects.none(), required=False)

    def __init__(self, *args, user, kind, subject, current_room=None, current_teacher=None, **kw):
        super().__init__(*args, **kw)
        self.grid = load_grid()
        self.fields["classroom"].queryset = room_queryset(kind, subject, current_id=current_room)
        self.fields["teacher"].queryset = teacher_queryset(user, kind, subject, current_id=current_teacher)

    def clean_weekday(self):
        day = self.cleaned_data["weekday"]
        if day not in self.grid.days:
            raise forms.ValidationError(_("That is not a working day."))
        return day

    def clean_start_slot(self):
        slot = self.cleaned_data["start_slot"]
        if not self.grid.has_slot(slot):
            raise forms.ValidationError(_("Choose a lesson between %(first_slot)s and %(last_slot)s.") % {"first_slot": self.grid.first_slot, "last_slot": self.grid.last_slot})
        return slot
