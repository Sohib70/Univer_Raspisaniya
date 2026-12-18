"""Weekly availability grid shared by teachers (busy / preferred) and classrooms (not available).

One page per owner: rows are the lesson numbers, columns the working weekdays. Clicking a cell cycles through the allowed
states; Save replaces all rows of the owner in one transaction and writes an audit record. The page is usable by a manager
(``manage_perm``) and, for teachers, by the teacher themself (their own busy/preferred times).
"""
import json
from dataclasses import dataclass

from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_http_methods

from apps.accounts.permissions import has_perm
from apps.audit.services import record
from apps.scheduling.grid import load_grid

from . import scoping
from .models import WEEKDAY_NAMES
from django.utils.translation import gettext as _


@dataclass
class AvailabilityConfig:
    key: str                    # url name prefix
    owner_model: type
    slot_model: type
    owner_field: str            # FK name on the slot model
    manage_perm: str
    title: str
    back_url_name: str
    kinds: tuple                # (value, label, css) cycled on click; "" (free) is always first
    kind_field: str = ""        # slot-model field holding the kind ("" = single state)
    allow_self: bool = False    # the owner (teacher) may edit their own grid
    hint: str = ""


def _can_edit(cfg, user, owner):
    if has_perm(user, cfg.manage_perm):
        return True
    return bool(cfg.allow_self and getattr(owner, "user_id", None) == user.pk)


def build_view(cfg: AvailabilityConfig):
    @login_required
    @require_http_methods(["GET", "POST"])
    def view(request, pk):
        qs = scoping.scoped(request.user, cfg.owner_model.objects.all())
        owner = get_object_or_404(qs, pk=pk)
        if not _can_edit(cfg, request.user, owner):
            return HttpResponseForbidden(_("You cannot edit this availability."))
        grid = load_grid()
        rel = {cfg.owner_field: owner}

        if request.method == "POST":
            try:
                payload = json.loads(request.body or b"{}")
                cells = payload["cells"]
            except (ValueError, KeyError, TypeError):
                return JsonResponse({"ok": False, "message": _("Malformed request.")}, status=400)
            allowed = {k[0] for k in cfg.kinds if k[0]}
            rows, seen = [], set()
            for c in cells:
                try:
                    wd, slot, kind = int(c["weekday"]), int(c["slot"]), c.get("kind", "")
                except (KeyError, TypeError, ValueError):
                    return JsonResponse({"ok": False, "message": _("Malformed cell.")}, status=400)
                if wd not in grid.days or not grid.has_slot(slot) or (wd, slot) in seen:
                    return JsonResponse({"ok": False, "message": _("Invalid cell: day %(wd)s, lesson %(slot)s.") % {"wd": wd, "slot": slot}}, status=400)
                if not kind:        # a free cell has no row
                    continue
                if cfg.kind_field and kind not in allowed:
                    return JsonResponse({"ok": False, "message": _("Invalid state '%(kind)s'.") % {"kind": kind}}, status=400)
                seen.add((wd, slot))
                row = cfg.slot_model(weekday=wd, slot_number=slot, **rel)
                if cfg.kind_field:
                    setattr(row, cfg.kind_field, kind)
                rows.append(row)
            with transaction.atomic():
                before = cfg.slot_model.objects.filter(**rel).count()
                cfg.slot_model.objects.filter(**rel).delete()
                cfg.slot_model.objects.bulk_create(rows)
                record("availability.save", owner, changes={"cells_before": before, "cells_after": len(rows)})
            return JsonResponse({"ok": True, "message": _("Availability saved."), "reload": False})

        existing = {(r.weekday, r.slot_number): (getattr(r, cfg.kind_field) if cfg.kind_field else cfg.kinds[0][0])
                    for r in cfg.slot_model.objects.filter(**rel)}
        rows = [{"slot": n, "start": grid.starts[n], "end": grid.ends[n],
                 "cells": [{"weekday": d, "kind": existing.get((d, n), "")} for d in grid.days]} for n in grid.slots]
        return render(request, "availability.html", {
            "cfg": cfg, "owner": owner, "title": _("%(title)s: %(owner)s") % {"title": cfg.title, "owner": owner}, "days": [(d, str(WEEKDAY_NAMES[d])) for d in grid.days],
            "rows": rows, "kinds": cfg.kinds, "states_json": json.dumps([k[0] for k in cfg.kinds])})

    return view
