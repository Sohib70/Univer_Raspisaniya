#!/bin/bash
# One-glance health check for cron / monitoring: exit 0 when the platform answers, 1 otherwise. Prints what it looked at.
#   deploy/scripts/status.sh && echo fine
set -uo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
need_env_file
bad=0
for c in unischedule-postgres unischedule-redis unischedule-central-web unischedule-central-worker unischedule-central-beat unischedule-nginx; do
    state="$(docker inspect -f '{{.State.Status}}{{if .State.Health}}/{{.State.Health.Status}}{{end}}' "$c" 2>/dev/null || echo missing)"
    case "$state" in running|running/healthy) printf '  ok      %-34s %s\n' "$c" "$state" ;; *) printf '  PROBLEM %-34s %s\n' "$c" "$state"; bad=1 ;; esac
done
code="$(curl -ks -o /dev/null -w '%{http_code}' --max-time 10 -H 'X-Forwarded-Proto: https' http://127.0.0.1:8000/login/ || true)"
if [ "$code" = "200" ]; then echo "  ok      central login page answers (200)"; else echo "  PROBLEM central login page answered '$code'"; bad=1; fi
if docker exec unischedule-redis sh -c 'redis-cli -a "$REDIS_PASSWORD" --no-auth-warning ping' 2>/dev/null | grep -q PONG; then echo "  ok      redis answers"; else echo "  PROBLEM redis does not answer"; bad=1; fi
last="$(find "$(data_dir)/central-backups" -maxdepth 1 -name 'central-*.tar*' -mtime -2 2>/dev/null | head -n1)"
if [ -n "$last" ]; then echo "  ok      central backup newer than 2 days"; else echo "  PROBLEM no central backup in the last 2 days (deploy/scripts/backup-central.sh)"; bad=1; fi
exit "$bad"
