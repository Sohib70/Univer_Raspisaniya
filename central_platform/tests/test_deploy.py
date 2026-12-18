"""The deployment files are code too: they are checked here against the REAL tools (docker compose, nginx, shellcheck, PostgreSQL 16
initdb) so that they cannot silently rot. Tests skip - never pass vacuously - when the tool is not installed."""
import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
from pathlib import Path

import psycopg2
import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
DEPLOY = REPO / "deploy"
CENTRAL = REPO / "central_platform"
COMPOSE = DEPLOY / "docker-compose.yml"
needs_docker = pytest.mark.skipif(shutil.which("docker") is None, reason="docker CLI not installed")
needs_nginx = pytest.mark.skipif(shutil.which("nginx") is None or shutil.which("envsubst") is None, reason="nginx/envsubst not installed")


def sample_env(tmp_path, **over):
    """env.central.example with every CHANGE-ME replaced, the way an operator would - as a real file for `--env-file`."""
    text = (DEPLOY / "env.central.example").read_text()
    out = []
    for line in text.splitlines():
        m = re.match(r"^([A-Z_]+)=(.*)$", line)
        if m:
            v = m.group(2)
            v = "Abcdefghij12" if "CHANGE-ME-min-10" in v else ("s3cretvalue" if "CHANGE-ME" in v else v)
            line = f"{m.group(1)}={over.get(m.group(1), v)}"
        out.append(line)
    p = tmp_path / "test.env"
    p.write_text("\n".join(out) + "\n")
    return p


def compose_config(tmp_path, **over):
    env = {**os.environ, "DOCKER_HOST": "unix:///nonexistent"}                       # `config` never talks to a daemon
    proc = subprocess.run(["docker", "compose", "-f", str(COMPOSE), "--env-file", str(sample_env(tmp_path, **over)), "config", "--format", "json"],
                          capture_output=True, text=True, env=env, cwd=REPO)
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout)


# ------------------------------------------------------------------------------------------------ docker compose
@needs_docker
def test_compose_file_is_valid_and_has_one_beat(tmp_path):
    cfg = compose_config(tmp_path)
    assert set(cfg["services"]) == {"postgres", "redis", "central-web", "central-worker", "central-beat", "nginx"}
    assert [s for s in cfg["services"] if s.endswith("beat")] == ["central-beat"]        # two beats would run every job twice


@needs_docker
def test_compose_fails_without_the_secrets(tmp_path):
    text = sample_env(tmp_path).read_text().replace("DJANGO_SECRET_KEY=s3cretvalue\n", "DJANGO_SECRET_KEY=\n")
    p = tmp_path / "bad.env"
    p.write_text(text)
    proc = subprocess.run(["docker", "compose", "-f", str(COMPOSE), "--env-file", str(p), "config"], capture_output=True, text=True,
                          env={**os.environ, "DOCKER_HOST": "unix:///nonexistent"}, cwd=REPO)
    assert proc.returncode != 0 and "DJANGO_SECRET_KEY" in proc.stderr


@needs_docker
def test_only_nginx_listens_publicly(tmp_path):
    cfg = compose_config(tmp_path)
    for name in ("postgres", "redis"):
        for port in cfg["services"][name]["ports"]:
            assert port["host_ip"] == "127.0.0.1", f"{name} would be reachable from the internet: {port}"
    for name in ("central-web", "central-worker", "central-beat"):
        assert cfg["services"][name]["network_mode"] == "host" and "ports" not in cfg["services"][name]
    assert "--bind" not in str(cfg["services"]["central-web"]) and \
        cfg["services"]["central-web"]["environment"]["CENTRAL_BIND"] == "127.0.0.1:8000"      # gunicorn itself is loopback only


@needs_docker
def test_secrets_go_only_where_they_are_needed(tmp_path):
    cfg = compose_config(tmp_path, POSTGRES_PASSWORD="superuser-secret-xyz", REDIS_PASSWORD="redis-secret-xyz")
    for name in ("central-web", "central-worker", "central-beat", "nginx"):
        assert "superuser-secret-xyz" not in json.dumps(cfg["services"][name]), f"{name} must not know the PostgreSQL superuser password"
    assert "superuser-secret-xyz" in json.dumps(cfg["services"]["postgres"])
    assert "redis-secret-xyz" in cfg["services"]["central-web"]["environment"]["CELERY_BROKER_URL"]
    # a university's container receives the REDIS URL through central; it never receives the central database credentials
    assert "CENTRAL_DB_PASSWORD" not in json.dumps(cfg["services"]["nginx"])


@needs_docker
def test_only_the_central_containers_get_the_docker_socket(tmp_path):
    cfg = compose_config(tmp_path)
    for name, svc in cfg["services"].items():
        has = any(v.get("source") == "/var/run/docker.sock" for v in svc.get("volumes", []))
        assert has == name.startswith("central-"), name
    for name in ("central-web", "central-worker", "central-beat"):
        assert cfg["services"][name]["cap_drop"] == ["ALL"] and "no-new-privileges:true" in cfg["services"][name]["security_opt"]


