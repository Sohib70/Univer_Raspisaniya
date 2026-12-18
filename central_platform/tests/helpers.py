"""Shared helpers for the central-platform tests. Provisioning here is REAL: real PostgreSQL roles and
databases, real instance processes. Everything created by the tests is prefixed ``pt-``/``uni_pt_`` so the
sweeper can remove leftovers even after a crashed run."""
import http.client
import re
import secrets
import urllib.parse

import psutil
from django.core import mail

from apps.provisioning import db
from apps.universities import services
from apps.universities.forms import UniversityRegistrationForm

TEST_PORT_START, TEST_PORT_END = 19000, 19399
CRED_RE = re.compile(r"/credentials/([\w-]+)/")


def new_code(prefix="pt"):
    return f"{prefix}-{secrets.token_hex(3)}"


def form_data(code, **over):
    host = re.sub(r"[^a-z0-9-]", "", code.lower()) or "uni"
    data = dict(
        full_name=f"{code} University", short_name=code[:20], code=code, university_type="state",
        region="Toshkent", city="Toshkent", address="Navoi street 1", phone="+998 71 123 45 67",
        email=f"info@{host}.uz", admin_full_name="Ali Valiyev", admin_email=f"admin@{host}.uz",
        admin_phone="+998 90 123 45 67",
    )
    data.update(over)
    return data


def provision(code=None, **over):
    """Register a university through the real service; with eager Celery the pipeline runs right away
    (the call must happen outside a wrapping transaction so on_commit fires)."""
    code = code or new_code()
    form = UniversityRegistrationForm(form_data(code, **over))
    assert form.is_valid(), form.errors.as_json()
    uni, job = services.register_university(form)
    uni.refresh_from_db()
    job.refresh_from_db()
    return uni, job


def reveal_admin_password(client):
    """Follow the one-time e-mail link exactly like the university admin would."""
    body = mail.outbox[-1].body
    token = CRED_RE.search(body).group(1)
    assert client.get(f"/credentials/{token}/").status_code == 200
    resp = client.post(f"/credentials/{token}/")
    assert resp.status_code == 200
    return re.search(r"<pre[^>]*>(.*?)</pre>", resp.content.decode(), re.S).group(1).strip(), token


class InstanceHTTP:
    """Minimal HTTP client that talks to an instance port with an explicit Host header and a cookie jar."""

    def __init__(self, port, host):
        self.port, self.host, self.cookies = port, host, {}

    def request(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        h = {"Host": host or self.host, **(headers or {})}
        if self.cookies:
            h["Cookie"] = "; ".join(f"{k}={v}" for k, v in self.cookies.items())
        conn.request(method, path, body, h)
        r = conn.getresponse()
        data = r.read().decode(errors="replace")
        for sc in r.msg.get_all("Set-Cookie") or []:
            k, _, v = sc.split(";", 1)[0].partition("=")
            self.cookies[k] = v
        conn.close()
        return r.status, r.getheader("Location"), data

    def login(self, username, password):
        _, _, html = self.request("GET", "/login/")
        token = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html).group(1)
        body = urllib.parse.urlencode({"username": username, "password": password, "csrfmiddlewaretoken": token})
        status, _, _ = self.request("POST", "/login/", body, {"Content-Type": "application/x-www-form-urlencoded",
                                                              "Referer": f"http://{self.host}/login/"})
        return status == 302


def _is_test_instance(cmd):
    """A web process (runserver / gunicorn --bind 127.0.0.1:<test port>) or a Celery worker of a ``pt-`` test university."""
    if "celery" in cmd and "-Q" in cmd:
        i = cmd.index("-Q")
        return i + 1 < len(cmd) and cmd[i + 1].startswith("pt-")
    if "runserver" not in cmd and "gunicorn" not in cmd:
        return False
    for a in cmd:
        m = re.fullmatch(r"127\.0\.0\.1:(\d+)", a)
        if m and TEST_PORT_START <= int(m.group(1)) <= TEST_PORT_END:
            return True
    return False


def kill_test_instances():
    victims = []
    for p in psutil.process_iter(["cmdline"]):
        if _is_test_instance(p.info["cmdline"] or []):
            victims.append(p)
    for p in victims:
        try:
            p.terminate()
        except psutil.Error:
            pass
    psutil.wait_procs(victims, timeout=5)
    for p in victims:
        try:
            if p.is_running():
                p.kill()
        except psutil.Error:
            pass


def drop_test_databases():
    with db.admin_cursor() as cur:
        cur.execute("SELECT datname FROM pg_database WHERE datname LIKE 'uni\\_pt\\_%'")
        names = [r[0] for r in cur.fetchall()]
        cur.execute("SELECT rolname FROM pg_roles WHERE rolname LIKE 'uni\\_pt\\_%'")
        roles = [r[0] for r in cur.fetchall()]
    for n in names:
        db.drop_database_and_role(n, n)
    for r in roles:
        db.drop_database_and_role("-none-", r)


def sweep():
    kill_test_instances()
    drop_test_databases()
