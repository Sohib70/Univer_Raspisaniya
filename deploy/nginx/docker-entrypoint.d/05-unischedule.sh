#!/bin/sh
# Runs before the image's own 20-envsubst-on-templates.sh. Chooses the http or https variants of the templates by TLS_MODE,
# removes the image's default site and refuses to start when a required certificate is missing (a clear message instead of a crash loop).
set -eu

SRC="${UNISCHEDULE_TEMPLATES_SRC:-/templates-src}"          # the overrides exist for tests/test_deploy.py only
DST="${UNISCHEDULE_TEMPLATES_DST:-/etc/nginx/templates}"
CONF_D="${UNISCHEDULE_CONF_D:-/etc/nginx/conf.d}"
SITES="${UNISCHEDULE_SITES_DIR:-/etc/nginx/sites}"
mode="${TLS_MODE:-wildcard}"

case "$mode" in
    none)             variant=http ;;
    wildcard|certbot) variant=https ;;
    *) echo "unischedule: unknown TLS_MODE '$mode' (none, wildcard or certbot)" >&2; exit 1 ;;
esac

rm -f "$CONF_D/default.conf"
mkdir -p "$DST"
for f in "$SRC"/00-common.conf.template "$SRC"/90-sites.conf.template "$SRC/10-catchall-$variant.conf.template" \
         "$SRC/20-central-$variant.conf.template" "$SRC/central-locations.inc.template"; do
    cp "$f" "$DST/"
done
# the variant files are named 10-catchall-<variant> / 20-central-<variant>; the generated config must not carry the variant in its name
for f in "$DST"/*-"$variant".conf.template; do
    mv "$f" "$(echo "$f" | sed "s/-$variant\.conf\.template\$/.conf.template/")"
done

if [ "$variant" = https ]; then
    for f in "${CENTRAL_TLS_CERT:-/etc/ssl/unischedule/fullchain.pem}" "${CENTRAL_TLS_KEY:-/etc/ssl/unischedule/privkey.pem}"; do
        [ -r "$f" ] || { echo "unischedule: TLS_MODE=$mode but $f is missing or not readable (see docs/DEPLOYMENT.md, section TLS)" >&2; exit 1; }
    done
fi
mkdir -p "$SITES"
echo "unischedule: nginx configured for ${PLATFORM_BASE_DOMAIN:-?} (TLS_MODE=$mode)"
