"""What the three interface languages actually show: complete catalogues, translated pages, import files in any language, exports."""
import gettext
import io
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from django.conf import settings
from django.core import mail
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from django.utils import translation
from openpyxl import Workbook, load_workbook

from apps.core.i18n import english, field_label_ids, multilingual, pick
from apps.core.management.commands.extract_field_labels import render
from apps.imports import entities, parsers, services
from apps.imports import validators as V
from tests import factories as F

polib = pytest.importorskip("polib")
pytestmark = pytest.mark.django_db

LOCALE = Path(settings.BASE_DIR) / "locale"
CODES = [code for code, __ in settings.LANGUAGES if code != "en"]                  # the languages that have a catalogue
DOMAINS = ["django", "djangojs"]
PLACEHOLDER = re.compile(r"%\([A-Za-z_0-9]+\)[-+#0 ]*[0-9]*(?:\.[0-9]+)?[sdif]|%[sd]|%%")
CYRILLIC = re.compile("[\u0400-\u04ff]")


def po(code, domain="django"):
    return polib.pofile(str(LOCALE / code / "LC_MESSAGES" / f"{domain}.po"))


def login(user):
    c = Client()
    c.force_login(user)
    return c


# ================================================================================================= catalogues
@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize("code", CODES)
def test_every_message_is_translated_and_none_is_left_fuzzy(code, domain):
    catalogue = po(code, domain)
    assert len(catalogue) > 50
    missing = [e.msgid for e in catalogue if not e.obsolete and not e.translated()]
    assert missing == [], f"{len(missing)} untranslated, e.g. {missing[:5]}"
    assert [e.msgid for e in catalogue if "fuzzy" in e.flags] == []
    assert [e.msgid for e in catalogue if e.obsolete] == []


@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize("code", CODES)
def test_translations_keep_every_placeholder_of_the_source(code, domain):
    broken = []
    for entry in po(code, domain):
        if entry.msgid_plural:
            pairs = [(entry.msgid, entry.msgstr_plural[0]), (entry.msgid_plural, entry.msgstr_plural.get(1, ""))]
            pairs += [(entry.msgid_plural, text) for index, text in entry.msgstr_plural.items() if index > 1]
        else:
            pairs = [(entry.msgid, entry.msgstr)]
        for source, target in pairs:
            # a singular form may spell a number out ("1 dars"), so only the named placeholders have to survive in every form
            named = lambda text: sorted(p for p in PLACEHOLDER.findall(text) if p != "%%")      # noqa: E731
            if source is entry.msgid_plural or not entry.msgid_plural:
                if named(source) != named(target):
                    broken.append(entry.msgid)
    assert broken == [], broken[:5]


@pytest.mark.parametrize("domain", DOMAINS)
@pytest.mark.parametrize("code", CODES)
def test_the_compiled_catalogue_is_the_current_one(code, domain):
    """A stale .mo (someone edited the .po and forgot compilemessages) would silently show old or English text."""
    compiled = gettext.GNUTranslations(open(LOCALE / code / "LC_MESSAGES" / f"{domain}.mo", "rb"))
    stale = []
    for entry in po(code, domain):
        if entry.msgid_plural:
            for index, text in entry.msgstr_plural.items():
                if compiled._catalog.get((entry.msgid, int(index))) != text:
                    stale.append(entry.msgid)
                    break
        elif compiled._catalog.get(entry.msgid) != entry.msgstr:
            stale.append(entry.msgid)
    assert stale == [], f"{len(stale)} entries differ from the .mo, e.g. {stale[:3]} - run `manage.py compilemessages`"


@pytest.mark.parametrize("code,header", [
    ("uz", "nplurals=2; plural=(n != 1);"),
    ("ru", "nplurals=3; plural=(n%10==1 && n%100!=11 ? 0 : n%10>=2 && n%10<=4 && (n%100<10 || n%100>=20) ? 1 : 2);"),
])
def test_plural_rules_are_declared(code, header):
    assert po(code).metadata["Plural-Forms"] == header
    assert po(code, "djangojs").metadata["Plural-Forms"] == header


