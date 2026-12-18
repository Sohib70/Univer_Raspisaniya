"""Subdomain routing + TLS for one university (provisioning steps 8 and 9 of the specification).

``TLS_MODE``
  none      plain http vhost (development, or TLS terminated by something in front). Never needs root or certificates.
  wildcard  one ``*.base-domain`` certificate (``TLS_WILDCARD_CERT`` / ``TLS_WILDCARD_KEY``); http redirects to https.
  certbot   a certificate per subdomain, requested with ``TLS_CERTBOT_COMMAND`` (webroot challenge) after an http vhost
            that serves ``/.well-known/acme-challenge/`` has been loaded.

Security notes baked into the vhost: only ``/media/logos/`` is public (the instance keeps uploaded imports under
``/media/imports/``, which must never be served), request bodies are capped, hidden files are denied and the usual
browser hardening headers are sent.
"""
import os
import re
import shlex
import subprocess
import tempfile
from pathlib import Path

from django.conf import settings

from . import runner

HOST_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")

_PROXY = """\
        proxy_pass {upstream};
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;
        proxy_connect_timeout 5s;
"""

_COMMON = """\
    client_max_body_size 6m;
    server_tokens off;
    add_header X-Content-Type-Options "nosniff" always;
    add_header Referrer-Policy "same-origin" always;
    add_header X-Frame-Options "DENY" always;
{hsts}
    location ~ /\\.(?!well-known) {{ deny all; }}
    location /media/logos/ {{
        alias {media_dir}/logos/;
        expires 7d;
        access_log off;
    }}
    location /media/ {{ return 404; }}
    # Server-to-server endpoints of the central platform (usage counts). They are signed, but they are not for browsers at all.
    location /internal/ {{ return 404; }}
    location /static/ {{
        proxy_pass {upstream};
        proxy_set_header Host $host;
        expires 30d;
        access_log off;
    }}
{login_limit}    location / {{
{general_limit}{proxy}    }}
"""


def _limits():
    """Optional per-address rate limits. The ``limit_req_zone`` lines belong to the http{} block of the main nginx.conf
    (deploy/nginx/ has them); a host nginx without those zones must keep NGINX_RATE_LIMIT=0, or nginx refuses the config."""
    if not getattr(settings, "NGINX_RATE_LIMIT", False):
        return "", ""
    general = "        limit_req zone=uni_general burst=60 nodelay;\n        limit_req_status 429;\n"
    login = "    location = /login/ {{\n        limit_req zone=uni_login burst=5 nodelay;\n        limit_req_status 429;\n{proxy}    }}\n"
    return general, login


class RoutingError(RuntimeError):
    pass


def _check_host(domain):
    if not HOST_RE.match(domain or ""):
        raise RoutingError(f"refusing to use '{domain}' as a host name")
    return domain


def tls_mode():
    mode = settings.TLS_MODE
    if mode not in ("none", "wildcard", "certbot"):
        raise RoutingError(f"unknown TLS_MODE '{mode}' (expected none, wildcard or certbot)")
    return mode


def public_url(instance):
    return f"{'http' if tls_mode() == 'none' else 'https'}://{instance.subdomain}"


def entry_url(instance):
    """Where a person (e.g. central support staff) is sent to open the instance. Dev (no TLS) goes straight to the port."""
    tpl = getattr(settings, "INSTANCE_ENTRY_URL_TEMPLATE", "")
    if tpl:
        return tpl.format(port=instance.port, slug=instance.university.slug, subdomain=instance.subdomain)
    return f"http://127.0.0.1:{instance.port}" if tls_mode() == "none" else public_url(instance)


def cert_paths(instance, mode):
    if mode == "wildcard":
        return settings.TLS_WILDCARD_CERT, settings.TLS_WILDCARD_KEY
    live = f"/etc/letsencrypt/live/{instance.subdomain}"
    return f"{live}/fullchain.pem", f"{live}/privkey.pem"


