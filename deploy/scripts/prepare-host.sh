#!/bin/bash
# Create the data tree under DATA_DIR with the owners the containers expect. Safe to run again.
#   sudo deploy/scripts/prepare-host.sh
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
need_env_file
DATA="$(data_dir)"
[ "$(id -u)" -eq 0 ] || die "run as root (it creates directories owned by uid 10001, the user of the central containers)"

for d in instances nginx-sites tls letsencrypt certbot-www releases central-backups; do
    mkdir -p "$DATA/$d"
done
mkdir -p "$DATA/postgres"                                        # owned by the postgres image on first start
chown -R 10001:10001 "$DATA/instances" "$DATA/nginx-sites" "$DATA/letsencrypt" "$DATA/certbot-www" "$DATA/releases"
chown 10001:10001 "$DATA/central-backups"
chmod 755 "$DATA" "$DATA/instances" "$DATA/nginx-sites" "$DATA/certbot-www" "$DATA/releases"
chmod 700 "$DATA/central-backups" "$DATA/tls"                    # tls holds private keys; backups hold password-bearing .env copies
chmod 755 "$DATA/letsencrypt"
echo "prepared $DATA:"
ls -ld "$DATA"/* | sed 's/^/  /'
[ -r "$DATA/tls/fullchain.pem" ] || echo "NOTE: $DATA/tls/fullchain.pem and privkey.pem are still missing (TLS_MODE=$(env_get TLS_MODE wildcard))."
