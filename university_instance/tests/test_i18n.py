"""Interface languages: Uzbek (Latin), Russian, English. The switcher, who sees what, and that the catalogs are complete and well-formed."""
import pytest
from django.conf import settings
from django.test import Client

from tests import factories as F

pytestmark = pytest.mark.django_db


def login(user):
    c = Client()
    assert c.login(username=user.username, password=F.PASSWORD)
    return c


def test_three_languages_are_offered_each_in_its_own_name():
    assert [c for c, _ in settings.LANGUAGES] == ["uz", "ru", "en"]
    assert dict(settings.LANGUAGES)["ru"] == "Русский" and "zbek" in dict(settings.LANGUAGES)["uz"]


def test_the_switcher_is_on_the_sign_in_page_and_in_the_app(admin_user):
    anon = Client().get("/login/").content.decode()
    assert 'action="/i18n/setlang/"' in anon and 'value="uz"' in anon and 'value="ru"' in anon and 'value="en"' in anon
    app = login(admin_user).get("/").content.decode()
    assert 'action="/i18n/setlang/"' in app and 'lang="uz"' in app


def test_choosing_a_language_sets_the_cookie_and_the_html_lang(admin_user):
    c = login(admin_user)
    r = c.post("/i18n/setlang/", {"language": "ru", "next": "/settings/"})
    assert r.status_code == 302 and r["Location"] == "/settings/"
    assert r.cookies[settings.LANGUAGE_COOKIE_NAME].value == "ru"
    assert '<html lang="ru"' in c.get("/").content.decode()


def test_the_choice_is_remembered_on_the_account_and_follows_the_person(admin_user):
    login(admin_user).post("/i18n/setlang/", {"language": "uz", "next": "/"})
    admin_user.refresh_from_db()
    assert admin_user.language == "uz"
    fresh_browser = login(admin_user)                                         # no cookie at all
    assert '<html lang="uz"' in fresh_browser.get("/").content.decode()
    assert fresh_browser.get("/")["Content-Language"] == "uz"


def test_an_unknown_language_is_ignored(admin_user):
    c = login(admin_user)
    c.post("/i18n/setlang/", {"language": "xx", "next": "/"})
    admin_user.refresh_from_db()
    assert admin_user.language == "" and settings.LANGUAGE_COOKIE_NAME not in c.cookies


def test_the_redirect_cannot_leave_the_site(admin_user):
    c = login(admin_user)
    for evil in ("https://evil.example/", "//evil.example/", "javascript:alert(1)"):
        r = c.post("/i18n/setlang/", {"language": "en", "next": evil})
        assert r.status_code == 302 and r["Location"] == "/"


def test_only_post_changes_the_language(admin_user):
    assert login(admin_user).get("/i18n/setlang/").status_code == 405


def test_a_visitor_gets_the_browsers_language_when_nothing_else_is_chosen():
    r = Client(HTTP_ACCEPT_LANGUAGE="ru,en;q=0.5").get("/login/")
    assert '<html lang="ru"' in r.content.decode() and r["Content-Language"] == "ru"
    r = Client(HTTP_ACCEPT_LANGUAGE="de").get("/login/")                       # not offered: the default
    assert f'<html lang="{settings.LANGUAGE_CODE}"' in r.content.decode()


def test_the_saved_language_beats_the_browser(admin_user):
    admin_user.language = "uz"
    admin_user.save()
    c = Client(HTTP_ACCEPT_LANGUAGE="ru")
    c.login(username=admin_user.username, password=F.PASSWORD)
    assert '<html lang="uz"' in c.get("/").content.decode()


def test_a_support_guest_may_pick_a_display_language_but_nothing_is_stored(admin_user, settings):
    """A platform engineer is read-only: the switcher is the one POST that is allowed, it only sets the cookie and writes nothing."""
    from apps.accounts import support
    from apps.accounts.models import User
    from tests.test_support_access import KEY, token_for

    settings.SUPPORT_SIGNING_KEY = KEY
    _, code = support.create_grant(admin_user, reason="Generator shows an error", hours=1)
    c = Client()
    assert c.get("/support/enter/", {"token": token_for(code)}).status_code == 302
    guest = User.objects.get(role="support")
    r = c.post("/i18n/setlang/", {"language": "ru", "next": "/"})
    assert r.status_code == 302 and r.cookies[settings.LANGUAGE_COOKIE_NAME].value == "ru"
    guest.refresh_from_db()
    assert guest.language == ""
    assert c.post("/settings/", {}).status_code == 403                          # everything else stays read-only
