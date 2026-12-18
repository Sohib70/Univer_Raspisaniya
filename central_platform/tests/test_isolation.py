"""Security: two universities must not be able to reach each other's data - verified against REAL
PostgreSQL roles, REAL instance processes and a deliberately polluted parent environment."""
import os
import types
from pathlib import Path
from unittest import mock

import psycopg2
import pytest
from django.conf import settings
from django.test import Client

from apps.instance_manager import runner
from apps.instance_manager.models import InstanceRegistry
from apps.universities.models import UniversityRegistry

from . import helpers
from .helpers import InstanceHTTP, new_code, provision, reveal_admin_password

pytestmark = pytest.mark.django_db

HOSTILE_ENV = {"FIELD_ENCRYPTION_KEY": "leak-fek", "CENTRAL_DB_PASSWORD": "leak-central", "PROVISION_DB_PASSWORD": "leak-prov",
               "DJANGO_SECRET_KEY": "leak-django", "SECRET_KEY": "leak-secret", "DB_NAME": "leak_db", "DB_USER": "leak_user",
               "DB_PASSWORD": "leak-dbpw", "UNIVERSITY_SLUG": "leak-slug", "ALLOWED_HOSTS": "evil.example"}


def _ns(uni, pw):
    i = uni.instance
    return types.SimpleNamespace(slug=uni.slug, admin_email=uni.admin_email, password=pw, port=i.port, subdomain=i.subdomain,
                                 db_name=i.db_name, db_user=i.db_user, db_password=i.db_password, dir=Path(i.instance_dir),
                                 pk=i.pk)


@pytest.fixture(scope="module")
def world(module_sandbox, django_db_setup, django_db_blocker):
    helpers.sweep()
    out = {}
    with django_db_blocker.unblock(), mock.patch.dict(os.environ, HOSTILE_ENV):
        for key in ("a", "b"):
            uni, job = provision(new_code(f"pt-{key}"))
            assert job.status == "succeeded", job.last_error
            out[key] = _ns(uni, reveal_admin_password(Client())[0])
        out["central_db"] = settings.DATABASES["default"]["NAME"]
    yield types.SimpleNamespace(**out)
    with django_db_blocker.unblock():
        helpers.sweep()
        UniversityRegistry.objects.filter(slug__in=[out["a"].slug, out["b"].slug]).delete()


def connect(db, user, password, **kw):
    cfg = settings.PROVISIONING_DB_ADMIN
    return psycopg2.connect(dbname=db, user=user, password=password, host=cfg["host"], port=cfg["port"], connect_timeout=5, **kw)


def test_resources_are_distinct(world):
    a, b = world.a, world.b
    assert len({a.db_name, b.db_name}) == len({a.db_user, b.db_user}) == len({a.port, b.port}) == 2
    assert a.db_password != b.db_password and a.dir != b.dir


def test_parent_environment_cannot_leak_into_instances(world):
    for u in (world.a, world.b):
        env = Path(f"/proc/{InstanceRegistry.objects.get(pk=u.pk).pid}/environ").read_bytes().split(b"\0")
        names = {e.split(b"=", 1)[0].decode() for e in env if e}
        assert not names & (set(HOSTILE_ENV) - {"DB_NAME", "DB_USER", "DB_PASSWORD"})
        assert "INSTANCE_ADMIN_PASSWORD" not in names  # bootstrap-only secret never lives in the server process
        assert not any(v.decode().split("=", 1)[-1].startswith("leak-") for v in env if b"=" in v)
        # ...and the instance really runs on ITS OWN database, not the hostile DB_NAME from the parent
        status, _, body = InstanceHTTP(u.port, u.subdomain).request("GET", "/health/")
        assert status == 200 and f'"university": "{u.slug}"' in body


def test_role_connects_to_own_database_only(world):
    for me, other in ((world.a, world.b), (world.b, world.a)):
        connect(me.db_name, me.db_user, me.db_password).close()
        for target in (other.db_name, world.central_db, "postgres", "template1"):
            with pytest.raises(psycopg2.OperationalError, match="permission denied for database"):
                connect(target, me.db_user, me.db_password)


def test_other_universitys_password_is_rejected(world):
    a, b = world.a, world.b
    with pytest.raises(psycopg2.OperationalError, match="password authentication failed"):
        connect(a.db_name, a.db_user, b.db_password)
    with pytest.raises(psycopg2.OperationalError, match="password authentication failed"):
        connect(a.db_name, b.db_user, a.db_password)