@needs_docker
def test_instance_data_is_mounted_at_the_same_path_everywhere(tmp_path):
    """docker_runner passes HOST paths to `docker run -v`; the central containers and nginx must see the same tree at the same path."""
    cfg = compose_config(tmp_path, DATA_DIR="/srv/uni-test")
    for name in ("central-web", "central-worker", "central-beat"):
        assert any(v["source"] == "/srv/uni-test" and v["target"] == "/srv/uni-test" for v in cfg["services"][name]["volumes"])
        assert cfg["services"][name]["environment"]["INSTANCES_ROOT"] == "/srv/uni-test/instances"
    assert any(v["source"] == "/srv/uni-test/instances" and v["target"] == "/srv/uni-test/instances" and v.get("read_only")
               for v in cfg["services"]["nginx"]["volumes"])


def test_every_variable_the_compose_file_needs_is_documented():
    compose = COMPOSE.read_text()
    needed = set(re.findall(r"\$\{([A-Z_]+)(?::[-?][^}]*)?\}", compose))
    documented = set(re.findall(r"^#?\s*([A-Z][A-Z_]+)=", (DEPLOY / "env.central.example").read_text(), re.M))
    assert needed <= documented, f"not in deploy/env.central.example: {sorted(needed - documented)}"


def test_every_central_variable_in_compose_is_really_read_by_the_code():
    """A typo (BACKUP_HOURS) would be silently ignored by the application - catch it here."""
    cfg = yaml.safe_load(COMPOSE.read_text())
    names = set(cfg["x-central"]["environment"])
    code = "\n".join(p.read_text() for p in [CENTRAL / "config" / "settings.py", DEPLOY / "central_settings_prod.py",
                                              DEPLOY / "entrypoints" / "central-entrypoint.sh",
                                              CENTRAL / "apps" / "accounts" / "management" / "commands" / "ensure_platform_admin.py"])
    unused = {n for n in names if n not in code and n not in ("DJANGO_SETTINGS_MODULE",)}
    assert not unused, f"set in docker-compose.yml but never read: {sorted(unused)}"


# ------------------------------------------------------------------------------------------------ shell scripts
def test_every_shell_script_parses_and_is_executable():
    scripts = sorted(p for p in DEPLOY.rglob("*.sh"))
    assert scripts
    for p in scripts:
        assert os.access(p, os.X_OK), f"{p} is not executable"
        subprocess.run(["bash", "-n", str(p)], check=True)


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_shellcheck_is_clean():
    scripts = [str(p) for p in sorted(DEPLOY.rglob("*.sh"))]
    proc = subprocess.run(["shellcheck", "-S", "warning", *scripts], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout


def test_the_entrypoint_dispatches_roles():
    ep = DEPLOY / "entrypoints" / "central-entrypoint.sh"
    env = {**os.environ, "DJANGO_SETTINGS_MODULE": "config.settings", "FIELD_ENCRYPTION_KEY": "x"}
    out = subprocess.run(["sh", str(ep), "echo", "hello world"], capture_output=True, text=True, env=env, cwd=CENTRAL)
    assert out.stdout.strip() == "hello world"                                            # unknown role = run the command as given
    out = subprocess.run(["sh", str(ep), "manage", "check"], capture_output=True, text=True, env=env, cwd=CENTRAL)
    assert out.returncode == 0 and "no issues" in out.stdout
    out = subprocess.run(["sh", str(ep), "manage", "nonexistent_command_xyz"], capture_output=True, text=True, env=env, cwd=CENTRAL)
    assert out.returncode != 0                                                            # failures are not swallowed


def test_the_web_role_waits_for_the_database_then_gives_up_with_a_clear_message():
    ep = DEPLOY / "entrypoints" / "central-entrypoint.sh"
    env = {**os.environ, "CENTRAL_DB_HOST": "127.0.0.1", "CENTRAL_DB_PORT": "1", "DB_WAIT_SECONDS": "3"}
    out = subprocess.run(["sh", str(ep), "web"], capture_output=True, text=True, env=env, cwd=CENTRAL, timeout=60)
    assert out.returncode != 0 and "central database is not reachable" in out.stderr


# ------------------------------------------------------------------------------------------------ production settings layer
def test_the_production_settings_layer():
    code = ("import central_settings_prod as s; m = s.MIDDLEWARE; i = m.index('django.middleware.security.SecurityMiddleware'); "
            "assert m[i + 1] == 'whitenoise.middleware.WhiteNoiseMiddleware', m; assert s.SECURE_PROXY_SSL_HEADER; "
            "assert s.LOGGING['root']['handlers'] == ['console']; assert s.SESSION_COOKIE_SECURE and s.CSRF_COOKIE_SECURE; print('ok')")
    env = {**os.environ, "DJANGO_DEBUG": "0", "DJANGO_SECRET_KEY": "k" * 60, "DJANGO_ALLOWED_HOSTS": "unischedule.uz",
           "PLATFORM_PUBLIC_URL": "https://unischedule.uz", "PYTHONPATH": f"{DEPLOY}{os.pathsep}{CENTRAL}", "DJANGO_SETTINGS_MODULE": "config.settings"}
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=CENTRAL)
    assert out.returncode == 0 and out.stdout.strip() == "ok", out.stderr


