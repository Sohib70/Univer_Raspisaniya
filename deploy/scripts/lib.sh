#!/bin/bash
# Shared helpers, sourced by the other scripts. Not meant to be run.
# The .env file is NEVER sourced: values such as DEFAULT_FROM_EMAIL=UniSchedule <noreply@x.uz> are fine for docker compose but would run
# as shell code. Single keys are read with env_get instead.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${ENV_FILE:-$ROOT/.env}"
COMPOSE_FILE="$ROOT/deploy/docker-compose.yml"

die() { echo "ERROR: $*" >&2; exit 1; }
log() { echo "$(date '+%F %T') $*"; }

need_env_file() { [ -r "$ENV_FILE" ] || die "$ENV_FILE not found - run deploy/scripts/init-env.sh first"; }

# env_get KEY [DEFAULT] - the last KEY=value line of the env file, without surrounding quotes
env_get() {
    local v
    v="$(grep -E "^$1=" "$ENV_FILE" 2>/dev/null | tail -n1 | cut -d= -f2- | sed -e 's/[[:space:]]*#.*$//' -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/")" || true
    if [ -n "$v" ]; then printf '%s' "$v"; else printf '%s' "${2:-}"; fi
}

compose() { docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" "$@"; }

# data_dir - DATA_DIR from the env file (an absolute path, never "/")
data_dir() {
    local d
    d="$(env_get DATA_DIR)"
    case "$d" in
        /?*) printf '%s' "${d%/}" ;;
        *) die "DATA_DIR in $ENV_FILE must be an absolute path (it is '$d')" ;;
    esac
}
