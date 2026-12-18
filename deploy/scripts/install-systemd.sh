#!/bin/bash
# Install the systemd units (start at boot + nightly backup timer).   sudo deploy/scripts/install-systemd.sh
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
[ "$(id -u)" -eq 0 ] || die "run as root"
UNIT_DIR="${SYSTEMD_DIR:-/etc/systemd/system}"
for u in unischedule.service unischedule-backup.service unischedule-backup.timer; do
    sed "s#@ROOT@#$ROOT#g" "$ROOT/deploy/systemd/$u" > "$UNIT_DIR/$u"
    chmod 644 "$UNIT_DIR/$u"
done
if [ -z "${SYSTEMD_DIR:-}" ]; then
    systemctl daemon-reload
    systemctl enable unischedule.service unischedule-backup.timer
    systemctl start unischedule-backup.timer
    echo "installed: unischedule.service (start at boot) and unischedule-backup.timer (04:00 daily)"
else
    echo "units written to $UNIT_DIR (SYSTEMD_DIR set: systemctl was not touched)"
fi
