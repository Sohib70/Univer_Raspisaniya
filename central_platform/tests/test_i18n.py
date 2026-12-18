"""Three interface languages in the central platform: complete catalogues, the switcher, translated pages,
and the language chosen for a university reaching its instance (its .env, its first e-mail, its sign-in page)."""
import gettext
import re
from pathlib import Path

import pytest
from django.conf import settings
from django.core import mail
from django.test import Client
from django.urls import reverse
from django.utils import translation

from config.i18n import field_label_ids
from apps.accounts.management.commands.extract_field_labels import render

from .helpers import InstanceHTTP, provision

polib = pytest.importorskip("polib")
pytestmark = pytest.mark.django_db
LOCALE = Path(settings.BASE_DIR) / "locale"
CODES = ["uz", "ru"]
PLACEHOLDER = re.compile(r"%\([A-Za-z_0-9]+\)[-+#0 ]*[0-9]*(?:\.[0-9]+)?[sdif]|%[sd]|%%")
CYRILLIC = re.compile("[\u0400-\u04ff]")


def po(code):
    return polib.pofile(str(LOCALE / code / "LC_MESSAGES" / "django.po"))


# ================================================================================================= catalogues
@pytest.mark.parametrize("code", CODES)
def test_every_message_is_translated_and_none_is_fuzzy(code):
    catalogue = po(code)
    assert len(catalogue) > 200
    assert [e.msgid for e in catalogue if not e.obsolete and not e.translated()] == []
    assert [e.msgid for e in catalogue if "fuzzy" in e.flags or e.obsolete] == []


@pytest.mark.parametrize("code", CODES)
def test_translations_keep_the_placeholders(code):
    broken = []
    for e in po(code):
        forms = list(e.msgstr_plural.values()) if e.msgid_plural else [e.msgstr]
        wanted = sorted(PLACEHOLDER.findall(e.msgid_plural or e.msgid))
        singular_wanted = sorted(PLACEHOLDER.findall(e.msgid))
        if any(sorted(PLACEHOLDER.findall(f)) not in (wanted, singular_wanted) for f in forms):
            broken.append(e.msgid)
    assert broken == []


@pytest.mark.parametrize("code", CODES)
def test_the_compiled_catalogue_is_current(code):
    compiled = gettext.GNUTranslations(open(LOCALE / code / "LC_MESSAGES" / "django.mo", "rb"))
    stale = []
    for e in po(code):
        if e.msgid_plural:
            if any(compiled._catalog.get((e.msgid, int(i))) != t for i, t in e.msgstr_plural.items()):
                stale.append(e.msgid)
        elif compiled._catalog.get(e.msgid) != e.msgstr:
            stale.append(e.msgid)
    assert stale == [], "run `manage.py compilemessages`"


def test_plural_rules_and_scripts():
    assert po("uz").metadata["Plural-Forms"] == "nplurals=2; plural=(n != 1);"
    assert po("ru").metadata["Plural-Forms"].startswith("nplurals=3;")
    assert not any(CYRILLIC.search(e.msgstr) for e in po("uz"))                       # Uzbek is written in Latin script
    assert not any(re.search(r"\b[a-zA-Z]*[oOgG]'[a-zA-Z]", e.msgstr) for e in po("uz"))   # oʻ gʻ use U+02BB, not a plain apostrophe


def test_the_automatic_field_labels_list_is_current():
    path = Path(settings.BASE_DIR) / "config" / "field_labels.py"
    assert path.read_text(encoding="utf-8") == render(), "run `manage.py extract_field_labels`, then makemessages"
    known = {e.msgid for e in po("uz")}
    assert [m for m in field_label_ids() if m not in known] == []


# ================================================================================================= the switcher
def test_the_switcher_is_on_the_sign_in_page_and_in_the_app(admin_client):
    anon = Client().get("/login/").content.decode()
    assert 'action="/i18n/setlang/"' in anon and 'value="uz"' in anon and 'value="ru"' in anon and 'value="en"' in anon
    app = admin_client.get(reverse("dashboard")).content.decode()
    assert 'action="/i18n/setlang/"' in app and '<html lang="en"' in app


def test_choosing_a_language_is_remembered_in_a_cookie(admin_client):
    r = admin_client.post("/i18n/setlang/", {"language": "ru", "next": "/universities/"})
    assert r.status_code == 302 and r["Location"] == "/universities/"
    assert r.cookies[settings.LANGUAGE_COOKIE_NAME].value == "ru"
    page = admin_client.get(reverse("university_list"))
    assert '<html lang="ru"' in page.content.decode() and page["Content-Language"] == "ru"


