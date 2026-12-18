import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client

pytestmark = pytest.mark.django_db


def test_health_ok():
    r = Client().get("/health/")
    assert r.status_code == 200 and r.json()["database"] == "ok"


def test_bootstrap_is_idempotent_and_hides_password(monkeypatch, capsys):
    monkeypatch.setenv("INSTANCE_ADMIN_PASSWORD", "Sup3r-Secret-Pw!")
    for _ in range(2):
        call_command("bootstrap_instance", admin_email="a@u.uz", admin_name="Ali Valiyev")
    out = capsys.readouterr().out
    assert "Sup3r-Secret-Pw!" not in out
    U = get_user_model()
    assert U.objects.filter(username="a@u.uz").count() == 1
    assert U.objects.get(username="a@u.uz").check_password("Sup3r-Secret-Pw!")


def test_login_and_home():
    U = get_user_model()
    U.objects.create_user("t@u.uz", password="x-Pass-12345", role="teacher")
    c = Client()
    assert c.get("/", follow=False).status_code == 302
    assert c.login(username="t@u.uz", password="x-Pass-12345")
    # Teachers and students only ever want their own timetable: the dashboard sends them there (the module exists now).
    home = c.get("/")
    assert home.status_code == 302 and home["Location"] == "/timetable/"
    assert c.get("/timetable/").status_code == 200
