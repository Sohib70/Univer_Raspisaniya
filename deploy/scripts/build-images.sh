#!/bin/bash
# Build the central image and one instance image.
#   deploy/scripts/build-images.sh [instance-version]        e.g.  deploy/scripts/build-images.sh 0.2.0
# The instance image is tagged unischedule/instance:<version>; register that version in the platform (Releases page) to use it.
set -euo pipefail
# shellcheck source=lib.sh
. "$(dirname "$0")/lib.sh"
version="${1:-$(env_get INSTANCE_CODE_VERSION 0.1.0)}"
case "$version" in *[!A-Za-z0-9._-]*|"") die "bad version '$version'" ;; esac
cd "$ROOT"
docker build -f deploy/Dockerfile.instance --build-arg "CODE_VERSION=$version" -t "unischedule/instance:$version" .
docker build -f deploy/Dockerfile.central -t "unischedule/central:$(env_get CENTRAL_VERSION latest)" .
echo "built unischedule/instance:$version and unischedule/central:$(env_get CENTRAL_VERSION latest)"
