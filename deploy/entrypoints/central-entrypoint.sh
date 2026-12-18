#!/bin/sh
# UniSchedule central platform - container entrypoint. One image, several roles:
#
#   web     migrate, create the first administrator (once), then gunicorn
#   worker  Celery worker (provisioning, backups, upgrades, health checks ...)
#   beat    Celery beat (the schedule in config/settings.py CELERY_BEAT_SCHEDULE) - exactly ONE of these must run
#   manage  python manage.py <args>        e.g.  docker compose run --rm central-manage createsuperuser
#   <other> executed as given              e.g.  sh, python
set -eu

role="${1:-web}"
[ "$#" -gt 0 ] && shift

wait_for_database() {
    python - <<'PY'
import os, sys, time
import psycopg2

cfg = dict(dbname=os.environ.get("CENTRAL_DB_NAME", "unischedule_central"), user=os.environ.get("CENTRAL_DB_USER", "unischedule"),
           password=os.environ.get("CENTRAL_DB_PASSWORD", ""), host=os.environ.get("CENTRAL_DB_HOST", "127.0.0.1"),
           port=os.environ.get("CENTRAL_DB_PORT", "5432"), connect_timeout=3)
deadline = time.time() + int(os.environ.get("DB_WAIT_SECONDS", "90"))
while True:
    try:
        psycopg2.connect(**cfg).close()
        break
    except psycopg2.OperationalError as exc:
        if time.time() > deadline:
            sys.exit("the central database is not reachable: " + str(exc).strip().splitlines()[-1])
        time.sleep(2)
PY
}

case "$role" in
    web)
        wait_for_database
        python manage.py migrate --noinput
        python manage.py ensure_platform_admin
        exec gunicorn config.wsgi:application \
            --bind "${CENTRAL_BIND:-127.0.0.1:8000}" --workers "${GUNICORN_WORKERS:-3}" --timeout 120 \
            --access-logfile - --error-logfile -
        ;;
    worker)
        wait_for_database
        exec celery -A config.celery worker -l "${CELERY_LOG_LEVEL:-info}" --concurrency "${CELERY_CONCURRENCY:-2}" -n "central@%h"
        ;;
    beat)
        wait_for_database
        mkdir -p /data/beat
        exec celery -A config.celery beat -l "${CELERY_LOG_LEVEL:-info}" -s /data/beat/celerybeat-schedule --pidfile=
        ;;
    manage)
        exec python manage.py "$@"
        ;;
    *)
        exec "$role" "$@"
        ;;
esac
