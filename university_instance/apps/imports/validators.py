"""Cell-level coercion for Excel imports, plus the two error types used while checking a row.

Everything here is pure (no database): a raw cell value goes in, a clean python value or a ``CellError`` comes out.
Messages are written for the person who edits the spreadsheet.
"""
import re
from datetime import date, datetime, time
from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext as _

from .parsers import strip_apostrophes


class CellError(Exception):
    """One problem with one cell. The message is shown to the user, prefixed by the column name."""


class RowError(Exception):
    """All problems found in one row (a list of ready-to-show messages)."""

    def __init__(self, messages):
        self.messages = list(messages)
        super().__init__("; ".join(self.messages))


_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
TRUE_WORDS = {"1", "true", "yes", "y", "ha", "da", "on", "\u0434\u0430", "\u0438\u0441\u0442\u0438\u043d\u0430"}
FALSE_WORDS = {"0", "false", "no", "n", "yoq", "net", "off", "\u043d\u0435\u0442", "\u043b\u043e\u0436\u044c"}      # apostrophes are stripped before matching: yo'q -> yoq

# Every spelling accepted for each weekday: English, Uzbek (Latin) and Russian. Apostrophes are stripped before matching.
WEEKDAY_WORDS = {
    0: ("mon", "monday", "du", "dush", "dushanba", "\u043f\u043d", "\u043f\u043e\u043d", "\u043f\u043e\u043d\u0435\u0434\u0435\u043b\u044c\u043d\u0438\u043a"),
    1: ("tue", "tues", "tuesday", "se", "sesh", "seshanba", "\u0432\u0442", "\u0432\u0442\u043e\u0440\u043d\u0438\u043a"),
    2: ("wed", "wednesday", "chor", "chorshanba", "\u0441\u0440", "\u0441\u0440\u0435\u0434\u0430"),
    3: ("thu", "thur", "thurs", "thursday", "pay", "payshanba", "\u0447\u0442", "\u0447\u0435\u0442\u0432\u0435\u0440\u0433"),
    4: ("fri", "friday", "ju", "jum", "juma", "\u043f\u0442", "\u043f\u044f\u0442\u043d\u0438\u0446\u0430"),
    5: ("sat", "saturday", "sha", "shan", "shanba", "\u0441\u0431", "\u0441\u0443\u0431\u0431\u043e\u0442\u0430"),
    6: ("sun", "sunday", "yak", "yaksh", "yakshanba", "\u0432\u0441", "\u0432\u043e\u0441\u043a\u0440\u0435\u0441\u0435\u043d\u044c\u0435"),
}
_WEEKDAY_LOOKUP = {w: d for d, words in WEEKDAY_WORDS.items() for w in words}


def is_blank(value):
    return value is None or (isinstance(value, str) and not value.strip())


def clean_text(value, max_len=255):
    """Cell -> stripped single string (control characters removed), or None when the cell is empty.

    Numbers typed into a text column (a student ID such as 12345) come back as '12345', not '12345.0'.
    """
    if is_blank(value):
        return None
    if isinstance(value, bool):
        text = "TRUE" if value else "FALSE"
    elif isinstance(value, float):
        text = str(int(value)) if value.is_integer() else repr(value)
    elif isinstance(value, (datetime, date, time)):
        text = value.isoformat()
    else:
        text = str(value)
    text = _CONTROL.sub("", text).strip()
    if not text:
        return None
    if len(text) > max_len:
        raise CellError(_("is too long (%(count)s characters, the limit is %(max_len)s).") % {"count": len(text), "max_len": max_len})
    return text


def to_int(value, lo=None, hi=None):
    if is_blank(value):
        return None
    if isinstance(value, bool):
        raise CellError(_("must be a whole number."))
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and value.is_integer():
        number = int(value)
    else:
        text = str(value).strip().replace(" ", "")
        if not re.fullmatch(r"[+-]?\d+(\.0+)?", text):
            raise CellError(_("must be a whole number (got '%(clean_text)s').") % {"clean_text": clean_text(value, 40)})
        number = int(float(text))
    if lo is not None and number < lo:
        raise CellError(_("must be at least %(lo)s.") % {"lo": lo})
    if hi is not None and number > hi:
        raise CellError(_("must be at most %(hi)s.") % {"hi": hi})
    return number


def to_bool(value):
    if is_blank(value):
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    word = strip_apostrophes(value).strip().lower()
    if word in TRUE_WORDS:
        return True
    if word in FALSE_WORDS:
        return False
    raise CellError(_("must be yes or no."))


def _norm(text):
    return re.sub(r"[\s_\-]+", "", strip_apostrophes(text).strip().lower())


def _label_spellings(label):
    """The label of a choice in every interface language (labels are lazy strings, so each one is read under its own language)."""
    found = set()
    for code, __ in settings.LANGUAGES:
        with translation.override(code):
            found.add(_norm(str(label)))
    return found


def to_choice(value, choices):
    """Match a cell against ``choices`` = [(stored value, label), ...] by value or by label in any interface language.

    Case, spaces, '_', '-' and apostrophes are ignored, so 'Kunduzgi', 'kunduzgi', 'Очная' and 'full time' all work.
    """
    if is_blank(value):
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    wanted = _norm(value)
    for stored, label in choices:
        if wanted == _norm(stored) or wanted in _label_spellings(label):
            return stored
    allowed = ", ".join(str(stored) for stored, _ in choices)
    raise CellError(_("'%(clean_text)s' is not valid. Use one of: %(allowed)s.") % {"clean_text": clean_text(value, 40), "allowed": allowed})


def _weekday_of(token):
    if token.isdigit():
        n = int(token)
        if 1 <= n <= 7:
            return n - 1          # ISO numbers: 1 = Monday ... 7 = Sunday
        raise CellError(_("weekday number '%(token)s' must be between 1 (Monday) and 7 (Sunday).") % {"token": token})
    day = _WEEKDAY_LOOKUP.get(strip_apostrophes(token).lower())
    if day is None:
        raise CellError(_("unknown weekday '%(token)s'. Use names such as Mon, Tue or Mon-Fri, or numbers 1-7.") % {"token": token})
    return day


def to_weekdays(value):
    """'Mon-Fri', 'Mon, Wed, Fri', '1-5' ... -> sorted list of weekday numbers (0 = Monday)."""
    if is_blank(value):
        return None
    text = re.sub(r"\s*[-–—]\s*", "-", str(clean_text(value, 120)))
    days = set()
    for token in filter(None, re.split(r"[,;/\s]+", text)):
        if "-" in token:
            first, __, last = token.partition("-")
            a, b = _weekday_of(first), _weekday_of(last)
            if a > b:
                raise CellError(_("the range '%(token)s' goes backwards.") % {"token": token})
            days.update(range(a, b + 1))
        else:
            days.add(_weekday_of(token))
    if not days:
        raise CellError(_("choose at least one weekday."))
    return sorted(days)


def split_codes(value):
    """'A1, B2; C3' -> ['A1', 'B2', 'C3'] (empty cell -> [])."""
    text = clean_text(value, 1000)
    return [part.strip() for part in re.split(r"[,;\n]+", text) if part.strip()] if text else []


def escape_formula(value):
    """Spreadsheet formula injection guard for cells WE write: text starting with = + - @ is stored as plain text."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value