def test_university_role_has_no_privileged_powers(world):
    a = world.a
    conn = connect(a.db_name, a.db_user, a.db_password)
    conn.autocommit = True
    cur = conn.cursor()
    for stmt in ("CREATE DATABASE hacked", "CREATE ROLE hacker LOGIN", f"ALTER ROLE {world.b.db_user} PASSWORD 'x'",
                 f"DROP DATABASE {world.b.db_name}", "COPY (select 1) TO PROGRAM 'id'"):
        with pytest.raises(psycopg2.Error):
            cur.execute(stmt)
    conn.close()


def test_data_written_in_one_university_is_invisible_in_the_other(world):
    a, b = world.a, world.b
    with connect(a.db_name, a.db_user, a.db_password) as conn, conn.cursor() as cur:
        cur.execute("insert into accounts_user (username,password,is_superuser,first_name,last_name,email,is_staff,is_active,"
                    "date_joined,role,phone,must_change_password,language) "
                    "values ('only-in-a','x',false,'','','',false,true,now(),'teacher','',false,'')")
    with connect(b.db_name, b.db_user, b.db_password) as conn, conn.cursor() as cur:
        cur.execute("select username from accounts_user order by 1")
        names = [r[0] for r in cur.fetchall()]
    assert names == [b.admin_email] and "only-in-a" not in names


def test_credentials_do_not_work_across_instances(world):
    a, b = world.a, world.b
    assert InstanceHTTP(a.port, a.subdomain).login(a.admin_email, a.password)
    assert not InstanceHTTP(a.port, a.subdomain).login(b.admin_email, b.password)
    assert not InstanceHTTP(b.port, b.subdomain).login(a.admin_email, a.password)
    assert not InstanceHTTP(a.port, a.subdomain).login("root", "Str0ng-Platform-Pass!")  # platform staff are not instance users


def test_session_of_one_instance_is_worthless_on_the_other(world):
    a, b = world.a, world.b
    ha = InstanceHTTP(a.port, a.subdomain)
    assert ha.login(a.admin_email, a.password)
    assert ha.request("GET", "/")[0] == 200
    stolen = InstanceHTTP(b.port, b.subdomain)
    stolen.cookies = dict(ha.cookies)
    status, location, _ = stolen.request("GET", "/")
    assert status == 302 and location.startswith("/login/")


def test_host_header_must_match_the_instance(world):
    a, b = world.a, world.b
    assert InstanceHTTP(a.port, a.subdomain).request("GET", "/health/", host=b.subdomain)[0] == 400
    assert InstanceHTTP(b.port, b.subdomain).request("GET", "/health/", host=a.subdomain)[0] == 400
    assert InstanceHTTP(a.port, a.subdomain).request("GET", "/health/", host="evil.example.com")[0] == 400


def test_env_files_are_private_and_independent(world):
    a, b = world.a, world.b
    ea, eb = (a.dir / ".env"), (b.dir / ".env")
    assert oct(ea.stat().st_mode & 0o777) == oct(0o600) == oct(eb.stat().st_mode & 0o777)
    ta, tb = ea.read_text(), eb.read_text()
    assert b.db_password not in ta and a.db_password not in tb
    key = lambda t: next(l for l in t.splitlines() if l.startswith("SECRET_KEY="))  # noqa: E731
    assert key(ta) != key(tb)
    assert f"MEDIA_ROOT={a.dir}/media" in ta and f"MEDIA_ROOT={b.dir}/media" in tb
    for forbidden in ("leak-", "FIELD_ENCRYPTION_KEY"):
        assert forbidden not in ta and forbidden not in tb


def test_one_instance_failing_does_not_affect_the_other(world):
    a, b = world.a, world.b
    inst_a = InstanceRegistry.objects.get(pk=a.pk)
    runner.stop(inst_a)
    assert InstanceHTTP(b.port, b.subdomain).request("GET", "/health/")[0] == 200
    assert InstanceHTTP(b.port, b.subdomain).login(b.admin_email, b.password)
    with pytest.raises(OSError):
        InstanceHTTP(a.port, a.subdomain).request("GET", "/health/")
    runner.start(inst_a)  # restore for the remaining tests
    import time
    for _ in range(40):
        try:
            if InstanceHTTP(a.port, a.subdomain).request("GET", "/health/")[0] == 200:
                break
        except OSError:
            time.sleep(0.5)
    else:
        pytest.fail("instance A did not come back")