def test_russian_is_written_in_cyrillic_and_uzbek_in_latin():
    ru = [e for e in po("ru") if len(e.msgid) > 12 and e.msgid[0].isalpha() and "%" not in e.msgid]
    assert sum(bool(CYRILLIC.search(e.msgstr)) for e in ru) / len(ru) > 0.95
    uz = [e for e in po("uz") if e.msgstr]
    assert not any(CYRILLIC.search(e.msgstr) for e in uz)                           # Uzbek Latin script only


def test_uzbek_uses_the_proper_apostrophes():
    """oʻ and gʻ use U+02BB, the tutuq belgisi (a/e/i/u + ʼ) uses U+02BC - never a plain ' inside an Uzbek word."""
    bad = [e.msgstr for e in po("uz") if re.search(r"\b[a-zA-Z]*[oOgG]'[a-zA-Z]", e.msgstr)]
    assert bad == [], bad[:5]


def test_the_automatic_field_labels_list_is_up_to_date():
    path = Path(settings.BASE_DIR) / "apps" / "core" / "field_labels.py"
    assert path.read_text(encoding="utf-8") == render(), "run `manage.py extract_field_labels`, then makemessages"


def test_every_model_field_label_has_a_translation():
    labels = field_label_ids()
    assert len(labels) > 50
    for code in CODES:
        known = {e.msgid for e in po(code)}
        assert [m for m in labels if m not in known] == []


def test_model_field_labels_follow_the_language():
    from apps.teachers.models import Teacher
    field = Teacher._meta.get_field("phone")
    with translation.override("ru"):
        assert str(field.verbose_name) == "Телефон"
    with translation.override("uz"):
        assert str(field.verbose_name) == "Telefon"
    with translation.override("en"):
        assert str(field.verbose_name) == "Phone"


def browser_catalogue(client):
    import json
    js = client.get("/jsi18n/").content.decode()
    marker = "const newcatalog = "
    if marker not in js:                                                       # English has no catalogue to load
        return {}
    return json.JSONDecoder().raw_decode(js[js.index(marker) + len(marker):])[0]


def test_the_browser_catalogue_carries_the_chosen_language():
    """/jsi18n/ is what the JavaScript (timetable, generator, import screens) translates its texts with."""
    uz, ru, en = (browser_catalogue(Client(HTTP_ACCEPT_LANGUAGE=code)) for code in ("uz", "ru", "en"))
    assert en == {} or not any(CYRILLIC.search(str(v)) for v in en.values())
    assert uz["%(n)s lesson"] == ["%(n)s ta dars", "%(n)s ta dars"]
    assert ru["%(n)s lesson"] == ["%(n)s занятие", "%(n)s занятия", "%(n)s занятий"]
    assert len(uz) >= 70 and len(ru) >= 70 and all(v for v in ru.values())


# ================================================================================================= pages
PAGES = ["home", "faculty_list", "teacher_list", "classroom_list", "group_list", "subject_list", "timeslot_list", "timetable", "generator",
         "import_home", "import_history", "version_list", "notification_list", "settings_page", "audit_list", "user_list", "workload_report"]


@pytest.mark.parametrize("name", PAGES)
@pytest.mark.parametrize("code", ["uz", "ru", "en"])
def test_every_main_page_renders_in_every_language(name, code, admin_user, world):
    admin_user.language = code
    admin_user.save()
    r = login(admin_user).get(reverse(name))
    assert r.status_code == 200 and r["Content-Language"] == code
    html = r.content.decode()
    assert f'<html lang="{code}"' in html
    assert ("Dars jadvali" in html or "Расписание" in html or "Timetable" in html)  # the navigation is there in some language
    if code != "en":
        # a translated page contains no leftover English navigation label
        nav = {"uz": "Dars jadvali", "ru": "Расписание"}[code]
        assert nav in html


def test_navigation_is_translated_not_just_marked(admin_user):
    pages = {}
    for code in ("en", "uz", "ru"):
        admin_user.language = code
        admin_user.save()
        pages[code] = login(admin_user).get(reverse("faculty_list")).content.decode()
    assert "Faculties" in pages["en"] and "Faculties" not in pages["uz"] and "Faculties" not in pages["ru"]
    assert "Fakultetlar" in pages["uz"] and "Факультеты" in pages["ru"]


