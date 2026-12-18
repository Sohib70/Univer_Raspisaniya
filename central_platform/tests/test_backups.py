"""Backup / restore with REAL pg_dump / pg_restore against REAL per-university databases (roles + databases are created by the
same ``apps.provisioning.db`` helpers provisioning uses; no application process is needed). Everything is named ``uni_pt_bk_*`` so the
sweeper removes leftovers of a crashed run."""
import tarfile
import uuid
from datetime import timedelta
from pathlib import Path

import psycopg2
import pytest
from django.conf import settings
from django.utils import timezone

from apps.audit.models import PlatformAuditLog
from apps.backups import services, tasks
from apps.backups.models import BackupRecord
from apps.instance_manager import runner
from apps.instance_manager.models import InstanceRegistry
from apps.provisioning import db
from apps.universities.models import UniversityRegistry

pytestmark = [pytest.mark.django_db(transaction=True), pytest.mark.usefixtures("e2e_cleanup")]
HOST, PORT = settings.PROVISIONING_DB_ADMIN["host"], settings.PROVISIONING_DB_ADMIN["port"]


class World:
    """One university with a real database + media folder."""

    def __init__(self, tmp_path, status="active", running=True):
        tag = uuid.uuid4().hex[:8]
        self.slug, self.name, self.password = f"pt-bk-{tag}", f"uni_pt_bk_{tag}", f"Pw-{uuid.uuid4().hex}"
        db.ensure_role(self.name, self.password)
        db.ensure_database(self.name, self.name)
        self.uni = UniversityRegistry.objects.create(
            full_name=self.slug, short_name=self.slug[:20], code=self.slug, slug=self.slug, university_type="state", region="r", city="c",
            address="a", phone="1", email="a@b.uz", admin_full_name="A B", admin_email="a@b.uz", admin_phone="1", status=status)
        self.inst = InstanceRegistry(university=self.uni, subdomain=f"{self.slug}.test", db_name=self.name, db_user=self.name,
                                     port=19000 + int(tag[:3], 16) % 390, instance_dir=str(tmp_path / self.slug), code_version="0.1.0",
                                     state="running" if running else "stopped")
        self.inst.set_db_password(self.password)
        self.inst.save()
        (Path(self.inst.instance_dir) / "media" / "logos").mkdir(parents=True)
        (Path(self.inst.instance_dir) / "media" / "logos" / "a.txt").write_text("original logo")
        self.sql("CREATE TABLE people (id serial PRIMARY KEY, name text)")
        self.sql("INSERT INTO people (name) VALUES ('Ali'), ('Vali'), ('Oʻktam')")

    def connect(self):
        return psycopg2.connect(host=HOST, port=PORT, dbname=self.name, user=self.name, password=self.password, connect_timeout=10)

    def sql(self, statement):
        conn = self.connect()
        try:
            with conn, conn.cursor() as cur:
                cur.execute(statement)
        finally:
            conn.close()

    def names(self):
        conn = self.connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT name FROM people ORDER BY id")
                return [r[0] for r in cur.fetchall()]
        finally:
            conn.close()

    @property
    def media_file(self):
        return Path(self.inst.instance_dir) / "media" / "logos" / "a.txt"


@pytest.fixture
def calls(monkeypatch):
    log = []
    monkeypatch.setattr(runner, "stop", lambda inst: log.append("stop"))
    monkeypatch.setattr(runner, "start", lambda inst: log.append("start"))
    return log


@pytest.fixture
def w(tmp_path):
    return World(tmp_path)


# ---------------------------------------------------------------------------------------------------------- create
def test_backup_is_a_real_dump_with_checksums_and_private_files(w, platform_admin):
    rec = services.create_backup(w.uni, user=platform_admin, note="before exams")
    assert rec.status == "succeeded" and rec.kind == "manual" and rec.size_bytes > 0 and rec.code_version == "0.1.0"
    db_file, media_file = Path(rec.db_file), Path(rec.media_file)
    assert db_file.read_bytes()[:5] == b"PGDMP" and db_file.stat().st_mode & 0o777 == 0o600 and media_file.stat().st_mode & 0o777 == 0o600
    assert len(rec.db_sha256) == 64 and rec.db_sha256 == services.sha256_of(db_file)
    with tarfile.open(media_file) as tar:
        assert "media/logos/a.txt" in tar.getnames()
    log = PlatformAuditLog.objects.get(action="backup.create")
    assert log.actor == platform_admin and log.target == w.slug and "password" not in str(log.meta).lower()
    services.verify(rec)


