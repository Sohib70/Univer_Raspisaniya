#!/bin/bash
# Create ./.env from deploy/env.central.example with freshly generated secrets. Never overwrites an existing .env.
#   deploy/scripts/init-env.sh
# Afterwards edit the domain / e-mail settings (they cannot be guessed) and keep a copy of FIELD_ENCRYPTION_KEY somewhere else:
# without it the encrypted database passwords of the universities in the central database cannot be read.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"

[ -e "$ENV_FILE" ] && die "$ENV_FILE already exists - refusing to overwrite it (delete it yourself if you really want a new one)"
EXAMPLE="$ROOT/deploy/env.central.example"
[ -r "$EXAMPLE" ] || die "$EXAMPLE not found"

hex()  { openssl rand -hex "$1"; }
fernet() { python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"; }
urlsafe() { python3 -c "import secrets; print(secrets.token_urlsafe(64))"; }
docker_gid="$(getent group docker | cut -d: -f3 || true)"

umask 077
admin_pw="$(hex 12)Aa1"
while IFS= read -r line; do
    case "$line" in
        DJANGO_SECRET_KEY=CHANGE-ME*)     line="DJANGO_SECRET_KEY=$(urlsafe)" ;;
        FIELD_ENCRYPTION_KEY=CHANGE-ME*)  line="FIELD_ENCRYPTION_KEY=$(fernet)" ;;
        PLATFORM_ADMIN_PASSWORD=CHANGE-ME*) line="PLATFORM_ADMIN_PASSWORD=$admin_pw" ;;
        EMAIL_HOST_USER=CHANGE-ME*|EMAIL_HOST_PASSWORD=CHANGE-ME*) ;;                # real SMTP credentials: the operator's job
        *PASSWORD=CHANGE-ME*)             line="${line%%=*}=$(hex 24)" ;;
        DOCKER_GID=*)                     [ -n "$docker_gid" ] && line="DOCKER_GID=$docker_gid" ;;
    esac
    printf '%s\n' "$line"
done < "$EXAMPLE" > "$ENV_FILE"
chmod 600 "$ENV_FILE"

echo "Created $ENV_FILE (mode 600) with generated secrets."
echo "  1. Edit PLATFORM_BASE_DOMAIN, PLATFORM_PUBLIC_URL, DJANGO_ALLOWED_HOSTS, CSRF_TRUSTED_ORIGINS, DATA_DIR, e-mail (SMTP) settings."
echo "  2. First administrator: user '$(env_get PLATFORM_ADMIN_USERNAME admin)', password in PLATFORM_ADMIN_PASSWORD - change it after the first sign-in and delete the line."
echo "  3. Copy FIELD_ENCRYPTION_KEY to a safe place that is NOT this server."
grep -n '^[A-Z_]*=CHANGE-ME' "$ENV_FILE" | sed 's/=.*/=.../' | sed 's/^/  still to fill in: line /' || true
