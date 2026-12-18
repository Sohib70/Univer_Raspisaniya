#!/bin/bash
# Runs ONCE, when the PostgreSQL data directory is created (the official image executes /docker-entrypoint-initdb.d/*.sh as the
# superuser over the local socket). It creates what the central platform needs and closes the shared databases, so that the
# application itself never needs superuser rights:
#
#   $PROVISION_DB_USER   CREATEDB CREATEROLE LOGIN, NOT a superuser. Creates one role + one database per university.
#                        'createrole_self_grant' lets it become a member (SET, INHERIT) of the roles it creates; PostgreSQL 16 needs
#                        that for CREATE DATABASE ... OWNER <that role> and for dropping them again.
#   $CENTRAL_DB_USER     owns $CENTRAL_DB_NAME (the central platform's own database). No other privileges.
#
# Afterwards nobody except those two technical roles may CONNECT to postgres, template1 or the central database - a university's
# role can only ever enter its own database (apps/provisioning/db.py checks this on every provisioning run and refuses otherwise).
set -euo pipefail

: "${PROVISION_DB_USER:?}" "${PROVISION_DB_PASSWORD:?}" "${CENTRAL_DB_NAME:?}" "${CENTRAL_DB_USER:?}" "${CENTRAL_DB_PASSWORD:?}"

psql -v ON_ERROR_STOP=1 --no-psqlrc --username "$POSTGRES_USER" --dbname postgres \
     -v prov_user="$PROVISION_DB_USER" -v prov_pw="$PROVISION_DB_PASSWORD" \
     -v cen_user="$CENTRAL_DB_USER" -v cen_pw="$CENTRAL_DB_PASSWORD" -v cen_db="$CENTRAL_DB_NAME" <<'SQL'
CREATE ROLE :"prov_user" LOGIN PASSWORD :'prov_pw' CREATEDB CREATEROLE NOSUPERUSER NOREPLICATION NOBYPASSRLS;
ALTER ROLE :"prov_user" SET createrole_self_grant = 'set, inherit';
CREATE ROLE :"cen_user" LOGIN PASSWORD :'cen_pw' NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
CREATE DATABASE :"cen_db" OWNER :"cen_user" ENCODING 'UTF8';

REVOKE CONNECT ON DATABASE postgres  FROM PUBLIC;
REVOKE CONNECT ON DATABASE template1 FROM PUBLIC;
REVOKE CONNECT ON DATABASE :"cen_db" FROM PUBLIC;
GRANT  CONNECT ON DATABASE postgres  TO :"prov_user", :"cen_user";
GRANT  CONNECT ON DATABASE template1 TO :"prov_user", :"cen_user";
GRANT  CONNECT ON DATABASE :"cen_db" TO :"prov_user", :"cen_user";
SQL
echo "unischedule: roles $PROVISION_DB_USER and $CENTRAL_DB_USER and database $CENTRAL_DB_NAME created, shared databases closed"
