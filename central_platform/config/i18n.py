"""Translatable automatic model-field labels (the same mechanism as in the university instance).

A model field declared without ``verbose_name`` gets Django's automatic label ("admin email"); forms and tables show it capitalised.
``translate_field_labels`` turns every such plain label of this project's models into a lazy translation of the capitalised text.
Migrations are not affected (Django deconstructs the original argument). The matching message ids live in ``config/field_labels.py``
(kept up to date by ``manage.py extract_field_labels``; a test fails when it is stale).
"""
from django.apps import apps
from django.utils.functional import Promise
from django.utils.text import capfirst
from django.utils.translation import gettext_lazy


def _fields():
    for model in apps.get_models():
        if model.__module__.startswith("apps."):
            yield from [*model._meta.local_fields, *model._meta.local_many_to_many]


def translate_field_labels():
    for field in _fields():
        name = field.verbose_name
        if isinstance(name, str) and not isinstance(name, Promise):
            field.verbose_name = gettext_lazy(str(capfirst(name)))


def field_label_ids():
    """The capitalised plain label of every model field (what ``translate_field_labels`` wraps), as catalogue message ids."""
    ids = set()
    for field in _fields():
        name = getattr(field, "_verbose_name", None)
        if name is None:
            name = field.name.replace("_", " ")
        if isinstance(name, str) and not isinstance(name, Promise):
            ids.add(str(capfirst(name)))
    return sorted(ids)