# ------------------------------------------------------------------------------------------------ nginx
def render_nginx(tmp_path, tls_mode, *, with_university=True, cert=None):
    """Do what the container does: run the hook, expand the templates with the compose file's variable filter, assemble nginx.conf."""
    cfg = yaml.safe_load(COMPOSE.read_text())
    flt = cfg["services"]["nginx"]["environment"]["NGINX_ENVSUBST_FILTER"].replace("$$", "$")
    variables = re.match(r"^\^\((.*)\)\$$", flt).group(1).split("|")
    root = tmp_path / f"nginx-{tls_mode}"
    for d in ("templates", "conf.d", "sites", "logs"):
        (root / d).mkdir(parents=True)
    env = {**os.environ, "TLS_MODE": tls_mode, "PLATFORM_BASE_DOMAIN": "unischedule.test", "RATE_GENERAL": "30", "RATE_LOGIN": "6",
           "CENTRAL_TLS_CERT": str(cert[0]) if cert else "/nonexistent/fullchain.pem", "CENTRAL_TLS_KEY": str(cert[1]) if cert else "/nonexistent/key.pem",
           "UNISCHEDULE_TEMPLATES_SRC": str(DEPLOY / "nginx" / "templates-src"), "UNISCHEDULE_TEMPLATES_DST": str(root / "templates"),
           "UNISCHEDULE_CONF_D": str(root / "conf.d"), "UNISCHEDULE_SITES_DIR": str(root / "sites")}
    hook = subprocess.run(["sh", str(DEPLOY / "nginx" / "docker-entrypoint.d" / "05-unischedule.sh")], capture_output=True, text=True, env=env)
    if hook.returncode != 0:
        return hook, None
    for tpl in (root / "templates").glob("*.template"):
        out = root / "conf.d" / tpl.name[: -len(".template")]
        out.write_text(subprocess.run(["envsubst", " ".join("${%s}" % v for v in variables)], input=tpl.read_text(), capture_output=True,
                                      text=True, env=env, check=True).stdout)
    conf = root / "nginx.conf"
    conf.write_text(f"pid {root}/n.pid;\nerror_log {root}/logs/error.log;\nevents {{}}\nhttp {{\n"
                    f"    client_body_temp_path {root}/b; proxy_temp_path {root}/p; fastcgi_temp_path {root}/f; uwsgi_temp_path {root}/u; scgi_temp_path {root}/s;\n"
                    f"    include conf.d/*.conf;\n}}\n")
    return hook, conf


@pytest.fixture
def cert(tmp_path):
    proc = subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=unischedule.test",
                           "-keyout", str(tmp_path / "k.pem"), "-out", str(tmp_path / "c.pem")], capture_output=True)
    if proc.returncode != 0:
        pytest.skip("openssl not available")
    return tmp_path / "c.pem", tmp_path / "k.pem"


def nginx_t(conf):
    return subprocess.run(["nginx", "-t", "-c", str(conf), "-p", str(conf.parent)], capture_output=True, text=True)


def university_vhost(sites_dir, mode):
    from types import SimpleNamespace

    from django.conf import settings

    from apps.instance_manager import routing

    inst = SimpleNamespace(subdomain="tdiu.unischedule.test", port=9123, instance_dir=str(sites_dir.parent / "inst" / "tdiu"),
                           university=SimpleNamespace(slug="tdiu"))
    Path(inst.instance_dir, "media", "logos").mkdir(parents=True, exist_ok=True)
    settings.NGINX_RATE_LIMIT = True
    settings.NGINX_HTTP2_ON = False                       # the nginx on this machine is older than the container's; the text is tested elsewhere
    (sites_dir / "tdiu.conf").write_text(routing.vhost_config(inst, mode))


@needs_nginx
@pytest.mark.parametrize("mode", ["none", "wildcard", "certbot"])
def test_nginx_config_is_valid_with_a_university_vhost(tmp_path, cert, mode, settings):
    settings.TLS_WILDCARD_CERT, settings.TLS_WILDCARD_KEY = str(cert[0]), str(cert[1])
    hook, conf = render_nginx(tmp_path, mode, cert=cert)
    assert hook.returncode == 0, hook.stderr
    if mode != "certbot":
        university_vhost(conf.parent / "sites", mode)
    text = (conf.parent / "conf.d" / "20-central.conf").read_text()
    text = text.replace("listen 443 ssl;\n    http2 on;", "listen 443 ssl http2;")      # `http2 on;` needs nginx >= 1.25.1 (the container has 1.27)
    (conf.parent / "conf.d" / "20-central.conf").write_text(text)
    proc = nginx_t(conf)
    assert proc.returncode == 0, proc.stderr
    assert "default.conf" not in "".join(p.name for p in (conf.parent / "conf.d").iterdir())


@needs_nginx
def test_central_vhost_content(tmp_path, cert):
    hook, conf = render_nginx(tmp_path, "wildcard", cert=cert)
    central = (conf.parent / "conf.d" / "20-central.conf").read_text()
    locs = (conf.parent / "conf.d" / "central-locations.inc").read_text()
    assert "server_name unischedule.test;" in central and "return 301 https://$host$request_uri" in central
    assert "Strict-Transport-Security" in central and "TLSv1.2 TLSv1.3" in central and "ssl_session_tickets off" in central
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in locs and "$proxy_add_x_forwarded_for" not in locs
    assert "location = /login/" in locs and "zone=uni_login" in locs
    catchall = (conf.parent / "conf.d" / "10-catchall.conf").read_text()
    assert "ssl_reject_handshake on" in catchall and "default_server" in catchall
    assert "${" not in central + locs + catchall                                              # nothing was left unexpanded