def test_an_unknown_language_and_a_foreign_redirect_are_ignored(admin_client):
    r = admin_client.post("/i18n/setlang/", {"language": "xx", "next": "https://evil.example/"})
    assert settings.LANGUAGE_COOKIE_NAME not in r.cookies and r["Location"] == "/"


def test_a_visitor_gets_the_browser_language():
    assert '<html lang="uz"' in Client(HTTP_ACCEPT_LANGUAGE="uz,en;q=0.5").get("/login/").content.decode()
    assert f'<html lang="{settings.LANGUAGE_CODE}"' in Client(HTTP_ACCEPT_LANGUAGE="de").get("/login/").content.decode()


# ================================================================================================= pages
PAGES = ["dashboard", "university_list", "university_create", "subscription_list", "release_list", "audit_list"]


@pytest.mark.parametrize("name", PAGES)
@pytest.mark.parametrize("code,nav", [("uz", "Universitetlar"), ("ru", "Университеты"), ("en", "Universities")])
def test_every_main_page_renders_in_every_language(name, code, nav, admin_client):
    admin_client.post("/i18n/setlang/", {"language": code, "next": "/"})
    r = admin_client.get(reverse(name))
    html = r.content.decode()
    assert r.status_code == 200 and f'<html lang="{code}"' in html and nav in html
    if code != "en":
        assert "Universities" not in html and "Dashboard" not in html and "Subscriptions" not in html


def test_status_and_state_words_are_translated_not_raw_codes(admin_client):
    from apps.universities import services
    from apps.universities.forms import UniversityRegistrationForm
    from .helpers import form_data
    form = UniversityRegistrationForm(form_data("i18n-pg"))
    assert form.is_valid()
    uni, _ = services.register_university(form)
    admin_client.post("/i18n/setlang/", {"language": "ru", "next": "/"})
    html = admin_client.get(reverse("university_list")).content.decode()
    assert "Ожидает" in html and ">pending<" not in html
    detail = admin_client.get(reverse("university_detail", args=[uni.slug])).content.decode()
    assert "Язык интерфейса" in detail and "Пробный" in detail and ">pending<" not in detail


def test_the_registration_form_offers_the_language_of_the_university(admin_client):
    html = admin_client.get(reverse("university_create")).content.decode()
    assert 'name="language"' in html and html.count("<option") >= 3
    assert 'value="uz" selected' in html                                     # INSTANCE_DEFAULT_LANGUAGE


def test_the_language_may_be_left_out_by_code_and_gets_the_default():
    from apps.universities.forms import UniversityRegistrationForm
    from .helpers import form_data
    f = UniversityRegistrationForm(form_data("i18n-dflt"))
    assert f.is_valid() and f.cleaned_data["language"] == settings.INSTANCE_DEFAULT_LANGUAGE
    assert not UniversityRegistrationForm(form_data("i18n-bad", language="xx")).is_valid()


def test_messages_follow_the_language(admin_client):
    admin_client.post("/i18n/setlang/", {"language": "uz", "next": "/"})
    r = admin_client.post(reverse("check_all"), follow=True)
    assert "Sogʻliq tekshiruvlari yakunlandi." in r.content.decode()


def test_the_attention_list_speaks_the_language(admin_client):
    from apps.monitoring import selectors
    from apps.provisioning.models import ProvisioningJob
    from apps.universities import services
    from apps.universities.forms import UniversityRegistrationForm
    from .helpers import form_data
    uni, job = services.register_university(UniversityRegistrationForm(form_data("i18n-att")))
    ProvisioningJob.objects.filter(pk=job.pk).update(status="failed", current_step="migrate")
    with translation.override("ru"):
        texts = [a["text"] for a in selectors.attention()]
    assert any("развёртывание завершилось ошибкой на шаге migrate" in t for t in texts)
    with translation.override("en"):
        assert any("provisioning failed at migrate" in a["text"] for a in selectors.attention())


# ================================================================================================= the language reaches the instance
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("e2e_cleanup")
@pytest.mark.parametrize("code,greeting,sign_in", [("ru", "Здравствуйте", "Войти"), ("uz", "Assalomu alaykum", "Kirish")])
def test_the_chosen_language_becomes_the_default_of_the_instance_and_of_its_first_email(code, greeting, sign_in):
    uni, job = provision(language=code)
    assert (uni.status, job.status, uni.language) == ("active", "succeeded", code)
    env = (Path(uni.instance.instance_dir) / ".env").read_text()
    assert f"DEFAULT_LANGUAGE={code}" in env
    message = mail.outbox[-1]
    assert greeting in message.body and bool(CYRILLIC.search(message.subject)) == (code == "ru")
    http = InstanceHTTP(uni.instance.port, uni.instance.subdomain)
    status, _, html = http.request("GET", "/login/")
    assert status == 200 and f'<html lang="{code}"' in html and sign_in in html
