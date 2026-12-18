"""Small helpers for translated text that is stored or sent outside a request."""
from contextlib import contextmanager

from django.conf import settings
from django.utils import translation
from django.utils.functional import lazy
from django.utils.translation import gettext


def english(value):
    """The English (source) text of a translatable value. System records such as the audit trail are written in English."""
    with translation.override("en"):
        return str(value)


@contextmanager
def language_of(user):
    """Run a block in a person's own language: their saved choice, else the university's default language."""
    code = getattr(user, "language", "") or settings.LANGUAGE_CODE
    with translation.override(code):
        yield code


def multilingual(make):
    """Build a text once per interface language: ``{"en": ..., "uz": ..., "ru": ...}``.

    Used for text that is stored with a record (validation findings, generator diagnostics) and shown later to someone who may
    read another language than the person who caused it. ``make`` is a callable returning the text, evaluated under each language.
    """
    out = {}
    for code, __ in settings.LANGUAGES:
        with translation.override(code):
            out[code] = str(make())
    return out


def pick(texts, fallback=""):
    """The text in the current language from a ``multilingual`` mapping (falls back to English, then to ``fallback``)."""
    if not isinstance(texts, dict):
        return texts or fallback
    code = (translation.get_language() or settings.LANGUAGE_CODE).split("-")[0]
    return texts.get(code) or texts.get("en") or fallback


def lazy_fmt(msgid, **params):
    """A translated text with ``%(name)s`` values that is evaluated when shown (for class-level form messages).

    Mark the text with ``gettext_noop("...")`` at the call so it lands in the message catalogue.
    """
    return lazy(lambda: gettext(msgid) % params, str)()


def translate_field_labels():
    """Make the automatic model-field labels translatable.

    A model field declared without ``verbose_name`` gets Django's automatic one ("first name"); forms, unique-constraint
    errors and tables show it capitalised ("First name"). Here every such plain name of this project's models becomes a lazy
    translation of the capitalised text. The migration state is not touched (Django deconstructs the original argument).
    The matching message ids are listed in ``apps/core/field_labels.py`` (kept in sync by ``manage.py extract_field_labels``).
    """
    from django.apps import apps
    from django.utils.functional import Promise
    from django.utils.text import capfirst
    from django.utils.translation import gettext_lazy

    for model in apps.get_models():
        if not model.__module__.startswith("apps."):
            continue
        for field in [*model._meta.local_fields, *model._meta.local_many_to_many]:
            name = field.verbose_name
            if isinstance(name, str) and not isinstance(name, Promise):
                field.verbose_name = gettext_lazy(str(capfirst(name)))


def field_label_ids():
    """Every plain (not yet lazy) model-field label of this project, capitalised, as the catalogue msgid."""
    from django.apps import apps
    from django.utils.functional import Promise
    from django.utils.text import capfirst

    ids = set()
    for model in apps.get_models():
        if not model.__module__.startswith("apps."):
            continue
        for field in [*model._meta.local_fields, *model._meta.local_many_to_many]:
            name = getattr(field, "_verbose_name", None)
            if name is None:
                name = field.name.replace("_", " ")
            if isinstance(name, str) and not isinstance(name, Promise):
                ids.add(str(capfirst(name)))
    return sorted(ids)