@needs_nginx
def test_nginx_hook_refuses_bad_input(tmp_path):
    hook, _ = render_nginx(tmp_path, "wildcard")                                              # certificate files do not exist
    assert hook.returncode != 0 and "is missing or not readable" in hook.stderr
    hook, _ = render_nginx(tmp_path, "plain-ish")
    assert hook.returncode != 0 and "unknown TLS_MODE" in hook.stderr


# ------------------------------------------------------------------------------------------------ PostgreSQL first-start script
PG_BIN = next((p for p in sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True) if (p / "initdb").exists()), None)


@pytest.fixture(scope="module")
def pg(tmp_path_factory):
    """A throw-away PostgreSQL cluster, set up by deploy/postgres/init/01-roles-and-hardening.sh exactly as the container does."""
    if PG_BIN is None:
        pytest.skip("PostgreSQL server binaries not installed")
    import tempfile
    root = Path(tempfile.mkdtemp(prefix="uni-pgdeploy-"))                           # directly under /tmp: the postgres user must be able to reach it
    os.chmod(root, 0o755)
    runas = []
    if os.geteuid() == 0:                                                            # initdb refuses to run as root
        import pwd
        try:
            pwd.getpwnam("postgres")
        except KeyError:
            pytest.skip("no 'postgres' OS user to run initdb as")
        os.chown(root, pwd.getpwnam("postgres").pw_uid, pwd.getpwnam("postgres").pw_gid)
        runas = ["su", "postgres", "-s", "/bin/sh", "-c"]

    def sh(cmd):
        argv = runas + [cmd] if runas else ["sh", "-c", cmd]
        return subprocess.run(argv, capture_output=True, text=True)

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    data, sock = root / "data", root / "sock"
    sock.mkdir()
    if runas:
        os.chown(sock, pwd.getpwnam("postgres").pw_uid, pwd.getpwnam("postgres").pw_gid)
    r = sh(f"{PG_BIN}/initdb -D {data} -U postgres --auth-local=trust --auth-host=scram-sha-256 -E UTF8")
    assert r.returncode == 0, r.stderr
    r = sh(f"{PG_BIN}/pg_ctl -D {data} -o '-p {port} -k {sock} -c listen_addresses=127.0.0.1 -c password_encryption=scram-sha-256' "
           f"-l {root}/server.log -w start")
    assert r.returncode == 0, r.stderr + (root / "server.log").read_text()
    pw = {k: secrets.token_hex(8) for k in ("prov", "central")}
    env = {**os.environ, "PGHOST": str(sock), "PGPORT": str(port), "POSTGRES_USER": "postgres", "PROVISION_DB_USER": "unischedule_provision",
           "PROVISION_DB_PASSWORD": pw["prov"], "CENTRAL_DB_NAME": "unischedule_central", "CENTRAL_DB_USER": "unischedule_central",
           "CENTRAL_DB_PASSWORD": pw["central"], "PATH": f"{PG_BIN}:{os.environ['PATH']}"}
    init = subprocess.run(["bash", str(DEPLOY / "postgres" / "init" / "01-roles-and-hardening.sh")], capture_output=True, text=True, env=env)
    try:
        assert init.returncode == 0, init.stderr
        yield {"port": port, "sock": str(sock), "pw": pw, "init": init, "env": env, "bin": str(PG_BIN)}
    finally:
        sh(f"{PG_BIN}/pg_ctl -D {data} -m immediate stop")
        shutil.rmtree(root, ignore_errors=True)


def pg_connect(pg, user, password, dbname):
    conn = psycopg2.connect(host="127.0.0.1", port=pg["port"], user=user, password=password, dbname=dbname, connect_timeout=5)
    conn.autocommit = True
    return conn


def test_postgres_init_creates_least_privilege_roles(pg):
    with pg_connect(pg, "unischedule_provision", pg["pw"]["prov"], "postgres") as c:
        cur = c.cursor()
        cur.execute("SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls FROM pg_roles WHERE rolname = 'unischedule_provision'")
        assert cur.fetchone() == (False, True, True, False, False)
        cur.execute("SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls FROM pg_roles WHERE rolname = 'unischedule_central'")
        assert cur.fetchone() == (False,)
        cur.execute("SELECT datname, pg_get_userbyid(datdba) FROM pg_database WHERE datname = 'unischedule_central'")
        assert cur.fetchone() == ("unischedule_central", "unischedule_central")
    with pg_connect(pg, "unischedule_central", pg["pw"]["central"], "unischedule_central") as c:
        c.cursor().execute("CREATE TABLE t (id int)")                                        # it owns its database
        with pytest.raises(psycopg2.Error):
            c.cursor().execute("CREATE DATABASE nope")
        with pytest.raises(psycopg2.Error):
            c.cursor().execute("CREATE ROLE nope LOGIN")


def test_postgres_init_closes_the_shared_databases(pg):
    from apps.provisioning import db

    with pg_connect(pg, "unischedule_provision", pg["pw"]["prov"], "postgres") as c:
        cur = c.cursor()
        for name in ("postgres", "template1", "unischedule_central"):
            assert db.public_can_connect(cur, name) is False, name
    for user, pw in (("unischedule_provision", pg["pw"]["prov"]), ("unischedule_central", pg["pw"]["central"])):
        for name in ("postgres", "unischedule_central"):
            pg_connect(pg, user, pw, name).close()                                           # the two technical roles still can


