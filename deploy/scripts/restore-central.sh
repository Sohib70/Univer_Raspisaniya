#!/bin/bash
# Restore the central DATABASE (and nothing else) from an archive made by backup-central.sh. The platform's .env files stay as they are.
#   deploy/scripts/restore-central.sh /srv/unischedule/central-backups/central-20261213T020000Z.tar --yes
# Stops the central web/worker/beat, replaces the database through a scratch copy (the old one is kept as <name>_before_restore until
# the restore has succeeded), starts everything again. Encrypted (.gpg) archives are decrypted first with the operator's gpg key.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
need_env_file
archive="${1:-}"; confirm="${2:-}"
[ -n "$archive" ] && [ -f "$archive" ] || die "usage: $0 <archive> --yes"
[ "$confirm" = "--yes" ] || die "this replaces the central database; add --yes to confirm"
PG_CONTAINER="${PG_CONTAINER:-unischedule-postgres}"
PGUSER_="$(env_get POSTGRES_USER postgres)"
DB="$(env_get CENTRAL_DB_NAME unischedule_central)"
OWNER="$(env_get CENTRAL_DB_USER unischedule_central)"
case "$DB$OWNER" in *[!A-Za-z0-9_]*) die "database / role names may only contain letters, digits and _" ;; esac

work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
chmod 700 "$work"
case "$archive" in
    *.gpg) gpg --batch --decrypt --output "$work/a.tar" "$archive" ;;
    *)     cp "$archive" "$work/a.tar" ;;
esac
tar -C "$work" -xf "$work/a.tar" central.dump SHA256SUMS MANIFEST env
( cd "$work" && sha256sum --check --quiet SHA256SUMS ) || die "the archive is damaged (checksum mismatch) - nothing was changed"
log "archive verified: $(tr '\n' ' ' < "$work/MANIFEST")"

psql_() { docker exec -i "$PG_CONTAINER" psql -v ON_ERROR_STOP=1 -U "$PGUSER_" -d postgres "$@"; }
SCRATCH="${DB}_restore_tmp"
log "stopping the central services"
compose stop central-beat central-worker central-web || true

psql_ -c "DROP DATABASE IF EXISTS \"$SCRATCH\"" -c "CREATE DATABASE \"$SCRATCH\" OWNER \"$OWNER\" ENCODING 'UTF8'"
# --role: every restored object is created AS the central role (the dump carries no owners). Never REASSIGN OWNED here: that would
# also change the owner of shared objects such as the postgres / template1 databases.
if ! docker exec -i "$PG_CONTAINER" pg_restore -U "$PGUSER_" -d "$SCRATCH" --role="$OWNER" --no-owner --no-acl --exit-on-error < "$work/central.dump"; then
    psql_ -c "DROP DATABASE IF EXISTS \"$SCRATCH\"" || true
    compose start central-web central-worker central-beat || true
    die "restoring into the scratch database failed - the live database was not touched"
fi
psql_ -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname IN ('$DB', '$SCRATCH') AND pid <> pg_backend_pid()" >/dev/null
psql_ -c "DROP DATABASE IF EXISTS \"${DB}_before_restore\"" \
      -c "ALTER DATABASE \"$DB\" RENAME TO \"${DB}_before_restore\"" -c "ALTER DATABASE \"$SCRATCH\" RENAME TO \"$DB\""
psql_ -c "REVOKE CONNECT ON DATABASE \"$DB\" FROM PUBLIC" -c "GRANT CONNECT ON DATABASE \"$DB\" TO \"$OWNER\", \"$(env_get PROVISION_DB_USER)\"" >/dev/null
log "central database restored; the previous one is kept as ${DB}_before_restore (drop it when you are sure)"
compose start central-web central-worker central-beat
