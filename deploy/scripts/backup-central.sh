#!/bin/bash
# Back up the PLATFORM itself (the per-university backups are made by the platform every night, see apps/backups/README.md):
#   * the central database (pg_dump -Fc)
#   * .env and every university's .env  (they hold the keys and database passwords - without them a restored server cannot start the universities)
# into  $DATA_DIR/central-backups/central-<UTC timestamp>.tar   (mode 600). Optionally encrypted with gpg (CENTRAL_BACKUP_GPG_RECIPIENT).
#
#   deploy/scripts/backup-central.sh            # then older archives are removed after CENTRAL_BACKUP_KEEP_DAYS (default 30), newest 3 always kept
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
need_env_file
DATA="$(data_dir)"
OUT="$DATA/central-backups"
KEEP_DAYS="${CENTRAL_BACKUP_KEEP_DAYS:-$(env_get CENTRAL_BACKUP_KEEP_DAYS 30)}"
RECIPIENT="${CENTRAL_BACKUP_GPG_RECIPIENT:-$(env_get CENTRAL_BACKUP_GPG_RECIPIENT)}"
PG_CONTAINER="${PG_CONTAINER:-unischedule-postgres}"
CENTRAL_DB="$(env_get CENTRAL_DB_NAME unischedule_central)"
case "$KEEP_DAYS" in ''|*[!0-9]*) die "CENTRAL_BACKUP_KEEP_DAYS must be a number" ;; esac

umask 077
mkdir -p "$OUT"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
work="$(mktemp -d "$OUT/.work-XXXXXX")"
trap 'rm -rf "$work"' EXIT

log "dumping $CENTRAL_DB"
# The dump is made by the PostgreSQL superuser inside the container over its local socket: no password on any command line.
docker exec "$PG_CONTAINER" pg_dump -U "$(env_get POSTGRES_USER postgres)" -Fc --no-owner --no-acl "$CENTRAL_DB" > "$work/central.dump"
[ -s "$work/central.dump" ] || die "the dump is empty"
docker exec -i "$PG_CONTAINER" pg_restore --list < "$work/central.dump" > /dev/null || die "the dump cannot be read back - not keeping it"

mkdir -p "$work/env"
cp "$ENV_FILE" "$work/env/platform.env"
for f in "$DATA"/instances/*/.env; do
    [ -e "$f" ] || continue
    slug="$(basename "$(dirname "$f")")"
    cp "$f" "$work/env/instance-$slug.env"
done
{
    echo "created_utc=$stamp"
    echo "universities=$(find "$DATA/instances" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | wc -l)"
    echo "central_db=$CENTRAL_DB"
} > "$work/MANIFEST"
( cd "$work" && sha256sum central.dump env/* MANIFEST > SHA256SUMS )

archive="$OUT/central-$stamp.tar"
tar -C "$work" -cf "$archive.part" MANIFEST SHA256SUMS central.dump env
if [ -n "$RECIPIENT" ]; then
    gpg --batch --yes --trust-model always --encrypt --recipient "$RECIPIENT" --output "$archive.gpg.part" "$archive.part"
    rm -f "$archive.part"
    mv "$archive.gpg.part" "$archive.gpg"
    archive="$archive.gpg"
else
    mv "$archive.part" "$archive"
fi
chmod 600 "$archive"
log "wrote $archive ($(du -h "$archive" | cut -f1))"

# retention: remove archives older than KEEP_DAYS, but never one of the newest three
mapfile -t all < <(find "$OUT" -maxdepth 1 -name 'central-*.tar*' -type f -printf '%T@ %p\n' | sort -rn | cut -d' ' -f2-)
for ((i = 3; i < ${#all[@]}; i++)); do
    if [ -n "$(find "${all[$i]}" -mtime "+$KEEP_DAYS" -print 2>/dev/null)" ]; then
        rm -f -- "${all[$i]}"
        log "removed old ${all[$i]}"
    fi
done