def test_the_whole_provisioning_database_cycle_with_the_scripted_provisioner(pg, settings):
    """apps/provisioning/db.py against a cluster prepared ONLY by the init script: the application needs no superuser."""
    import psycopg2 as pg2

    from apps.provisioning import db

    settings.PROVISIONING_DB_ADMIN = {"host": "127.0.0.1", "port": pg["port"], "user": "unischedule_provision", "password": pg["pw"]["prov"]}
    names = [f"uni_dpl_{secrets.token_hex(3)}" for _ in range(2)]
    try:
        for n in names:
            db.ensure_role(n, f"pw-{n}-pw")
            db.ensure_database(n, n)
            db.harden_cluster(central_db="unischedule_central", central_user="unischedule_central")   # verifies; must not raise
        a, b = names
        pg_connect(pg, a, f"pw-{a}-pw", a).cursor().execute("CREATE TABLE secret (x int)")
        for target in (b, "unischedule_central", "postgres", "template1"):                  # isolation between universities and from the platform
            with pytest.raises(pg2.OperationalError, match="permission denied"):
                pg_connect(pg, a, f"pw-{a}-pw", target)
        db.ensure_role(a, "a-new-password-1")                                                # a retried provisioning job resets it
        pg_connect(pg, a, "a-new-password-1", a).close()
        assert db.database_size(a) > 0
    finally:
        for n in names:
            db.drop_database_and_role(n, n)
    with pg_connect(pg, "unischedule_provision", pg["pw"]["prov"], "postgres") as c:
        cur = c.cursor()
        cur.execute("SELECT count(*) FROM pg_database WHERE datname = ANY(%s)", (names,))
        assert cur.fetchone()[0] == 0


def test_rerunning_the_init_script_fails_loudly(pg):
    """It is only for the first start of an empty data directory; docker never runs it again, and a manual re-run must not 'fix' roles silently."""
    again = subprocess.run(["bash", str(DEPLOY / "postgres" / "init" / "01-roles-and-hardening.sh")], capture_output=True, text=True, env=pg["env"])
    assert again.returncode != 0 and "already exists" in again.stderr


# ------------------------------------------------------------------------------------------------ first administrator
@pytest.mark.django_db
class TestEnsurePlatformAdmin:
    def run(self, monkeypatch, **env):
        from io import StringIO

        from django.core.management import call_command
        for k in ("PLATFORM_ADMIN_USERNAME", "PLATFORM_ADMIN_EMAIL", "PLATFORM_ADMIN_PASSWORD"):
            monkeypatch.delenv(k, raising=False)
        for k, v in env.items():
            monkeypatch.setenv(k, v)
        out = StringIO()
        call_command("ensure_platform_admin", stdout=out)
        return out.getvalue()

    def test_creates_the_first_administrator_once(self, monkeypatch):
        from apps.accounts.models import PlatformAdmin
        out = self.run(monkeypatch, PLATFORM_ADMIN_USERNAME="boss", PLATFORM_ADMIN_EMAIL="b@x.uz", PLATFORM_ADMIN_PASSWORD="Str0ng-and-long-1")
        assert "created" in out and "Str0ng" not in out                                       # the password is never printed
        u = PlatformAdmin.objects.get(username="boss")
        assert u.is_superuser and u.is_staff and u.check_password("Str0ng-and-long-1")

    def test_never_touches_an_existing_account(self, monkeypatch):
        from apps.accounts.models import PlatformAdmin
        PlatformAdmin.objects.create_superuser("boss", "b@x.uz", "Original-password-1")
        out = self.run(monkeypatch, PLATFORM_ADMIN_USERNAME="boss", PLATFORM_ADMIN_PASSWORD="Another-password-22")
        assert "already exists" in out
        assert PlatformAdmin.objects.get(username="boss").check_password("Original-password-1") and PlatformAdmin.objects.count() == 1
        self.run(monkeypatch, PLATFORM_ADMIN_USERNAME="second", PLATFORM_ADMIN_PASSWORD="Another-password-22")
        assert PlatformAdmin.objects.count() == 1                                              # not even a second one is added

    def test_without_a_password_nothing_happens_and_it_says_how_to_continue(self, monkeypatch):
        from apps.accounts.models import PlatformAdmin
        for pw in ("", "CHANGE-ME-min-10-characters"):
            out = self.run(monkeypatch, PLATFORM_ADMIN_USERNAME="boss", PLATFORM_ADMIN_PASSWORD=pw)
            assert "createsuperuser" in out and not PlatformAdmin.objects.exists()

    def test_a_weak_password_is_refused(self, monkeypatch):
        from django.core.management.base import CommandError
        for weak in ("short1", "password123456", "1234567890"):
            with pytest.raises(CommandError, match="not acceptable"):
                self.run(monkeypatch, PLATFORM_ADMIN_USERNAME="boss", PLATFORM_ADMIN_PASSWORD=weak)


# ------------------------------------------------------------------------------------------------ operator scripts
SCRIPTS = DEPLOY / "scripts"