def test_a_failed_backup_leaves_no_files_and_says_why(w, settings):
    settings.PG_DUMP_BIN = "/nonexistent/pg_dump"
    with pytest.raises(services.BackupError, match="not installed"):
        services.create_backup(w.uni)
    rec = BackupRecord.objects.get()
    assert rec.status == "failed" and rec.error and not list(services.backup_dir(w.inst).iterdir())
    assert PlatformAuditLog.objects.filter(action="backup.failed").exists()


def test_a_wrong_password_never_leaks_into_the_error(w):
    w.inst.set_db_password("definitely-wrong-password")
    w.inst.save()
    with pytest.raises(services.BackupError) as e:
        services.create_backup(w.uni)
    assert "definitely-wrong-password" not in str(e.value) and "definitely-wrong-password" not in BackupRecord.objects.get().error


def test_university_without_an_instance_cannot_be_backed_up(w):
    InstanceRegistry.objects.filter(pk=w.inst.pk).delete()
    w.uni.refresh_from_db()
    with pytest.raises(services.BackupError, match="no instance"):
        services.create_backup(w.uni)


def test_only_one_operation_per_university_at_a_time(w):
    BackupRecord.objects.create(university=w.uni, status="running")
    with pytest.raises(services.OperationInProgress, match="already running"):
        services.start_backup(w.uni)
    BackupRecord.objects.update(created_at=timezone.now() - timedelta(minutes=settings.BACKUP_STALE_MINUTES + 5))
    assert services.start_backup(w.uni).status == "running"           # a crashed run does not block forever


def test_backup_of_one_university_contains_nothing_of_another(tmp_path):
    a, b = World(tmp_path), World(tmp_path)
    b.sql("CREATE TABLE secrets_of_b (v text)")
    b.sql("INSERT INTO secrets_of_b VALUES ('only-b')")
    rec = services.create_backup(a.uni)
    assert b"secrets_of_b" not in Path(rec.db_file).read_bytes() and b"only-b" not in Path(rec.db_file).read_bytes()
    # the technical credential of A cannot even connect to B's database
    with pytest.raises(psycopg2.OperationalError):
        psycopg2.connect(host=HOST, port=PORT, dbname=b.name, user=a.name, password=a.password, connect_timeout=5)


# ---------------------------------------------------------------------------------------------------------- restore
def test_restore_round_trip_brings_back_database_and_media(w, calls, platform_admin):
    rec = services.create_backup(w.uni, user=platform_admin)
    w.sql("DELETE FROM people WHERE name = 'Ali'")
    w.sql("INSERT INTO people (name) VALUES ('Newcomer')")
    w.media_file.write_text("vandalised")
    (w.media_file.parent / "extra.txt").write_text("not in the backup")
    assert w.names() == ["Vali", "Oʻktam", "Newcomer"]

    safety = services.restore_backup(rec, user=platform_admin)

    assert w.names() == ["Ali", "Vali", "Oʻktam"]
    assert w.media_file.read_text() == "original logo" and not (w.media_file.parent / "extra.txt").exists()
    assert calls == ["stop", "start"]                                       # the university was down only while it was replaced
    assert safety.kind == "safety" and safety.status == "succeeded"
    rec.refresh_from_db()
    assert rec.restored_at is not None
    assert not BackupRecord.objects.filter(status="running").exists()      # the guard record is gone: new operations are allowed
    assert PlatformAuditLog.objects.filter(action="backup.restore", target=w.slug).exists()
    # ...and the state before the restore is itself recoverable
    services.restore_backup(safety, user=platform_admin)
    assert w.names() == ["Vali", "Oʻktam", "Newcomer"] and w.media_file.read_text() == "vandalised"


def test_restore_does_not_restart_a_university_that_was_stopped(tmp_path, calls):
    w = World(tmp_path, status="suspended", running=False)
    rec = services.create_backup(w.uni)
    services.restore_backup(rec)
    assert calls == []