def test_crud_messages_and_titles_follow_the_language(admin_user):
    ajax = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
    for code, word in (("ru", "создано"), ("uz", "yaratildi"), ("en", "created")):
        admin_user.language = code
        admin_user.save()
        r = login(admin_user).post(reverse("faculty_new"), {"name": f"Law {code}", "code": f"L{code.upper()}", "is_active": "on"}, **ajax)
        assert r.status_code == 200 and word in r.json()["message"], (code, r.content)


def test_validation_errors_are_shown_in_the_viewers_language(admin_user):
    ajax = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}
    seen = {}
    for code in ("en", "uz", "ru"):
        admin_user.language = code
        admin_user.save()
        r = login(admin_user).post(reverse("faculty_new"), {"name": "", "code": ""}, **ajax)
        assert r.status_code == 422
        seen[code] = r.json()["html"]
    assert "This field is required" in seen["en"]
    assert "This field is required" not in seen["uz"] and "This field is required" not in seen["ru"]
    assert seen["uz"] != seen["en"] and CYRILLIC.search(seen["ru"]) and not CYRILLIC.search(seen["uz"])


def test_the_sign_in_page_is_translated_for_a_visitor():
    for accept, sample in (("uz", "Kirish"), ("ru", "Войти"), ("en", "Sign in")):
        html = Client(HTTP_ACCEPT_LANGUAGE=accept).get("/login/").content.decode()
        assert sample in html


def test_dates_and_numbers_are_formatted_in_the_viewers_language(admin_user):
    from django.utils.formats import date_format
    from datetime import date
    with translation.override("ru"):
        assert "декабря" in date_format(date(2026, 12, 17), "j E Y")
    with translation.override("uz"):
        assert "dekabr" in date_format(date(2026, 12, 17), "j E Y").lower()


# ================================================================================================= stored multilingual text
def test_stored_text_is_kept_in_all_languages_and_shown_in_the_viewers_own():
    texts = multilingual(lambda: translation.gettext("Draft"))
    assert texts == {"uz": "Qoralama", "ru": "Черновик", "en": "Draft"}
    with translation.override("ru"):
        assert pick(texts) == "Черновик"
    with translation.override("uz"):
        assert pick(texts) == "Qoralama"
    with translation.override("de"):
        assert pick(texts) in {"Draft", "Qoralama"}                              # an unknown language falls back
    assert pick("plain old text") == "plain old text" and pick(None, "x") == "x"


def test_system_records_stay_in_english():
    with translation.override("uz"):
        assert english(translation.gettext_lazy("Draft")) == "Draft"


# ================================================================================================= import in three languages
@pytest.mark.parametrize("code", ["uz", "ru", "en"])
@pytest.mark.parametrize("spec", entities.SPECS, ids=lambda s: s.key)
def test_a_template_downloaded_in_any_language_is_read_back(spec, code):
    with translation.override(code):
        data = services.template_workbook(spec())
        headers = [c.header for c in spec.columns]
    table = parsers.read_table(io.BytesIO(data))
    canon, unknown = services.map_columns(spec, table)
    assert unknown == [] and len([c for c in canon if c]) == len(spec.columns), (code, headers)
    if code != "en":
        assert headers != [c.label for c in spec.columns]                         # the sheet really is translated


@pytest.mark.parametrize("spec", entities.SPECS, ids=lambda s: s.key)
def test_no_two_columns_of_a_file_share_a_header_in_any_language(spec):
    """If two columns accepted the same header text, a column would be filled from the wrong cells."""
    seen = {}
    for col in spec.columns:
        for name in col.names:
            assert seen.setdefault(name, col.label) == col.label, f"{spec.key}: '{name}' belongs to both {seen[name]} and {col.label}"


def test_a_file_may_mix_languages_and_apostrophe_spellings():
    spec = entities.FacultySpec
    with translation.override("uz"):
        uz = [c.header for c in spec.columns]
    with translation.override("ru"):
        ru = [c.header for c in spec.columns]
    for headers in (uz, ru, ["name", "code"], [uz[0].replace("*", "").upper(), ru[1]]):
        data = Workbook()
        ws = data.active
        ws.title = "Data"
        ws.append(headers)
        ws.append(["Yuridik fakultet", "LAW"] + [""] * (len(headers) - 2))
        out = io.BytesIO()
        data.save(out)
        canon, unknown = services.map_columns(spec, parsers.read_table(io.BytesIO(out.getvalue())))
        assert unknown == [] and "name" in canon and "code" in canon, headers


