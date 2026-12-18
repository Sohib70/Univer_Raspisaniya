"""Small presentation helpers shared by every template."""
from django import template

register = template.Library()

_FULL_WIDTH_INPUTS = {"textarea", "checkbox_select_multiple"}


@register.filter
def colclass(bound_field):
    """Bootstrap column for a form field: wide widgets span the row, everything else is half-width."""
    widget = bound_field.field.widget
    name = widget.__class__.__name__
    if name in ("Textarea", "CheckboxSelectMultiple", "SelectMultiple", "ClearableFileInput") or getattr(widget, "is_full_width", False):
        return "col-12"
    return "col-md-6"


@register.filter
def is_checkbox(bound_field):
    return bound_field.field.widget.__class__.__name__ == "CheckboxInput"


@register.filter
def is_pills(bound_field):
    return bound_field.field.widget.__class__.__name__ == "CheckboxSelectMultiple"


@register.filter
def initials(user):
    name = (user.get_full_name() or user.username or "?").strip()
    parts = [p for p in name.replace("@", " ").replace(".", " ").split() if p]
    return ("".join(p[0] for p in parts[:2]) or "?").upper()


@register.filter
def hue(value):
    """Stable colour (0-359) derived from an id, so one subject keeps its colour on every timetable."""
    try:
        return (int(value) * 47 + 13) % 360
    except (TypeError, ValueError):
        return sum(ord(c) for c in str(value)) % 360


@register.filter
def get_item(mapping, key):
    try:
        return mapping.get(key)
    except AttributeError:
        return None


@register.simple_tag
def querystring(request, **kw):
    q = request.GET.copy()
    for k, v in kw.items():
        if v in (None, ""):
            q.pop(k, None)
        else:
            q[k] = v
    return q.urlencode()