def test_a_corrupted_backup_is_refused_before_anything_is_touched(w, calls):
    rec = services.create_backup(w.uni)
    path = Path(rec.db_file)
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    path.write_bytes(bytes(data))
    w.sql("INSERT INTO people (name) VALUES ('after')")
    with pytest.raises(services.BackupError, match="corrupted"):
        services.restore_backup(rec)
    assert w.names()[-1] == "after" and calls == []
    assert BackupRecord.objects.filter(kind="safety").count() == 0        # not even a safety backup: nothing happens


def test_a_missing_file_and_a_failed_backup_cannot_be_restored(w):
    rec = services.create_backup(w.uni)
    Path(rec.media_file).unlink()
    with pytest.raises(services.BackupError, match="missing"):
        services.restore_backup(rec)
    failed = BackupRecord.objects.create(university=w.uni, status="failed")
    with pytest.raises(services.BackupError, match="successful"):
        services.restore_backup(failed)


def test_paths_outside_the_backup_folder_are_never_used(w, tmp_path):
    rec = services.create_backup(w.uni)
    outside = tmp_path / "elsewhere.dump"
    outside.write_bytes(Path(rec.db_file).read_bytes())
    rec.db_file, rec.db_sha256 = str(outside), services.sha256_of(outside)       # a tampered row pointing outside
    rec.save()
    with pytest.raises(services.BackupError, match="missing"):
        services.verify(rec)
    with pytest.raises(services.BackupError):
        services.file_for_download(rec, "db")
    services.delete_backup(rec)
    assert outside.exists()                                                       # deleting the record must not delete foreign files


def test_a_restore_that_fails_changes_nothing_and_restarts_the_university(w, calls):
    rec = services.create_backup(w.uni)
    w.sql("INSERT INTO people (name) VALUES ('after')")
    w.media_file.write_text("current media")
    # a dump that passes the checksum (it is what was recorded) but that pg_restore cannot read
    Path(rec.db_file).write_bytes(b"not a dump at all")
    rec.db_sha256 = services.sha256_of(rec.db_file)
    rec.save()
    with pytest.raises(services.BackupError, match="Restore failed"):
        services.restore_backup(rec)
    assert w.names() == ["Ali", "Vali", "Oʻktam", "after"]                      # the live database was never touched
    assert w.media_file.read_text() == "current media"                           # media are only replaced after the database
    assert calls == ["stop", "start"]
    assert PlatformAuditLog.objects.filter(action="backup.restore_failed").exists()
    assert not BackupRecord.objects.filter(status="running").exists()           # the slot is free again
    guard = BackupRecord.objects.get(status="failed")
    assert "restoring backup" in guard.note and guard.error
    with db.admin_cursor() as cur:                                                # no scratch database is left behind
        cur.execute("SELECT datname FROM pg_database WHERE datname LIKE %s", (f"{w.name}%",))
        assert [r[0] for r in cur.fetchall()] == [w.name]


def test_restore_replaces_the_whole_schema_not_just_the_tables_of_the_backup(w, calls):
    """A newer version added a table after the backup. Restoring must not leave it behind: the next ``migrate`` would fail on it."""
    rec = services.create_backup(w.uni)
    w.sql("CREATE TABLE added_by_a_later_migration (id int)")
    w.sql("ALTER TABLE people ADD COLUMN nickname text")
    services.restore_backup(rec)
    conn = w.connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'")
            assert {r[0] for r in cur.fetchall()} == {"people"}
            cur.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'people'")
            assert {r[0] for r in cur.fetchall()} == {"id", "name"}
    finally:
        conn.close()
    assert w.names() == ["Ali", "Vali", "Oʻktam"]
    # the university role is still the owner and can keep working (default privileges of the new database are right)
    w.sql("INSERT INTO people (name) VALUES ('after restore')")
    assert w.names()[-1] == "after restore"


def test_a_stranger_cannot_connect_to_the_restored_database(w, tmp_path, calls):
    other = World(tmp_path)
    services.restore_backup(services.create_backup(w.uni))
    with pytest.raises(psycopg2.OperationalError):
        psycopg2.connect(host=HOST, port=PORT, dbname=w.name, user=other.name, password=other.password, connect_timeout=5)


