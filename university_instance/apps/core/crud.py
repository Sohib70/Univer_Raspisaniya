"""Declarative CRUD: one ``Crud`` config -> list page, AJAX table (search/filter/pagination), modal create/edit form,
confirmed delete. Every endpoint enforces permission + row scope and writes an audit record."""
from dataclasses import dataclass, field
from typing import Callable

from django.core.paginator import Paginator
from django.db.models import Q
from django.http import HttpResponseForbidden, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.urls import path, reverse
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from apps.accounts.permissions import has_perm
from apps.audit.services import snapshot

from . import scoping, services
from .decorators import login_required_json
from django.utils.translation import gettext as _


@dataclass
class Column:
    label: str
    accessor: object  # dotted path or callable(obj)
    badge: bool = False
    boolean: bool = False

    def value(self, obj):
        if callable(self.accessor):
            return self.accessor(obj)
        cur = obj
        for part in self.accessor.split("."):
            if cur is None:
                return ""
            display = getattr(cur, f"get_{part}_display", None)
            cur = display() if display else getattr(cur, part)
            if callable(cur):
                cur = cur()
        return "" if cur is None else cur


@dataclass
class Filter:
    param: str
    label: str
    lookup: str
    choices: object  # list of (value, label) or callable(user) -> list


@dataclass
class Crud:
    key: str
    model: type
    form_class: type
    title: str
    singular: str
    icon: str
    columns: list
    search_fields: list = field(default_factory=list)
    filters: list = field(default_factory=list)
    view_perm: str = "directory.view"
    manage_perm: str = ""
    select_related: tuple = ()
    prefetch: tuple = ()
    ordering: tuple = ()
    per_page: int = 20
    header_links: list = field(default_factory=list)   # [(label, url_name, icon)]
    row_links: list = field(default_factory=list)      # [(label, icon, callable(obj)->url)]
    after_save: Callable = None                         # (obj, created, user, form) after the save; may return a dict merged into the JSON reply
    modal_size: str = "lg"
    prefix: str = ""                                    # URL path segment (defaults to ``key``)
    header_actions: list = field(default_factory=list)  # [(label, url_name, icon, confirm_text)] confirmed POST buttons
    row_actions: list = field(default_factory=list)     # [(label, icon, callable(obj)->url, confirm_text, show(obj, user))] confirmed POST buttons
    subtitle: str = ""
    base_filter: Callable = None                        # (queryset) -> queryset: rows that must never be listed / edited here

    @property
    def slug(self):
        return self.prefix or self.key

    def _url(self, suffix, *args):
        return reverse(f"{self.key}_{suffix}", args=args)

    # ---- helpers ---------------------------------------------------------------------------
    def can_view(self, user):
        return has_perm(user, self.view_perm) or self.can_manage(user)

    def can_manage(self, user):
        return bool(self.manage_perm) and has_perm(user, self.manage_perm)

    def queryset(self, user):
        qs = self.model.objects.all()
        if self.select_related:
            qs = qs.select_related(*self.select_related)
        if self.prefetch:
            qs = qs.prefetch_related(*self.prefetch)
        qs = scoping.scoped(user, qs)
        if self.base_filter:
            qs = self.base_filter(qs)
        return qs.order_by(*self.ordering) if self.ordering else qs

    def filtered(self, user, params):
        qs, q = self.queryset(user), params.get("q", "").strip()
        if q and self.search_fields:
            cond = Q()
            for f in self.search_fields:
                cond |= Q(**{f"{f}__icontains": q})
            qs = qs.filter(cond)
        for flt in self.filters:
            v = params.get(f"f_{flt.param}", "")
            if v != "":
                qs = qs.filter(**{flt.lookup: {"true": True, "false": False}.get(v, v)})
        return qs

    def filter_specs(self, user, params):
        out = []
        for flt in self.filters:
            choices = flt.choices(user) if callable(flt.choices) else flt.choices
            out.append({"param": f"f_{flt.param}", "label": flt.label, "choices": choices, "value": params.get(f"f_{flt.param}", "")})
        return out

    def table_context(self, request):
        params = request.GET
        page = Paginator(self.filtered(request.user, params), self.per_page).get_page(params.get("page"))
        manage = self.can_manage(request.user)
        rows = [{"obj": o, "cells": [(c, c.value(o)) for c in self.columns],
                 "links": [(lbl, ic, fn(o)) for lbl, ic, fn in self.row_links],
                 "actions": [(lbl, ic, fn(o), conf) for lbl, ic, fn, conf, show in self.row_actions
                             if show is None or show(o, request.user)] if manage else [],
                 "edit_url": self._url("edit", o.pk) if manage else "", "delete_url": self._url("delete", o.pk) if manage else ""}
                for o in page.object_list]
        filtered = any(params.get(f"f_{f.param}", "") != "" for f in self.filters)
        return {"crud": self, "page": page, "rows": rows, "can_manage": manage, "q": params.get("q", ""), "filtered": filtered,
                "pages": page_window(page), "new_url": self._url("new") if manage else "", "table_url": self._url("table"),
                "qs_keep": "&".join(f"{k}={v}" for k, v in params.items() if k != "page" and v)}

    # ---- views -----------------------------------------------------------------------------
    def urlpatterns(self):
        crud = self

        @login_required_json
        @require_GET
        def list_view(request):
            if not crud.can_view(request.user):
                return HttpResponseForbidden(_("You do not have access to this page."))
            ctx = crud.table_context(request)
            ctx.update({"filters": crud.filter_specs(request.user, request.GET), "title": crud.title,
                        "header_links": [(lbl, url, ic) for lbl, url, ic in crud.header_links],
                        "header_actions": [(lbl, reverse(un), ic, conf) for lbl, un, ic, conf in crud.header_actions] if crud.can_manage(request.user) else []})
            return render(request, "crud/list.html", ctx)

        @login_required_json
        @require_GET
        def table_view(request):
            if not crud.can_view(request.user):
                return HttpResponseForbidden()
            return render(request, "crud/_table.html", crud.table_context(request))

        @login_required_json
        @require_http_methods(["GET", "POST"])
        def form_view(request, pk=None):
            if not crud.can_manage(request.user):
                return HttpResponseForbidden(_("You do not have permission to change this data."))
            obj = get_object_or_404(crud.queryset(request.user), pk=pk) if pk else None
            before = snapshot(obj) if obj else {}
            form = crud.form_class(request.POST or None, request.FILES or None, instance=obj, user=request.user)
            if request.method == "POST":
                if form.is_valid():
                    saved, created = services.save_form(form, before)
                    extra = (crud.after_save(saved, created, request.user, form) if crud.after_save else None) or {}
                    return JsonResponse({"ok": True, "message": (_("%(singular)s created.") if created else _("%(singular)s saved.")) % {"singular": crud.singular.capitalize()}, **extra})
                html = render_to_string("crud/_form.html", {"form": form, "crud": crud, "obj": obj}, request)
                return JsonResponse({"ok": False, "html": html}, status=422)
            return render(request, "crud/_form.html", {"form": form, "crud": crud, "obj": obj})

        @login_required_json
        @require_POST
        def delete_view(request, pk):
            if not crud.can_manage(request.user):
                return JsonResponse({"ok": False, "message": _("You do not have permission to delete this.")}, status=403)
            obj = get_object_or_404(crud.queryset(request.user), pk=pk)
            try:
                services.delete_object(obj)
            except services.UserFacingError as e:
                return JsonResponse({"ok": False, "message": str(e)}, status=409)
            return JsonResponse({"ok": True, "message": _("%(singular)s deleted.") % {"singular": crud.singular.capitalize()}})

        k, u = self.key, self.slug
        return [
            path(f"{u}/", list_view, name=f"{k}_list"),
            path(f"{u}/table/", table_view, name=f"{k}_table"),
            path(f"{u}/new/", form_view, name=f"{k}_new"),
            path(f"{u}/<int:pk>/edit/", form_view, name=f"{k}_edit"),
            path(f"{u}/<int:pk>/delete/", delete_view, name=f"{k}_delete"),
        ]


def page_window(page, span=2):
    """Page numbers to render: first, last and a window around the current page, with '…' for the gaps."""
    total, cur = page.paginator.num_pages, page.number
    wanted = sorted({1, total, *range(max(1, cur - span), min(total, cur + span) + 1)})
    out, prev = [], 0
    for n in wanted:
        if n - prev > 1:
            out.append("…")
        out.append(n)
        prev = n
    return out