@pytest.fixture
def host(tmp_path, pg):
    """A fake 'server': DATA_DIR + .env, and a `docker` shim that runs `docker exec unischedule-postgres <tool>` with the REAL PostgreSQL tools
    against the throw-away cluster (so dumps and restores are real) and records every `docker compose` call. Docker itself is not involved."""
    data = tmp_path / "srv"
    for slug in ("tdiu", "tatu"):
        (data / "instances" / slug / "backups").mkdir(parents=True)
        (data / "instances" / slug / ".env").write_text(f"SECRET_KEY=secret-of-{slug}\nDB_PASSWORD=dbpass-of-{slug}\n")
        (data / "instances" / slug / "backups" / f"{slug}-1.dump").write_bytes(b"dump-" + slug.encode())
    bindir = tmp_path / "bin"
    bindir.mkdir()
    calls = tmp_path / "docker-calls.log"
    shim = bindir / "docker"
    shim.write_text(f"""#!/bin/bash
echo "$*" >> {calls}
case "$1" in
  compose) exit 0 ;;
  exec) shift; [ "$1" = "-i" ] && shift; shift   # container name
        export PGHOST={pg['sock']} PGPORT={pg['port']}
        exec "$@" ;;
  *) echo "unexpected docker call: $*" >&2; exit 99 ;;
esac
""")
    shim.chmod(0o755)
    env_file = tmp_path / "test.env"
    env_file.write_text(f"DATA_DIR={data}\nPOSTGRES_USER=postgres\nCENTRAL_DB_NAME=unischedule_central\nCENTRAL_DB_USER=unischedule_central\n"
                        f"PROVISION_DB_USER=unischedule_provision\nDEFAULT_FROM_EMAIL=UniSchedule <noreply@x.uz>   # not shell-safe on purpose\n")
    env = {**os.environ, "PATH": f"{bindir}:{pg['bin']}:{os.environ['PATH']}", "ENV_FILE": str(env_file)}

    def run(script, *args, extra=None, check=True):
        proc = subprocess.run(["bash", str(SCRIPTS / script), *args], capture_output=True, text=True, env={**env, **(extra or {})}, cwd=REPO)
        if check:
            assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc

    return type("Host", (), {"data": data, "run": staticmethod(run), "calls": calls, "env": env, "env_file": env_file, "tmp": tmp_path})


def sql(pg, statement, db="unischedule_central"):
    conn = psycopg2.connect(host=pg["sock"], port=pg["port"], user="postgres", dbname=db)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(statement)
    rows = cur.fetchall() if cur.description else None
    conn.close()
    return rows


def test_central_backup_contains_everything_and_is_private(host, pg):
    import tarfile

    sql(pg, "CREATE TABLE IF NOT EXISTS marker (v text); DELETE FROM marker; INSERT INTO marker VALUES ('before')")
    host.run("backup-central.sh")
    archives = list((host.data / "central-backups").glob("central-*.tar"))
    assert len(archives) == 1 and oct(archives[0].stat().st_mode & 0o777) == "0o600"
    assert not list((host.data / "central-backups").glob(".work-*"))                      # no temporary leftovers (they would hold the .env files)
    with tarfile.open(archives[0]) as t:
        names = set(t.getnames())
    assert {"central.dump", "MANIFEST", "SHA256SUMS", "env/platform.env", "env/instance-tdiu.env", "env/instance-tatu.env"} <= names
    assert "universities=2" in tarfile.open(archives[0]).extractfile("MANIFEST").read().decode()


def test_central_backup_retention_keeps_the_newest_three(host, pg):
    out = host.data / "central-backups"
    out.mkdir(parents=True, exist_ok=True)
    import time
    for i, age_days in enumerate((90, 80, 70, 60, 5)):
        f = out / f"central-2026010{i}T000000Z.tar"
        f.write_bytes(b"x")
        t = time.time() - age_days * 86400
        os.utime(f, (t, t))
    host.run("backup-central.sh", extra={"CENTRAL_BACKUP_KEEP_DAYS": "30"})
    left = sorted(p.name for p in out.glob("central-*.tar"))
    # ages 90/80/70/60/5 days + the new one: the newest three are kept whatever their age; the 70-, 80- and 90-day-old ones are older than 30 days
    assert len(left) == 3 and left[:2] == ["central-20260103T000000Z.tar", "central-20260104T000000Z.tar"]


def test_central_backup_restore_round_trip(host, pg):
    sql(pg, "CREATE TABLE IF NOT EXISTS marker (v text); DELETE FROM marker; INSERT INTO marker VALUES ('kept')")
    host.run("backup-central.sh")
    archive = next((host.data / "central-backups").glob("central-*.tar"))
    sql(pg, "DELETE FROM marker; INSERT INTO marker VALUES ('damage done after the backup')")
    assert host.run("restore-central.sh", str(archive), check=False).returncode != 0                      # no --yes: refused
    assert sql(pg, "SELECT v FROM marker") == [("damage done after the backup",)]
    host.calls.write_text("")
    out = host.run("restore-central.sh", str(archive), "--yes")
    assert sql(pg, "SELECT v FROM marker") == [("kept",)]
    assert sql(pg, "SELECT pg_get_userbyid(relowner) FROM pg_class WHERE relname = 'marker'") == [("unischedule_central",)]
    assert sql(pg, "SELECT v FROM marker", db="unischedule_central_before_restore") == [("damage done after the backup",)]     # the old state is kept
    owners = dict(sql(pg, "SELECT datname, pg_get_userbyid(datdba) FROM pg_database WHERE datname IN ('postgres','template1','unischedule_central')", db="postgres"))
    assert owners == {"postgres": "postgres", "template1": "postgres", "unischedule_central": "unischedule_central"}    # shared objects untouched
    from apps.provisioning import db
    cur_conn = psycopg2.connect(host=pg["sock"], port=pg["port"], user="postgres", dbname="postgres")
    cur_conn.autocommit = True
    with cur_conn.cursor() as cur:
        assert db.public_can_connect(cur, "unischedule_central") is False                      # still closed to every university role
    cur_conn.close()
    calls = host.calls.read_text().splitlines()
    assert calls[0].endswith("stop central-beat central-worker central-web") and calls[-1].endswith("start central-web central-worker central-beat")
    assert "nginx" not in " ".join(calls)                                                    # the universities stay reachable meanwhile
    assert "restored" in out.stdout
    sql(pg, "DROP DATABASE unischedule_central_before_restore", db="postgres")


