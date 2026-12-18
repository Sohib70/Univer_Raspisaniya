"""Group size rules. A group must fit into a room, otherwise it can never be scheduled."""
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _


def largest_lecture_room_capacity():
    """Seats of the biggest ACTIVE non-laboratory classroom, or None while no classroom exists yet."""
    from apps.classrooms.models import Classroom

    return (Classroom.objects.filter(status=Classroom.Status.ACTIVE, room_type__is_lab=False)
            .order_by("-capacity").values_list("capacity", flat=True).first())


def validate_group_fits_rooms(size, label=None):
    label = label or _("The group")
    cap = largest_lecture_room_capacity()
    if cap is not None and size > cap:
        raise ValidationError(_("%(label)s would have %(size)s students, but the largest classroom seats only %(cap)s. Split the group or add a larger classroom first.") % {"label": label, "size": size, "cap": cap})
