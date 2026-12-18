#!/bin/bash
# Update the PLATFORM (not a university - universities are upgraded one by one on the Versions page, with automatic rollback).
#   deploy/scripts/upgrade-central.sh              # rebuild the images from the checked-out code and restart
# 1. backs the central database up, 2. builds, 3. restarts the central services (migrations run in central-web), 4. waits until it is healthy.
# If the new web container does not become healthy, the previous image stays tagged unischedule/central:previous for a manual rollback:
#   docker tag unischedule/central:previous unischedule/central:latest && docker compose ... up -d
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
need_env_file
tag="$(env_get CENTRAL_VERSION latest)"

"$(dirname "$0")/backup-central.sh"
if docker image inspect "unischedule/central:$tag" >/dev/null 2>&1; then
    docker tag "unischedule/central:$tag" unischedule/central:previous
fi
cd "$ROOT"
docker build -f deploy/Dockerfile.central -t "unischedule/central:$tag" .
compose up -d --no-deps central-web central-worker central-beat

log "waiting for central-web to become healthy"
for _ in $(seq 1 60); do
    state="$(docker inspect -f '{{.State.Health.Status}}' unischedule-central-web 2>/dev/null || echo none)"
    [ "$state" = healthy ] && { log "central-web is healthy"; exit 0; }
    sleep 5
done
die "central-web did not become healthy within 5 minutes - see: docker logs unischedule-central-web (previous image: unischedule/central:previous)"