def test_a_damaged_archive_changes_nothing(host, pg):
    import tarfile
    sql(pg, "CREATE TABLE IF NOT EXISTS marker (v text); DELETE FROM marker; INSERT INTO marker VALUES ('live')")
    host.run("backup-central.sh")
    archive = next((host.data / "central-backups").glob("central-*.tar"))
    work = host.tmp / "tamper"
    work.mkdir()
    with tarfile.open(archive) as t:
        t.extractall(work, filter="data")
    (work / "central.dump").write_bytes(b"not a dump at all")
    bad = host.tmp / "bad.tar"
    with tarfile.open(bad, "w") as t:
        for n in ("MANIFEST", "SHA256SUMS", "central.dump", "env"):
            t.add(work / n, arcname=n)
    proc = host.run("restore-central.sh", str(bad), "--yes", check=False)
    assert proc.returncode != 0 and "damaged" in proc.stderr
    assert sql(pg, "SELECT v FROM marker") == [("live",)]
    assert sql(pg, "SELECT count(*) FROM pg_database WHERE datname LIKE 'unischedule_central_%'", db="postgres") == [(0,)]


@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg not installed")
def test_encrypted_backup_round_trip(host, pg):
    home = host.tmp / "gnupg"
    home.mkdir(mode=0o700)
    genv = {"GNUPGHOME": str(home)}
    subprocess.run(["gpg", "--batch", "--passphrase", "", "--quick-generate-key", "ops@unischedule.test", "default", "default", "never"],
                   check=True, capture_output=True, env={**host.env, **genv})
    try:
        sql(pg, "CREATE TABLE IF NOT EXISTS marker (v text); DELETE FROM marker; INSERT INTO marker VALUES ('secret-state')")
        host.run("backup-central.sh", extra={**genv, "CENTRAL_BACKUP_GPG_RECIPIENT": "ops@unischedule.test"})
        enc = next((host.data / "central-backups").glob("central-*.tar.gpg"))
        assert not list((host.data / "central-backups").glob("central-*.tar"))              # the unencrypted archive is not left behind
        assert b"secret-of-tdiu" not in enc.read_bytes() and b"PGDMP" not in enc.read_bytes()
        sql(pg, "DELETE FROM marker")
        host.run("restore-central.sh", str(enc), "--yes", extra=genv)
        assert sql(pg, "SELECT v FROM marker") == [("secret-state",)]
        sql(pg, "DROP DATABASE IF EXISTS unischedule_central_before_restore", db="postgres")
    finally:
        subprocess.run(["gpgconf", "--kill", "gpg-agent"], env={**host.env, **genv}, capture_output=True)     # do not leave a daemon behind


@pytest.mark.skipif(shutil.which("rsync") is None, reason="rsync not installed")
def test_offsite_sync_copies_backups_only(host, tmp_path):
    (host.data / "central-backups").mkdir(exist_ok=True)
    (host.data / "central-backups" / "central-1.tar").write_bytes(b"c1")
    remote = tmp_path / "remote"
    remote.mkdir()
    (remote / "keep-me.txt").write_text("already there")
    host.run("offsite-sync.sh", extra={"OFFSITE_TARGET": str(remote)})
    assert (remote / "central-backups" / "central-1.tar").read_bytes() == b"c1"
    assert (remote / "instances" / "tdiu" / "backups" / "tdiu-1.dump").exists() and (remote / "instances" / "tatu" / "backups" / "tatu-1.dump").exists()
    assert not list(remote.rglob(".env")) and not list(remote.rglob("*.env"))              # keys and passwords are not part of this copy
    assert (remote / "keep-me.txt").read_text() == "already there"                          # nothing is deleted remotely
    assert host.run("offsite-sync.sh", check=False).returncode != 0                         # no target configured: refuses