def test_a_hostile_media_archive_cannot_write_outside_or_destroy_current_media(w, tmp_path):
    evil = tmp_path / "evil.tar.gz"
    with tarfile.open(evil, "w:gz") as tar:
        data = tmp_path / "payload"
        data.write_text("pwned")
        tar.add(data, arcname="../../pwned.txt")
    with pytest.raises(Exception):
        services.restore_media(w.inst, evil)
    assert not (tmp_path / "pwned.txt").exists() and not (tmp_path.parent / "pwned.txt").exists()
    assert w.media_file.read_text() == "original logo"                          # extraction failed before the folder was emptied


def test_restore_is_only_for_active_or_suspended_universities(tmp_path):
    w = World(tmp_path, status="failed")
    rec = BackupRecord.objects.create(university=w.uni, status="succeeded")
    with pytest.raises(services.BackupError, match="active or suspended"):
        services.restore_backup(rec)


# ---------------------------------------------------------------------------------------------------------- delete / retention / scheduled
def test_delete_removes_the_files_and_the_row(w, platform_admin):
    rec = services.create_backup(w.uni)
    files = [Path(rec.db_file), Path(rec.media_file)]
    services.delete_backup(rec, user=platform_admin)
    assert not any(f.exists() for f in files) and not BackupRecord.objects.filter(pk=rec.pk).exists()
    assert PlatformAuditLog.objects.filter(action="backup.delete").exists()


def test_retention_keeps_the_newest_and_never_touches_manual_backups(w, settings):
    settings.BACKUP_RETENTION_DAYS, settings.BACKUP_KEEP_LAST = 7, 2
    old = timezone.now() - timedelta(days=30)
    made = [services.create_backup(w.uni, kind="scheduled") for _ in range(4)]
    manual = services.create_backup(w.uni, kind="manual")
    BackupRecord.objects.filter(pk__in=[r.pk for r in made] + [manual.pk]).update(created_at=old)
    # the order by created_at is now ambiguous: give them distinct ages
    for i, r in enumerate(made):
        BackupRecord.objects.filter(pk=r.pk).update(created_at=old - timedelta(days=i))
    assert services.prune(w.uni) == 2
    left = set(BackupRecord.objects.values_list("pk", flat=True))
    assert left == {made[0].pk, made[1].pk, manual.pk}
    assert Path(manual.db_file).exists() and not Path(made[3].db_file).exists()


def test_retention_ignores_recent_backups(w, settings):
    settings.BACKUP_RETENTION_DAYS, settings.BACKUP_KEEP_LAST = 7, 0
    services.create_backup(w.uni, kind="scheduled")
    assert services.prune(w.uni) == 0


def test_nightly_task_backs_up_every_active_university_and_survives_a_failure(tmp_path, monkeypatch):
    a, b, suspended = World(tmp_path), World(tmp_path), World(tmp_path, status="suspended", running=False)
    b.inst.set_db_password("wrong")
    b.inst.save()
    assert tasks.scheduled_all() == 1
    assert BackupRecord.objects.filter(university=a.uni, kind="scheduled", status="succeeded").count() == 1
    assert BackupRecord.objects.filter(university=b.uni, status="failed").count() == 1
    assert not BackupRecord.objects.filter(university=suspended.uni).exists()


# ---------------------------------------------------------------------------------------------------------- pages
def page(w, tail=""):
    return f"/universities/{w.slug}/backups/{tail}"


def test_pages_require_a_platform_admin(w, client):
    rec = services.create_backup(w.uni)
    for method, url in (("get", page(w)), ("post", page(w, "create/")), ("post", page(w, f"{rec.pk}/restore/")),
                        ("post", page(w, f"{rec.pk}/delete/")), ("get", page(w, f"{rec.pk}/download/db/"))):
        r = getattr(client, method)(url)
        assert r.status_code == 302 and "/login/" in r["Location"], url
    assert BackupRecord.objects.filter(pk=rec.pk).exists()


