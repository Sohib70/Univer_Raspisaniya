"""Production runs the provisioning code as a NON-superuser role (CREATEDB CREATEROLE). These tests prove the code works - and fails
loudly instead of silently - with exactly such a role, on the real cluster. Everything made here is called ``pt_priv_*`` and removed."""
import secrets

import psycopg2
import pytest
from django.conf import settings
from psycopg2 import sql

from apps.provisioning import db

pytestmark = pytest.mark.django_db(transaction=True)


def _connect(user, password, dbname="postgres"):
    cfg = settings.PROVISIONING_DB_ADMIN
    conn = psycopg2.connect(dbname=dbname, host=cfg["host"], port=cfg["port"], user=user, password=password, connect_timeout=10)
    conn.autocommit = True
    return conn


@pytest.fixture
def cluster(settings):
    """A scratch 'production' set-up made by the superuser the way deploy/postgres/init does it; yields the provisioner's settings."""
    admin = dict(settings.PROVISIONING_DB_ADMIN)
    tag = secrets.token_hex(3)
    prov, central_role, central_db = f"pt_priv_prov_{tag}", f"pt_priv_cen_{tag}", f"pt_priv_cendb_{tag}"
    pw = secrets.token_hex(8)
    su = _connect(admin["user"], admin["password"])
    cur = su.cursor()
    cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
    if not cur.fetchone()[0]:
        pytest.skip("needs a superuser to build the scratch cluster")
    cur.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD %s CREATEDB CREATEROLE NOSUPERUSER").format(sql.Identifier(prov)), (pw,))
    cur.execute(sql.SQL("ALTER ROLE {} SET createrole_self_grant = 'set, inherit'").format(sql.Identifier(prov)))
    cur.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD %s").format(sql.Identifier(central_role)), (pw,))
    cur.execute(sql.SQL("CREATE DATABASE {} OWNER {}").format(sql.Identifier(central_db), sql.Identifier(central_role)))
    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE postgres TO {}").format(sql.Identifier(prov)))      # deploy/postgres/init does this too
    settings.PROVISIONING_DB_ADMIN = {**admin, "user": prov, "password": pw}
    made = []
    yield SimpleNs(admin=admin, su=su, cur=cur, prov=prov, central_role=central_role, central_db=central_db, pw=pw, made=made)
    settings.PROVISIONING_DB_ADMIN = admin
    for name in made:
        cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (name,))
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(name)))
        cur.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(name)))
    cur.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(central_db)))
    cur.execute(sql.SQL("REVOKE CONNECT ON DATABASE postgres FROM {}").format(sql.Identifier(prov)))
    for r in (prov, central_role):
        cur.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(r)))
    su.close()


class SimpleNs:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def test_the_provisioner_really_is_not_a_superuser(cluster):
    with db.admin_cursor() as cur:
        cur.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication FROM pg_roles WHERE rolname = current_user")
        assert cur.fetchone() == (False, True, True, False)


def test_creating_resetting_and_dropping_a_university_works(cluster):
    name = f"uni_pt_priv_{secrets.token_hex(3)}"
    cluster.made.append(name)
    db.ensure_role(name, "first-password-1")
    db.ensure_database(name, name)
    db.ensure_role(name, "second-password-2")                     # a retry of the provisioning job resets the password
    with _connect(name, "second-password-2", dbname=name) as conn:   # the NEW password works, in the university's own database
        conn.cursor().execute("CREATE TABLE t (id int)")
    with pytest.raises(psycopg2.OperationalError):
        _connect(name, "first-password-1", dbname=name)
    with db.admin_cursor() as cur:
        cur.execute("SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname = %s", (name,))
        assert cur.fetchone() == (False,)
    db.drop_database_and_role(name, name)
    with db.admin_cursor() as cur:
        cur.execute("SELECT count(*) FROM pg_database WHERE datname = %s", (name,))
        assert cur.fetchone()[0] == 0
        cur.execute("SELECT count(*) FROM pg_roles WHERE rolname = %s", (name,))
        assert cur.fetchone()[0] == 0


def test_a_university_cannot_enter_the_shared_databases(cluster):
    """After the one-time cluster set-up, a university role cannot even connect to the central database."""
    cur = cluster.cur
    for d in (cluster.central_db,):
        cur.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(d)))
        for r in (cluster.prov, cluster.central_role):
            cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(d), sql.Identifier(r)))
    name = f"uni_pt_priv_{secrets.token_hex(3)}"
    cluster.made.append(name)
    db.ensure_role(name, "pw-pw-pw-12")
    db.ensure_database(name, name)
    with pytest.raises(psycopg2.OperationalError, match="permission denied"):
        _connect(name, "pw-pw-pw-12", dbname=cluster.central_db)
    _connect(cluster.prov, cluster.pw, dbname=cluster.central_db).close()        # the technical roles still can


def test_harden_cluster_is_silent_when_the_set_up_was_done(cluster):
    cur = cluster.cur
    cur.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(cluster.central_db)))
    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(cluster.central_db), sql.Identifier(cluster.prov)))
    db.harden_cluster(central_db=cluster.central_db, central_user=cluster.central_role)        # must not raise


def test_harden_cluster_refuses_to_pretend_when_it_cannot_close_a_database(cluster):
    """The provisioner does not own the central DB, so GRANT/REVOKE would only print a WARNING. That must become an error."""
    with pytest.raises(db.DatabaseSetupError, match="can still be entered by every role"):
        db.harden_cluster(central_db=cluster.central_db, central_user=cluster.central_role)


def test_a_superuser_provisioner_closes_it_itself(cluster, settings):
    """Development: the technical role is a superuser, so the application can do the whole set-up on its own."""
    settings.PROVISIONING_DB_ADMIN = {**settings.PROVISIONING_DB_ADMIN, "user": cluster.admin["user"], "password": cluster.admin["password"]}
    db.harden_cluster(central_db=cluster.central_db, central_user=cluster.central_role)
    with db.admin_cursor() as cur:
        assert db.public_can_connect(cur, cluster.central_db) is False


def test_an_existing_role_with_dangerous_privileges_is_refused(cluster):
    """Even if somebody pre-created the university's role with too many rights, we neither use it nor silently 'fix' it."""
    name = f"uni_pt_priv_{secrets.token_hex(3)}"
    cluster.made.append(name)
    with db.admin_cursor() as cur:                                  # made by the provisioner itself (it may: it has CREATEDB), e.g. by hand
        cur.execute(sql.SQL("CREATE ROLE {} LOGIN CREATEDB").format(sql.Identifier(name)))
    with pytest.raises(db.DatabaseSetupError, match="must not have"):
        db.ensure_role(name, "pw-pw-pw-12")