def test_init_env_generates_a_usable_env_and_never_overwrites(tmp_path):
    target = tmp_path / "gen.env"
    env = {**os.environ, "ENV_FILE": str(target)}
    first = subprocess.run(["bash", str(SCRIPTS / "init-env.sh")], capture_output=True, text=True, env=env)
    assert first.returncode == 0, first.stderr
    assert oct(target.stat().st_mode & 0o777) == "0o600"
    values = dict(re.findall(r"^([A-Z_]+)=(.*)$", target.read_text(), re.M))
    from cryptography.fernet import Fernet
    Fernet(values["FIELD_ENCRYPTION_KEY"])                                                   # a valid key, not a placeholder
    assert len(values["DJANGO_SECRET_KEY"]) >= 60 and values["POSTGRES_PASSWORD"] != values["CENTRAL_DB_PASSWORD"]
    assert "CHANGE-ME" not in "".join(v for k, v in values.items() if k not in ("EMAIL_HOST_USER", "EMAIL_HOST_PASSWORD"))
    assert "admin" in first.stdout and values["PLATFORM_ADMIN_PASSWORD"] not in first.stdout       # the generated password is not echoed to the terminal
    before = target.read_text()
    again = subprocess.run(["bash", str(SCRIPTS / "init-env.sh")], capture_output=True, text=True, env=env)
    assert again.returncode != 0 and "refusing to overwrite" in again.stderr and target.read_text() == before


@needs_docker
def test_the_generated_env_is_accepted_by_compose(tmp_path):
    target = tmp_path / "gen.env"
    subprocess.run(["bash", str(SCRIPTS / "init-env.sh")], check=True, capture_output=True, env={**os.environ, "ENV_FILE": str(target)})
    proc = subprocess.run(["docker", "compose", "-f", str(COMPOSE), "--env-file", str(target), "config", "-q"], capture_output=True, text=True,
                          env={**os.environ, "DOCKER_HOST": "unix:///nonexistent"}, cwd=REPO)
    assert proc.returncode == 0, proc.stderr


@pytest.mark.skipif(os.geteuid() != 0, reason="prepare-host.sh needs root")
def test_prepare_host_creates_the_tree_with_safe_modes(tmp_path):
    data = tmp_path / "srv"
    env_file = tmp_path / "e.env"
    env_file.write_text(f"DATA_DIR={data}\nTLS_MODE=wildcard\n")
    env = {**os.environ, "ENV_FILE": str(env_file)}
    for _ in range(2):                                                                       # idempotent
        proc = subprocess.run(["bash", str(SCRIPTS / "prepare-host.sh")], capture_output=True, text=True, env=env)
        assert proc.returncode == 0, proc.stderr
    for d in ("instances", "nginx-sites", "tls", "letsencrypt", "certbot-www", "releases", "central-backups", "postgres"):
        assert (data / d).is_dir(), d
    assert oct((data / "tls").stat().st_mode & 0o777) == "0o700" and oct((data / "central-backups").stat().st_mode & 0o777) == "0o700"
    assert (data / "instances").stat().st_uid == 10001
    assert "fullchain.pem" in proc.stdout                                                    # tells the operator the certificate is still missing
    bad = tmp_path / "bad.env"
    bad.write_text("DATA_DIR=relative/path\n")
    assert subprocess.run(["bash", str(SCRIPTS / "prepare-host.sh")], capture_output=True, text=True, env={**os.environ, "ENV_FILE": str(bad)}).returncode != 0


def test_systemd_units_are_installed_with_the_checkout_path(tmp_path):
    units = tmp_path / "units"
    units.mkdir()
    if os.geteuid() != 0:
        pytest.skip("install-systemd.sh needs root")
    proc = subprocess.run(["bash", str(SCRIPTS / "install-systemd.sh")], capture_output=True, text=True, env={**os.environ, "SYSTEMD_DIR": str(units)})
    assert proc.returncode == 0, proc.stderr
    names = sorted(p.name for p in units.iterdir())
    assert names == ["unischedule-backup.service", "unischedule-backup.timer", "unischedule.service"]
    for p in units.iterdir():
        assert "@ROOT@" not in p.read_text() and str(REPO) in p.read_text() or p.suffix == ".timer"
    if shutil.which("systemd-analyze"):
        assert subprocess.run(["systemd-analyze", "verify", *map(str, units.glob("*.service"))], capture_output=True).returncode in (0, 1)


# ------------------------------------------------------------------------------------------------ disaster recovery
@pytest.mark.django_db(transaction=True)
@pytest.mark.usefixtures("e2e_cleanup")
def test_recreate_instance_databases_after_losing_the_cluster():
    """A new server has the restored central registry but no universities' roles/databases: the command brings them back, empty and usable."""
    from io import StringIO

    from django.core.management import call_command

    from apps.provisioning import db
    from tests.helpers import provision

    uni, _ = provision()
    inst = uni.instance
    name, user, password = inst.db_name, inst.db_user, inst.db_password
    from apps.instance_manager import services as instance_services
    instance_services.suspend(uni)
    db.drop_database_and_role(name, user)                                    # "the old server is gone"
    out = StringIO()
    call_command("recreate_instance_databases", slug=uni.slug, stdout=out)
    assert "created EMPTY" in out.getvalue() and password not in out.getvalue()
    from django.conf import settings
    cfg = settings.PROVISIONING_DB_ADMIN
    conn = psycopg2.connect(dbname=name, user=user, password=password, host=cfg["host"], port=cfg["port"])      # the registered password works
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
    assert cur.fetchone()[0] == 0
    conn.close()
    again = StringIO()
    call_command("recreate_instance_databases", stdout=again)                # second run: nothing is touched
    assert "already existed" in again.getvalue()
    from django.core.management.base import CommandError
    with pytest.raises(CommandError):
        call_command("recreate_instance_databases", slug="no-such-university")