def test_create_a_backup_from_the_page_and_download_both_parts(w, admin_client):
    r = admin_client.post(page(w, "create/"), {"note": "from the UI"}, follow=True)
    assert "Backup finished" in r.content.decode()
    rec = BackupRecord.objects.get()
    assert rec.status == "succeeded" and rec.note == "from the UI" and rec.created_by.username == "root"
    body = admin_client.get(page(w)).content.decode()
    assert "from the UI" in body and "Restore backup" in body and w.slug in body
    d = admin_client.get(page(w, f"{rec.pk}/download/db/"))
    assert d.status_code == 200 and b"".join(d.streaming_content)[:5] == b"PGDMP"
    assert d["Content-Disposition"].startswith("attachment") and d["X-Content-Type-Options"] == "nosniff" and "no-store" in d["Cache-Control"]
    m = admin_client.get(page(w, f"{rec.pk}/download/media/"))
    assert m.status_code == 200 and b"".join(m.streaming_content)[:2] == b"\x1f\x8b"
    assert PlatformAuditLog.objects.filter(action="backup.download").count() == 2
    assert admin_client.get(page(w, f"{rec.pk}/download/etc-passwd/"), follow=True).redirect_chain      # unknown part: refused politely
    assert admin_client.get(page(w, "create/")).status_code == 405


def test_a_second_backup_is_refused_while_one_is_running(w, admin_client):
    BackupRecord.objects.create(university=w.uni, status="running")
    r = admin_client.post(page(w, "create/"), follow=True)
    assert "already running" in r.content.decode() and BackupRecord.objects.count() == 1
    assert "refreshes by itself" in admin_client.get(page(w)).content.decode()


def test_a_failed_backup_shows_its_reason(w, admin_client, settings):
    settings.PG_DUMP_BIN = "/nonexistent/pg_dump"
    r = admin_client.post(page(w, "create/"), follow=True)
    assert "Backup failed" in r.content.decode() and "not installed" in r.content.decode()


def test_restore_needs_the_typed_confirmation(w, admin_client, calls):
    rec = services.create_backup(w.uni)
    w.sql("DELETE FROM people")
    for confirm in ("", "wrong-slug", w.slug.upper()):
        r = admin_client.post(page(w, f"{rec.pk}/restore/"), {"confirm": confirm}, follow=True)
        assert "type the university slug" in r.content.decode()
    assert w.names() == [] and calls == []
    r = admin_client.post(page(w, f"{rec.pk}/restore/"), {"confirm": w.slug}, follow=True)
    assert "restored" in r.content.decode()
    assert w.names() == ["Ali", "Vali", "Oʻktam"] and calls == ["stop", "start"]
    assert PlatformAuditLog.objects.filter(action="backup.restore_requested").exists()


def test_a_corrupt_backup_restore_reports_the_reason_on_the_page(w, admin_client, calls):
    rec = services.create_backup(w.uni)
    Path(rec.db_file).write_bytes(b"garbage")
    r = admin_client.post(page(w, f"{rec.pk}/restore/"), {"confirm": w.slug}, follow=True)
    assert "corrupted" in r.content.decode() and calls == []


def test_restore_is_refused_for_failed_backups_and_foreign_ids(w, tmp_path, admin_client):
    failed = BackupRecord.objects.create(university=w.uni, status="failed")
    assert "Only a successful backup" in admin_client.post(page(w, f"{failed.pk}/restore/"), {"confirm": w.slug}, follow=True).content.decode()
    other = World(tmp_path)
    foreign = services.create_backup(other.uni)
    # backup #N of ANOTHER university through this university's URL: 404, never a cross-university restore
    assert admin_client.post(page(w, f"{foreign.pk}/restore/"), {"confirm": w.slug}).status_code == 404
    assert admin_client.get(page(w, f"{foreign.pk}/download/db/")).status_code == 404
    assert admin_client.post(page(w, f"{foreign.pk}/delete/")).status_code == 404
    assert BackupRecord.objects.filter(pk=foreign.pk).exists()


def test_delete_from_the_page(w, admin_client):
    rec = services.create_backup(w.uni)
    r = admin_client.post(page(w, f"{rec.pk}/delete/"), follow=True)
    assert "Backup deleted" in r.content.decode() and not BackupRecord.objects.exists()
    running = BackupRecord.objects.create(university=w.uni, status="running")
    assert "cannot be deleted" in admin_client.post(page(w, f"{running.pk}/delete/"), follow=True).content.decode()
    assert BackupRecord.objects.filter(pk=running.pk).exists()


def test_university_detail_shows_the_last_backup(w, admin_client):
    assert "No successful backup yet" in admin_client.get(f"/universities/{w.slug}/").content.decode()
    services.create_backup(w.uni)
    assert "Last successful backup" in admin_client.get(f"/universities/{w.slug}/").content.decode()


def test_unknown_university_is_404(admin_client):
    assert admin_client.get("/universities/nope/backups/").status_code == 404
