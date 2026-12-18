#!/bin/bash
# Copy the backups to ANOTHER machine. A backup that lives only on the server it protects is not a backup.
# Copies  $DATA_DIR/central-backups/   and   $DATA_DIR/instances/<slug>/backups/   (databases + media archives of every university).
# It never deletes anything on the remote side - the remote retention is yours to decide.
#
#   OFFSITE_TARGET=backup@storage.example.org:/srv/unischedule-backups  deploy/scripts/offsite-sync.sh
#
# OFFSITE_TARGET and (optional) OFFSITE_SSH_KEY / OFFSITE_BANDWIDTH_KBPS are read from the environment or from .env.
# The remote account needs only write access to that directory; use a key that can do nothing else.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
need_env_file
DATA="$(data_dir)"
TARGET="${OFFSITE_TARGET:-$(env_get OFFSITE_TARGET)}"
KEY="${OFFSITE_SSH_KEY:-$(env_get OFFSITE_SSH_KEY)}"
LIMIT="${OFFSITE_BANDWIDTH_KBPS:-$(env_get OFFSITE_BANDWIDTH_KBPS 0)}"
[ -n "$TARGET" ] || die "OFFSITE_TARGET is not set (user@host:/path, or a local directory for a mounted disk)"
case "$LIMIT" in ''|*[!0-9]*) die "OFFSITE_BANDWIDTH_KBPS must be a number" ;; esac

ssh_cmd="ssh -o BatchMode=yes -o StrictHostKeyChecking=yes -o ConnectTimeout=20"
[ -n "$KEY" ] && ssh_cmd="$ssh_cmd -i $KEY"

cd "$DATA"
sources=()
[ -d central-backups ] && sources+=("./central-backups")
for d in ./instances/*/backups; do
    [ -d "$d" ] && sources+=("$d")
done
[ "${#sources[@]}" -gt 0 ] || die "nothing to copy under $DATA"

log "copying ${#sources[@]} backup directories to $TARGET"
rsync -aR --partial --protect-args --timeout=600 --bwlimit="$LIMIT" -e "$ssh_cmd" "${sources[@]}" "$TARGET/"
log "offsite copy finished"
