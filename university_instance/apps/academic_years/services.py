"""Academic calendar helpers: the single 'current' year/semester and the lesson-time table."""
from django.db import transaction

from apps.audit.services import record
from apps.scheduling.grid import derive_slots

from .models import AcademicYear, Semester, TimeSlot


@transaction.atomic
def make_current(obj):
    """At most one academic year and one semester are 'current'."""
    obj.__class__.objects.exclude(pk=obj.pk).filter(is_current=True).update(is_current=False)
    if not obj.is_current:
        obj.is_current = True
        obj.save(update_fields=["is_current"])


@transaction.atomic
def rebuild_timeslots(user=None):
    """Replace the TimeSlot table by the grid derived from the instance settings (start time, durations, breaks)."""
    from apps.core.models import InstanceSettings

    cfg = InstanceSettings.load()
    starts, ends = derive_slots(cfg)
    TimeSlot.objects.all().delete()
    TimeSlot.objects.bulk_create([TimeSlot(number=n, start_time=starts[n], end_time=ends[n]) for n in sorted(starts)])
    record("timeslots.rebuild", None, user=user, model="academic_years.TimeSlot", repr_="Lesson times rebuilt from settings",
           changes={"lessons": len(starts)})
    return len(starts)
