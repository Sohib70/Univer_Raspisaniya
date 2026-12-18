"""The vhost every university gets. Pure text checks, plus a REAL ``nginx -t`` over the generated files when nginx is installed."""
import datetime
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from apps.instance_manager import routing


@pytest.fixture
def inst(tmp_path):
    return SimpleNamespace(subdomain="tdiu.unischedule.uz", port=9123, instance_dir=str(tmp_path / "tdiu"),
                           university=SimpleNamespace(slug="tdiu"))


@pytest.fixture
def cert(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "unischedule.test")])
    now = datetime.datetime.now(datetime.timezone.utc)
    crt = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1) \
        .not_valid_before(now).not_valid_after(now + datetime.timedelta(days=2)).sign(key, hashes.SHA256())
    c, k = tmp_path / "fullchain.pem", tmp_path / "privkey.pem"
    c.write_bytes(crt.public_bytes(serialization.Encoding.PEM))
    k.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL, serialization.NoEncryption()))
    return c, k


def test_internal_endpoints_are_not_published(inst, settings):
    settings.INSTANCE_URL_TEMPLATE = ""
    for mode in ("none", "wildcard"):
        text = routing.vhost_config(inst, mode)
        assert "location /internal/ { return 404; }" in text
        assert text.index("location /internal/") < text.rindex("    location / {")             # matched before the catch-all of the serving block


def test_uploaded_imports_are_not_published(inst):
    text = routing.vhost_config(inst, "none")
    assert "location /media/ { return 404; }" in text and "alias" in text and "/logos/" in text
    assert "/media/imports" not in text


def test_the_client_cannot_forge_its_own_address(inst):
    """nginx is the edge: X-Forwarded-For is REPLACED by the real peer address, never appended to (login throttling trusts it)."""
    text = routing.vhost_config(inst, "none")
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in text and "$proxy_add_x_forwarded_for" not in text


def test_https_vhost_redirects_and_sends_hsts(inst, settings):
    text = routing.vhost_config(inst, "wildcard")
    assert "return 301 https://$host$request_uri" in text and "Strict-Transport-Security" in text
    assert routing.vhost_config(inst, "none").count("Strict-Transport-Security") == 0


def test_no_rate_limit_unless_asked_for(inst, settings):
    settings.NGINX_RATE_LIMIT = False
    assert "limit_req" not in routing.vhost_config(inst, "none")
    settings.NGINX_RATE_LIMIT = True
    text = routing.vhost_config(inst, "none")
    assert "limit_req zone=uni_general" in text and "location = /login/ {" in text and "zone=uni_login" in text


def test_hostile_host_names_are_refused(inst):
    for bad in ("evil.com;\nserver { listen 1; }", "a b.uz", "../x.uz", ""):
        inst.subdomain = bad
        with pytest.raises(routing.RoutingError):
            routing.vhost_config(inst, "none")


@pytest.mark.skipif(shutil.which("nginx") is None, reason="nginx is not installed")
@pytest.mark.parametrize("mode,limit", [("none", False), ("none", True), ("wildcard", False), ("wildcard", True)])
def test_nginx_accepts_the_generated_config(inst, cert, settings, tmp_path, mode, limit):
    settings.NGINX_RATE_LIMIT = limit
    settings.TLS_WILDCARD_CERT, settings.TLS_WILDCARD_KEY = str(cert[0]), str(cert[1])
    Path(inst.instance_dir, "media", "logos").mkdir(parents=True)
    vhost = tmp_path / "tdiu.conf"
    vhost.write_text(routing.vhost_config(inst, mode))
    zones = "limit_req_zone $binary_remote_addr zone=uni_general:10m rate=30r/s;\n    limit_req_zone $binary_remote_addr zone=uni_login:10m rate=6r/m;\n" if limit else ""
    conf = tmp_path / "nginx.conf"
    conf.write_text(f"pid {tmp_path}/n.pid;\nerror_log {tmp_path}/e.log;\nevents {{}}\nhttp {{\n    access_log off;\n"
                    f"    client_body_temp_path {tmp_path}/b; proxy_temp_path {tmp_path}/p; fastcgi_temp_path {tmp_path}/f;\n"
                    f"    uwsgi_temp_path {tmp_path}/u; scgi_temp_path {tmp_path}/s;\n    {zones}    include {vhost};\n}}\n")
    proc = subprocess.run(["nginx", "-t", "-c", str(conf), "-p", str(tmp_path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
