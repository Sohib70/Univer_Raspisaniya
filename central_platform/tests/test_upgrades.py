"""Code releases and per-university upgrades: safety backup, migrate, health wait, automatic rollback, manual rollback.

The database parts are REAL (pg_dump / pg_restore / role + database per university, see test_backups.World); the application process is
replaced by a recorder so a test can decide what "migrate" and "health" do. One test at the end runs a REAL instance through a real upgrade."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from apps.audit.models import PlatformAuditLog
from apps.backups import services as backups
from apps.backups.models import BackupRecord
from apps.instance_manager import releases, runner
from apps.instance_manager.models import CodeRelease, UpgradeRecord

from .test_backups import World

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("e2e_cleanup")]


class Sim:
    """What the fake application does: ``migrate`` runs ``on_migrate``; the new version answers health only if ``healthy``."""

    def __init__(self, w):
        self.w, self.events = w, []
        self.healthy, self.migrate_rc, self.on_migrate = True, 0, None
        self.versions_seen = []

    def run_manage(self, inst, *args, **kw):
        self.events.append(("manage", args[0], inst.code_version))
        if self.on_migrate:
            self.on_migrate(self.w)
        return SimpleNamespace(returncode=self.migrate_rc, stdout="", stderr="boom: relation does not exist" if self.migrate_rc else "")

    def probe(self, inst, timeout=2.0):
        self.versions_seen.append(inst.code_version)
        return {"database": "ok", "version": inst.code_version} if (self.healthy or inst.code_version == "0.1.0") else None


@pytest.fixture
def sim(tmp_path, monkeypatch, settings):
    settings.UPGRADE_HEALTH_TIMEOUT = 0
    w = World(tmp_path)
    s = Sim(w)
    monkeypatch.setattr(runner, "stop", lambda inst: s.events.append(("stop", None, inst.code_version)))
    monkeypatch.setattr(runner, "start", lambda inst: s.events.append(("start", None, inst.code_version)))
    monkeypatch.setattr(runner, "run_manage", s.run_manage)
    monkeypatch.setattr(runner, "worker_alive", lambda inst: True)
    monkeypatch.setattr(releases, "probe", s.probe)
    return s


def release(version="0.2.0", **kw):
    return CodeRelease.objects.create(version=version, code_dir=kw.pop("code_dir", f"/releases/{version}"), **kw)


def upgrade(sim, rel, user=None):
    inst = sim.w.inst
    inst.refresh_from_db()
    rec = releases.start_upgrade(inst, rel, user=user)
    return releases.execute_upgrade(rec, rel)


def env_version(inst):
    return [l for l in (Path(inst.instance_dir) / ".env").read_text().splitlines() if l.startswith("CODE_VERSION=")]


# ---------------------------------------------------------------------------------------------------------- releases
def test_register_release_validates_everything(settings, tmp_path, platform_admin):
    settings.RELEASES_ROOT = tmp_path / "rel"
    (tmp_path / "rel" / "1.0.0").mkdir(parents=True)
    (tmp_path / "rel" / "1.0.0" / "manage.py").write_text("")
    rel = releases.register_release("1.0.0", code_dir=str(tmp_path / "rel" / "1.0.0"), notes="first", is_default=True, user=platform_admin)
    assert rel.is_default and rel.code_dir == str((tmp_path / "rel" / "1.0.0").resolve())
    assert PlatformAuditLog.objects.filter(action="release.create", target="1.0.0").exists()
    bad = [("", {}, "may contain"), ("../../x", {}, "may contain"), ("a b", {}, "may contain"), ("-v", {}, "may contain"), ("x" * 31, {}, "may contain"),
           ("1.0.0", {"code_dir": str(tmp_path / "rel" / "1.0.0")}, "already exists"), ("1.0.0".upper(), {}, "already exists"),
           ("2.0.0", {}, "directory"), ("2.0.0", {"code_dir": "relative/path"}, "absolute"),
           ("2.0.0", {"code_dir": str(tmp_path)}, "inside the releases folder"), ("2.0.0", {"code_dir": "/etc"}, "inside the releases folder"),
           ("2.0.0", {"code_dir": str(tmp_path / "rel")}, "no manage.py")]
    for version, kw, message in bad:
        with pytest.raises(releases.ReleaseError, match=message):
            releases.register_release(version, **kw)
    link = tmp_path / "rel" / "evil"
    link.symlink_to("/etc")
    with pytest.raises(releases.ReleaseError, match="inside the releases folder"):       # a symlink cannot smuggle a foreign directory in
        releases.register_release("2.0.1", code_dir=str(link))
    assert CodeRelease.objects.count() == 1


def test_only_one_default_release(settings, tmp_path):
    settings.RELEASES_ROOT = tmp_path
    for v in ("1.0", "2.0"):
        (tmp_path / v).mkdir()
        (tmp_path / v / "manage.py").write_text("")
    a = releases.register_release("1.0", code_dir=str(tmp_path / "1.0"), is_default=True)
    b = releases.register_release("2.0", code_dir=str(tmp_path / "2.0"), is_default=True)
    a.refresh_from_db()
    assert not a.is_default and b.is_default
    releases.set_default(a)
    b.refresh_from_db()
    assert a.is_default or CodeRelease.objects.get(pk=a.pk).is_default
    assert CodeRelease.objects.filter(is_default=True).count() == 1 and not CodeRelease.objects.get(pk=b.pk).is_default


def test_docker_releases_take_an_image_not_a_directory(settings):
    settings.INSTANCE_RUNNER = "docker"
    rel = releases.register_release("3.0", image="registry.example/unischedule/instance:3.0")
    assert rel.image_ref == "registry.example/unischedule/instance:3.0" and rel.code_dir == ""
    for bad in ("has space", "-rm", "UPPER/case:1", "a;b"):
        with pytest.raises(releases.ReleaseError, match="image"):
            releases.register_release("3.1", image=bad)
    assert releases.register_release("3.2").image_ref.endswith(":3.2")


# ---------------------------------------------------------------------------------------------------------- upgrade: success
def test_successful_upgrade_in_the_documented_order(sim, platform_admin):
    rel = release()
    rec = upgrade(sim, rel, platform_admin)
    assert rec.status == "succeeded" and rec.from_version == "0.1.0" and rec.to_version == "0.2.0" and rec.backup.kind == "pre_upgrade"
    inst = sim.w.inst
    inst.refresh_from_db()
    assert inst.code_version == "0.2.0" and inst.release == rel and env_version(inst) == ["CODE_VERSION=0.2.0"]
    # stopped BEFORE the backup (consistent dump), migrate ran with the NEW version, then started and checked
    assert [e[0] for e in sim.events] == ["stop", "manage", "start"] and sim.events[1][2] == "0.2.0"
    assert rec.backup.status == "succeeded" and rec.backup.note == "before upgrade to 0.2.0"
    assert "Healthy" in rec.log and rec.finished_at
    log = PlatformAuditLog.objects.get(action="instance.upgrade")
    assert log.actor == platform_admin and log.meta["to"] == "0.2.0" and log.target == sim.w.slug


def test_upgrade_keeps_other_values_of_the_env_file(sim):
    env = Path(sim.w.inst.instance_dir) / ".env"
    env.write_text("SECRET_KEY=keep-me\nCODE_VERSION=0.1.0\nDB_NAME=x\n")
    upgrade(sim, release())
    assert env.read_text() == "SECRET_KEY=keep-me\nCODE_VERSION=0.2.0\nDB_NAME=x\n" and env.stat().st_mode & 0o777 == 0o600


def test_a_suspended_university_is_upgraded_but_not_started(tmp_path, monkeypatch, settings):
    settings.UPGRADE_HEALTH_TIMEOUT = 0
    w = World(tmp_path, status="suspended", running=False)
    s = Sim(w)
    monkeypatch.setattr(runner, "stop", lambda i: s.events.append(("stop",)))
    monkeypatch.setattr(runner, "start", lambda i: s.events.append(("start",)))
    monkeypatch.setattr(runner, "run_manage", s.run_manage)
    rec = upgrade(s, release())
    assert rec.status == "succeeded" and [e[0] for e in s.events] == ["manage"] and "not started" in rec.log


# ---------------------------------------------------------------------------------------------------------- upgrade: failures
def test_failed_migration_rolls_the_database_and_the_version_back(sim):
    sim.migrate_rc = 1
    sim.on_migrate = lambda w: (w.sql("ALTER TABLE people ADD COLUMN half_migrated text"), w.sql("INSERT INTO people (name) VALUES ('junk')"))
    rec = upgrade(sim, release())
    assert rec.status == "rolled_back" and "rolled back automatically" in rec.error and "boom" in rec.error
    inst = sim.w.inst
    inst.refresh_from_db()
    assert inst.code_version == "0.1.0" and inst.release_id is None and env_version(inst) == ["CODE_VERSION=0.1.0"]
    assert sim.w.names() == ["Ali", "Vali", "Oʻktam"]                              # the half-applied migration is gone
    conn = sim.w.connect()
    with conn.cursor() as cur:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'people'")
        assert {r[0] for r in cur.fetchall()} == {"id", "name"}
    conn.close()
    assert [e[0] for e in sim.events] == ["stop", "manage", "stop", "start"]       # and the old version runs again
    assert PlatformAuditLog.objects.filter(action="instance.upgrade_rolled_back").exists() and not PlatformAuditLog.objects.filter(action="instance.upgrade").exists()


def test_a_version_that_never_becomes_healthy_is_rolled_back(sim):
    sim.healthy = False
    rec = upgrade(sim, release())
    assert rec.status == "rolled_back" and "did not become healthy" in rec.error and "Healthy again" in rec.log
    sim.w.inst.refresh_from_db()
    assert sim.w.inst.code_version == "0.1.0"


def test_the_health_check_demands_the_new_version(sim, monkeypatch):
    """A university that answers /health/ with the OLD version has not been upgraded, however healthy it looks."""
    monkeypatch.setattr(releases, "probe", lambda inst, timeout=2.0: {"database": "ok", "version": "0.1.0"})
    assert upgrade(sim, release()).status == "rolled_back"
    monkeypatch.setattr(releases, "probe", lambda inst, timeout=2.0: {"database": "ok" if inst.code_version == "0.1.0" else "down", "version": inst.code_version})
    assert upgrade(sim, release("0.3.0")).status == "rolled_back"


def test_a_failed_safety_backup_changes_nothing(sim, settings):
    settings.PG_DUMP_BIN = "/nonexistent/pg_dump"
    rec = upgrade(sim, release())
    assert rec.status == "failed" and "Nothing was changed" in rec.error
    inst = sim.w.inst
    inst.refresh_from_db()
    assert inst.code_version == "0.1.0" and inst.release_id is None
    assert [e[0] for e in sim.events] == ["stop", "start"]                          # it was only down for the attempt
    assert not any(e[0] == "manage" for e in sim.events)


def test_a_failed_rollback_is_reported_with_the_backup_to_use(sim, monkeypatch):
    sim.migrate_rc = 1
    monkeypatch.setattr(backups, "restore_database", lambda *a, **k: (_ for _ in ()).throw(backups.BackupError("disk full")))
    rec = upgrade(sim, release())
    assert rec.status == "failed" and "rollback failed" in rec.error and f"#{rec.backup_id}" in rec.error
    assert PlatformAuditLog.objects.filter(action="instance.rollback_failed").exists()
    assert not UpgradeRecord.objects.filter(status="running").exists()               # never a record that blocks the university forever


def test_preconditions(sim, tmp_path):
    inst = sim.w.inst
    rel = release()
    with pytest.raises(releases.ReleaseError, match="already runs"):
        releases.start_upgrade(inst, release("0.1.0"))
    first = releases.start_upgrade(inst, rel)
    with pytest.raises(releases.ReleaseError, match="already running"):
        releases.start_upgrade(inst, release("0.3.0"))                               # one operation per university
    with pytest.raises(backups.OperationInProgress, match="already running"):
        backups.start_backup(sim.w.uni)                                              # ...and no backup during an upgrade
    releases._finish(first, "failed")
    sim.w.uni.status = "failed"
    sim.w.uni.save()
    with pytest.raises(releases.ReleaseError, match="Only active or suspended"):
        releases.start_upgrade(inst, release("0.4.0"))


# ---------------------------------------------------------------------------------------------------------- manual rollback
def test_manual_rollback_returns_to_the_state_before_the_upgrade(sim, platform_admin):
    up = upgrade(sim, release(), platform_admin)
    sim.w.sql("INSERT INTO people (name) VALUES ('entered after the upgrade')")
    inst = sim.w.inst
    inst.refresh_from_db()
    assert releases.latest_rollbackable(inst).pk == up.pk
    sim.events.clear()
    rb = releases.start_rollback(inst, up, user=platform_admin)
    rb = releases.execute_rollback(rb, up)
    assert rb.status == "succeeded" and rb.kind == "rollback" and rb.to_version == "0.1.0"
    inst.refresh_from_db()
    assert inst.code_version == "0.1.0" and inst.release_id is None and env_version(inst) == ["CODE_VERSION=0.1.0"]
    assert sim.w.names() == ["Ali", "Vali", "Oʻktam"]
    assert rb.backup.kind == "safety" and "before rolling back" in rb.backup.note        # what was lost is recoverable
    assert PlatformAuditLog.objects.filter(action="instance.rollback").exists()
    assert releases.latest_rollbackable(inst) is None                                  # one step back, not an endless chain
    backups.restore_backup(rb.backup)
    assert sim.w.names()[-1] == "entered after the upgrade"


def test_rollback_is_only_possible_for_the_latest_intact_upgrade(sim):
    up = upgrade(sim, release())
    inst = sim.w.inst
    inst.refresh_from_db()
    Path(up.backup.db_file).write_bytes(b"tampered")
    assert releases.latest_rollbackable(inst) is None
    with pytest.raises(releases.ReleaseError, match="latest successful upgrade"):
        releases.start_rollback(inst, up)
    inst.code_version = "9.9.9"                                                         # runs something else than the upgrade installed
    assert releases.latest_rollbackable(inst) is None


def test_the_second_upgrade_makes_the_first_unrollbackable(sim):
    first = upgrade(sim, release("0.2.0"))
    second = upgrade(sim, release("0.3.0"))
    assert second.status == "succeeded"
    inst = sim.w.inst
    inst.refresh_from_db()
    assert releases.latest_rollbackable(inst).pk == second.pk
    with pytest.raises(releases.ReleaseError):
        releases.start_rollback(inst, first)
    assert env_version(inst) == ["CODE_VERSION=0.3.0"]
    assert BackupRecord.objects.filter(kind="pre_upgrade").count() == 2


# ---------------------------------------------------------------------------------------------------------- the real thing
def test_real_instance_upgrade_failed_upgrade_and_rollback(settings, tmp_path):
    """A REAL provisioned university (own database, web process, Celery worker) through: upgrade -> failing upgrade (automatic rollback) -> manual rollback."""
    import shutil

    from .helpers import provision

    settings.UPGRADE_HEALTH_TIMEOUT = 60
    uni, job = provision()
    assert job.status == "succeeded", job.last_error
    inst = uni.instance
    assert releases.probe(inst)["version"] == "0.1.0"
    rels = tmp_path / "releases"
    settings.RELEASES_ROOT = rels
    ignore = shutil.ignore_patterns("__pycache__", "tests", "media", ".env*", "*.pyc", ".pytest_cache")
    for version in ("0.2.0", "0.3.0"):
        shutil.copytree(settings.INSTANCE_TEMPLATE_DIR, rels / version, ignore=ignore)
    broken = rels / "0.3.0" / "manage.py"
    broken.write_text(broken.read_text().replace("def main():", "def main():\n    import sys\n    if 'migrate' in sys.argv:\n        sys.stderr.write('simulated migration failure\\n')\n        sys.exit(1)", 1))
    good = releases.register_release("0.2.0", code_dir=str(rels / "0.2.0"))
    bad = releases.register_release("0.3.0", code_dir=str(rels / "0.3.0"))

    def tables():
        from apps.provisioning import db

        with db.admin_cursor(inst.db_name) as cur:
            cur.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")
            return cur.fetchone()[0]

    before = tables()
    rec = releases.execute_upgrade(releases.start_upgrade(inst, good), good)
    assert rec.status == "succeeded", rec.log
    inst.refresh_from_db()
    body = releases.probe(inst)
    assert body["version"] == "0.2.0" and body["database"] == "ok" and runner.worker_alive(inst) and tables() == before
    assert Path(rec.backup.db_file).read_bytes()[:5] == b"PGDMP"

    rec = releases.execute_upgrade(releases.start_upgrade(inst, bad), bad)
    assert rec.status == "rolled_back" and "simulated migration failure" in rec.error, rec.log
    inst.refresh_from_db()
    assert inst.code_version == "0.2.0" and releases.probe(inst)["version"] == "0.2.0" and runner.worker_alive(inst) and tables() == before

    first = UpgradeRecord.objects.get(to_version="0.2.0", kind="upgrade")
    rb = releases.execute_rollback(releases.start_rollback(inst, first), first)
    assert rb.status == "succeeded", rb.log
    inst.refresh_from_db()
    assert inst.code_version == "0.1.0" and inst.release_id is None and releases.probe(inst)["version"] == "0.1.0" and tables() == before


# ---------------------------------------------------------------------------------------------------------- pages
def test_pages_require_a_platform_admin(sim, client):
    rel = release()
    for method, url in (("get", "/releases/"), ("post", "/releases/new/"), ("post", f"/releases/{rel.pk}/default/"),
                        ("get", f"/universities/{sim.w.slug}/versions/"), ("post", f"/universities/{sim.w.slug}/versions/upgrade/"),
                        ("post", f"/universities/{sim.w.slug}/versions/1/rollback/")):
        r = getattr(client, method)(url, {"release": rel.pk})
        assert r.status_code == 302 and "/login/" in r["Location"], url
    assert not UpgradeRecord.objects.exists()


def test_register_and_default_through_the_page(admin_client, settings, tmp_path):
    settings.RELEASES_ROOT = tmp_path
    (tmp_path / "1.0").mkdir()
    (tmp_path / "1.0" / "manage.py").write_text("")
    r = admin_client.post("/releases/new/", {"version": "1.0", "code_dir": str(tmp_path / "1.0"), "notes": "hello", "is_default": "on"}, follow=True)
    assert "Release 1.0 registered" in r.content.decode() and CodeRelease.objects.get().is_default
    assert "hello" in admin_client.get("/releases/").content.decode()
    r = admin_client.post("/releases/new/", {"version": "1.0", "code_dir": str(tmp_path / "1.0")}, follow=True)
    assert "already exists" in r.content.decode() and CodeRelease.objects.count() == 1
    r = admin_client.post("/releases/new/", {"version": "2.0", "code_dir": "/etc"}, follow=True)
    assert "inside the releases folder" in r.content.decode()
    assert admin_client.get("/releases/new/").status_code == 405
    assert admin_client.post("/releases/999/default/").status_code == 404


def test_upgrade_and_rollback_through_the_pages(sim, admin_client):
    rel = release()
    url = f"/universities/{sim.w.slug}/versions/"
    body = admin_client.get(url).content.decode()
    assert "0.1.0" in body and "0.2.0" in body and "No upgrades yet" in body
    r = admin_client.post(url + "upgrade/", {"release": rel.pk}, follow=True)
    assert "Upgraded to 0.2.0" in r.content.decode()
    inst = sim.w.inst
    inst.refresh_from_db()
    assert inst.code_version == "0.2.0"
    body = admin_client.get(url).content.decode()
    assert "Roll back to 0.1.0" in body and "Upgrade 0.1.0 → 0.2.0" in body and "Safety backup" in body        # the log is on the page
    up = UpgradeRecord.objects.get()
    sim.w.sql("INSERT INTO people (name) VALUES ('later')")
    for confirm in ("", "nope"):                                                                                # typed confirmation
        r = admin_client.post(url + f"{up.pk}/rollback/", {"confirm": confirm}, follow=True)
        assert "type the university slug" in r.content.decode()
    assert sim.w.names()[-1] == "later"
    r = admin_client.post(url + f"{up.pk}/rollback/", {"confirm": sim.w.slug}, follow=True)
    assert "Rolled back to 0.1.0" in r.content.decode() and sim.w.names() == ["Ali", "Vali", "Oʻktam"]
    inst.refresh_from_db()
    assert inst.code_version == "0.1.0"


def test_failed_upgrades_explain_themselves_on_the_page(sim, admin_client):
    sim.migrate_rc = 1
    rel = release()
    r = admin_client.post(f"/universities/{sim.w.slug}/versions/upgrade/", {"release": rel.pk}, follow=True)
    body = r.content.decode()
    assert "rolled back automatically" in body and "boom" in body
    assert "Failed - rolled back automatically" in admin_client.get(f"/universities/{sim.w.slug}/versions/").content.decode()


def test_upgrade_page_edge_cases(sim, admin_client, tmp_path):
    url = f"/universities/{sim.w.slug}/versions/"
    assert "Choose a version" in admin_client.post(url + "upgrade/", {}, follow=True).content.decode()
    assert "Choose a version" in admin_client.post(url + "upgrade/", {"release": "abc"}, follow=True).content.decode()
    assert "Choose a version" in admin_client.post(url + "upgrade/", {"release": 12345}, follow=True).content.decode()
    assert "No other release is registered" in admin_client.get(url).content.decode()
    assert admin_client.get("/universities/nope/versions/").status_code == 404
    other = World(tmp_path)                                                                                    # another university's upgrade id
    up_other = UpgradeRecord.objects.create(instance=other.inst, from_version="0.1.0", to_version="0.2.0", status="succeeded")
    assert admin_client.post(url + f"{up_other.pk}/rollback/", {"confirm": sim.w.slug}).status_code == 404
    assert admin_client.get(url + "upgrade/").status_code == 405


def test_the_page_refreshes_while_an_upgrade_runs(sim, admin_client):
    UpgradeRecord.objects.create(instance=sim.w.inst, from_version="0.1.0", to_version="0.2.0", status="running")
    body = admin_client.get(f"/universities/{sim.w.slug}/versions/").content.decode()
    assert "refreshes by itself" in body and 'http-equiv="refresh"' in body