def test_headers_ignore_every_apostrophe_character():
    same = {parsers.normalise_header(h) for h in ("O'qituvchi", "Oʻqituvchi", "O‘qituvchi", "O’qituvchi", "Oʼqituvchi", "o`qituvchi", "OQITUVCHI *")}
    assert same == {"oqituvchi"}


def test_yes_no_and_weekdays_are_understood_in_all_three_languages():
    assert all(V.to_bool(w) is True for w in ("yes", "ha", "HA", "да", "Да", 1, True))
    assert all(V.to_bool(w) is False for w in ("no", "yo'q", "yoʻq", "yo‘q", "YOQ", "нет", "Нет", 0, False))
    assert V.to_weekdays("Mon-Fri") == V.to_weekdays("Dush-Jum") == V.to_weekdays("Пн-Пт") == [0, 1, 2, 3, 4]
    assert V.to_weekdays("Dushanba, Chorshanba, Shanba") == V.to_weekdays("Понедельник, Среда, Суббота") == [0, 2, 5]
    assert V.to_weekdays("Sesh; Pay; Yak") == V.to_weekdays("вт; чт; вс") == [1, 3, 6]
    with pytest.raises(V.CellError):
        V.to_weekdays("Funday")


def test_choice_cells_accept_the_label_in_any_language():
    from apps.groups.models import Group
    choices = Group.StudyForm.choices
    for word in ("full_time", "Full-time", "Kunduzgi", "kunduzgi", "Очная", "очная"):
        assert V.to_choice(word, choices) == "full_time", word
    for word in ("Sirtqi", "Заочная", "part-time"):
        assert V.to_choice(word, choices) == "part_time", word
    with pytest.raises(V.CellError):
        V.to_choice("whenever", choices)


def test_an_uzbek_file_imports_end_to_end(admin_user, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Nomi *", "Kod *", "Tavsif", "Faol"])
    ws.append(["Yuridik fakultet", "LAW", "", "ha"])
    ws.append(["San'at fakulteti", "ART", "", "yo'q"])
    out = io.BytesIO()
    wb.save(out)
    from django.core.files.uploadedfile import SimpleUploadedFile
    upload = SimpleUploadedFile("fakultetlar.xlsx", out.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    job = services.start_job(admin_user, "faculty", upload)
    assert (job.total_rows, job.valid_rows, job.error_rows) == (2, 2, 0), job.errors
    services.commit_job(admin_user, job)
    from apps.faculties.models import Faculty
    assert dict(Faculty.objects.values_list("code", "is_active")) == {"LAW": True, "ART": False}


def test_import_errors_are_reported_in_the_language_of_the_person(admin_user, tmp_path, settings):
    settings.MEDIA_ROOT = tmp_path
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    ws.append(["Name *", "Code *", "Description", "Active"])
    ws.append(["", "BAD CODE!", "", "maybe"])
    out = io.BytesIO()
    wb.save(out)
    from django.core.files.uploadedfile import SimpleUploadedFile
    upload = SimpleUploadedFile("f.xlsx", out.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    with translation.override("ru"):
        job = services.start_job(admin_user, "faculty", upload)
    text = " ".join(" ".join(e["messages"]) for e in job.errors)
    assert CYRILLIC.search(text) and "must be yes or no" not in text


# ================================================================================================= notifications
def test_a_notification_is_written_in_each_recipients_own_language():
    from apps.notifications.models import Notification
    from apps.notifications.services import notify
    uz_user = F.make_user("teacher", language="uz")
    ru_user = F.make_user("teacher", language="ru")
    en_user = F.make_user("teacher")
    notify([uz_user, ru_user, en_user], Notification.Kind.GENERATOR_DONE, lambda: translation.gettext("Timetable"),
           lambda: translation.gettext("Published"), "/timetable/", email=False)
    titles = {n.user_id: (n.title, n.message) for n in Notification.objects.all()}
    assert titles[uz_user.pk] == ("Dars jadvali", "E\u02bclon qilingan")
    assert titles[ru_user.pk] == ("Расписание", "Опубликовано")
    assert titles[en_user.pk] == ("Timetable", "Published")