def _locations(instance, hsts=False):
    upstream = runner.base_url(instance)
    general, login = _limits()
    proxy = _PROXY.format(upstream=upstream)
    return _COMMON.format(
        hsts='    add_header Strict-Transport-Security "max-age=31536000; includeSubDomains" always;' if hsts else "",
        media_dir=Path(instance.instance_dir) / "media", upstream=upstream, proxy=proxy, general_limit=general,
        login_limit=login.format(proxy=proxy) if login else "")


def _acme_block():
    return f"    location /.well-known/acme-challenge/ {{ root {settings.ACME_WEBROOT}; }}\n"


def http_vhost(instance, *, redirect=False):
    host = _check_host(instance.subdomain)
    body = _acme_block()
    if redirect:
        body += "    location / { return 301 https://$host$request_uri; }\n"
    else:
        body += _locations(instance)
    return f"# managed by UniSchedule for {instance.university.slug} - do not edit\nserver {{\n    listen 80;\n    server_name {host};\n{body}}}\n"


def https_vhost(instance, mode):
    host = _check_host(instance.subdomain)
    cert, key = cert_paths(instance, mode)
    listen = "    listen 443 ssl;\n    http2 on;\n" if getattr(settings, "NGINX_HTTP2_ON", False) else "    listen 443 ssl http2;\n"
    tls = (f"{listen}    server_name {host};\n    ssl_certificate {cert};\n    ssl_certificate_key {key};\n"
           "    ssl_protocols TLSv1.2 TLSv1.3;\n    ssl_session_cache shared:SSL:10m;\n    ssl_session_timeout 1d;\n")
    return http_vhost(instance, redirect=True) + f"\nserver {{\n{tls}{_locations(instance, hsts=True)}}}\n"


def vhost_config(instance, mode=None, *, certificate_ready=True):
    mode = mode or tls_mode()
    if mode == "none" or (mode == "certbot" and not certificate_ready):
        return http_vhost(instance)
    return https_vhost(instance, mode)


def _write_atomic(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".vhost-")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def write_vhost(instance, text):
    """Always keep a copy next to the instance; publish to NGINX_SITES_DIR when configured."""
    _write_atomic(Path(instance.instance_dir) / "nginx.conf", text)
    if settings.NGINX_SITES_DIR:
        _write_atomic(Path(settings.NGINX_SITES_DIR) / f"{instance.university.slug}.conf", text)


def reload_nginx():
    cmd = (settings.NGINX_RELOAD_COMMAND or "").strip()
    if not cmd:
        return False
    proc = subprocess.run(shlex.split(cmd), capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RoutingError(f"nginx reload failed: {proc.stderr.strip()[-400:]}")
    return True


def request_certificate(instance):
    domain = _check_host(instance.subdomain)
    cmd = settings.TLS_CERTBOT_COMMAND.format(webroot=settings.ACME_WEBROOT, domain=domain, email=settings.TLS_CERTBOT_EMAIL)
    proc = subprocess.run(shlex.split(cmd), capture_output=True, text=True, timeout=300)
    if proc.returncode != 0:
        raise RoutingError(f"certificate request for {domain} failed: {(proc.stderr or proc.stdout).strip()[-400:]}")


def configure(instance):
    """Write the vhost (and certificate) for ``instance``; returns a one-line, secret-free description for the job log."""
    mode = tls_mode()
    if mode == "certbot":
        write_vhost(instance, vhost_config(instance, mode, certificate_ready=False))   # http + ACME challenge first
        reload_nginx()
        request_certificate(instance)
        write_vhost(instance, vhost_config(instance, mode, certificate_ready=True))
        reloaded = reload_nginx()
    else:
        write_vhost(instance, vhost_config(instance, mode))
        reloaded = reload_nginx()
    return (f"nginx vhost for {instance.subdomain} written (TLS_MODE={mode}"
            f"{', nginx reloaded' if reloaded else ', no reload hook configured'})")
