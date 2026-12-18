"""Per-university PostgreSQL role + database creation (idempotent).

NOTE: psycopg2 >= 2.9 starts a transaction on ``with connection:`` even when autocommit is on,
which breaks CREATE DATABASE. We therefore never use the connection as a context manager here;
``admin_cursor`` opens an autocommit connection and always closes it.
"""
from contextlib import contextmanager

import psycopg2
from django.conf import settings
from psycopg2 import sql


@contextmanager
def admin_cursor(dbname="postgres"):
    cfg = settings.PROVISIONING_DB_ADMIN
    conn = psycopg2.connect(dbname=dbname, connect_timeout=10, **cfg)
    conn.autocommit = True
    try:
        with conn.cursor() as cur:
            yield cur
    finally:
        conn.close()


class DatabaseSetupError(RuntimeError):
    """A cluster-level precondition is not met. The message says what the operator has to do; it never contains a password."""


def ensure_role(name, password):
    """Create the role or reset its password. The role can never create DBs/roles, replicate, bypass RLS or be superuser.

    A superuser provisioner (development) re-asserts all attributes on every run. A real production provisioner is NOT a
    superuser, and PostgreSQL 16 does not let a CREATEROLE role even *mention* SUPERUSER / REPLICATION in ALTER ROLE; so it
    only sets the password, and the attributes are VERIFIED afterwards (they were fixed when the role was created)."""
    attrs = "NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS"
    with admin_cursor() as cur:
        cur.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user")
        i_am_superuser = bool(cur.fetchone()[0])
        cur.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (name,))
        exists = bool(cur.fetchone())
        extra = f" {attrs}" if (i_am_superuser or not exists) else ""
        verb = "ALTER" if exists else "CREATE"
        cur.execute(sql.SQL(verb + " ROLE {} WITH LOGIN PASSWORD %s" + extra).format(sql.Identifier(name)), (password,))
        cur.execute("SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname = %s",
                    (name,))
        if cur.fetchone()[0]:
            raise DatabaseSetupError(f"role {name} exists with privileges a university role must not have; refusing to use it")


def ensure_database(name, owner):
    with admin_cursor() as cur:
        cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,))
        if not cur.fetchone():
            cur.execute(sql.SQL("CREATE DATABASE {} OWNER {} ENCODING 'UTF8'").format(sql.Identifier(name), sql.Identifier(owner)))
        # isolation: nobody but the owner (and superusers) may connect
        cur.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(sql.Identifier(name)))
        cur.execute(sql.SQL("GRANT ALL ON DATABASE {} TO {}").format(sql.Identifier(name), sql.Identifier(owner)))


def drop_database_and_role(db_name, role):
    with admin_cursor() as cur:
        cur.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = %s", (db_name,))
        cur.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(db_name)))
        cur.execute(sql.SQL("DROP ROLE IF EXISTS {}").format(sql.Identifier(role)))


def database_size(db_name):
    with admin_cursor() as cur:
        cur.execute("SELECT pg_database_size(%s)", (db_name,))
        row = cur.fetchone()
        return row[0] if row else None


def public_can_connect(cur, dbname):
    """True when PUBLIC (= every role) may still connect to ``dbname`` (an empty ACL means PostgreSQL's default: it may)."""
    cur.execute("SELECT datacl::text[] FROM pg_database WHERE datname = %s", (dbname,))
    row = cur.fetchone()
    if row is None:
        return False                                   # no such database: nothing to protect
    acl = row[0]
    if acl is None:
        return True
    for entry in acl:                                  # "grantee=privileges/grantor"; an empty grantee is PUBLIC
        grantee, _, rest = entry.partition("=")
        if grantee == "" and "c" in rest.split("/")[0]:
            return True
    return False


def harden_cluster(central_db=None, central_user=None):
    """Close the shared databases to every university role.

    PostgreSQL grants CONNECT on every database to PUBLIC by default, so a university role could at least *connect* to the
    central DB or ``postgres``. We revoke that and grant CONNECT explicitly to the two technical roles that need it.
    Idempotent; called on every provisioning run.

    A production provisioner is not a superuser and does not own those databases; for it GRANT/REVOKE only print a WARNING and
    change nothing. So the result is always checked, and a cluster that is still open makes provisioning FAIL with an
    instruction (deploy/postgres/init does this once, as superuser, when the cluster is created) - never silently."""
    central = settings.DATABASES["default"]
    central_db = central_db or central["NAME"]
    allowed = sorted({settings.PROVISIONING_DB_ADMIN["user"], central_user or central["USER"]})
    with admin_cursor() as cur:
        for dbname in ("postgres", "template1", central_db):
            if public_can_connect(cur, dbname):
                cur.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(dbname)))
                for role in allowed:
                    cur.execute(sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(sql.Identifier(dbname), sql.Identifier(role)))
            if public_can_connect(cur, dbname):
                raise DatabaseSetupError(
                    f"database {dbname} can still be entered by every role and the provisioning role may not close it. "
                    f"Run once, as the PostgreSQL superuser: REVOKE CONNECT ON DATABASE {dbname} FROM PUBLIC; "
                    f"(deploy/postgres/init/ does it when the cluster is created)")
