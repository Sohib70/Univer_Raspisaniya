"""Code releases and upgrades of ONE university at a time.

A ``CodeRelease`` is a tested version of the university application (a directory with ``manage.py`` for the process runner, an image for the docker
runner). Every university runs from exactly one release and is upgraded **individually** - one university's upgrade can never take another down.

Upgrade, in this order (the university is stopped before anything is copied, so the safety backup is consistent and an automatic rollback
loses nothing):

1. reserve the slot (one operation per university)      2. stop the university      3. **pre-upgrade backup** (database + media, checksummed)
4. switch the release and the instance's ``CODE_VERSION``  5. ``migrate``  6. start it again (if it was running) and wait until the NEW version
answers ``/health/`` with a working database and a live worker.

Anything failing in steps 3-6 → automatic rollback: restore the pre-upgrade database dump, switch back to the previous release, start it again.
A failure in step 3 changes nothing at all. Every step is written to the ``UpgradeRecord`` log the platform admin can read.
"""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.request
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.audit.services import record
from apps.backups import services as backups
from apps.backups.models import BackupRecord
from apps.universities.models import UniversityRegistry

from . import runner
from .models import CodeRelease, InstanceRegistry, UpgradeRecord
from django.utils.translation import gettext as _

log = logging.getLogger(__name__)
VERSION_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z._+-]{0,29}$")
IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9._/:@-]{0,199}$")


class ReleaseError(Exception):
    """Message safe to show to the platform admin."""


# ------------------------------------------------------------------------------------------------ releases
def _allowed_roots():
    return [Path(settings.RELEASES_ROOT).resolve(), Path(settings.INSTANCE_TEMPLATE_DIR).resolve()]


def _check_code_dir(code_dir):
    p = Path(code_dir)
    if not p.is_absolute():
        raise ReleaseError(_("The code directory must be an absolute path."))
    real = p.resolve()
    if not any(root == real or root in real.parents for root in _allowed_roots()):
        raise ReleaseError(_("The code directory must be inside the releases folder (%(folder)s).") % {"folder": settings.RELEASES_ROOT})
    if not (real / "manage.py").is_file():
        raise ReleaseError(_("The code directory has no manage.py."))
    return str(real)


@transaction.atomic
def register_release(version, *, code_dir="", image="", notes="", is_default=False, user=None, request=None):
    version = (version or "").strip()
    if not VERSION_RE.match(version):
        raise ReleaseError(_("The version may contain letters, digits and . _ + - only (max 30 characters), e.g. 1.4.0."))
    if CodeRelease.objects.filter(version__iexact=version).exists():
        raise ReleaseError(_("Version %(version)s already exists.") % {"version": version})
    code_dir, image = (code_dir or "").strip(), (image or "").strip()
    if settings.INSTANCE_RUNNER == "docker":
        if image and not IMAGE_RE.match(image):
            raise ReleaseError(_("That is not a valid image reference."))
        code_dir = ""
    else:
        if not code_dir:
            raise ReleaseError(_("Give the directory the release lives in."))
        code_dir, image = _check_code_dir(code_dir), ""
    if is_default:
        CodeRelease.objects.filter(is_default=True).update(is_default=False)
    rel = CodeRelease.objects.create(version=version, code_dir=code_dir, image=image, notes=notes.strip()[:2000], is_default=is_default, created_by=user)
    record("release.create", actor=user, request=request, target=version, default=is_default)
    return rel


@transaction.atomic
def set_default(release, *, user=None, request=None):
    CodeRelease.objects.exclude(pk=release.pk).filter(is_default=True).update(is_default=False)
    release.is_default = True
    release.save(update_fields=["is_default"])
    record("release.default", actor=user, request=request, target=release.version)


# ------------------------------------------------------------------------------------------------ helpers
def _log(rec, line):
    rec.append_log(f"{timezone.localtime():%H:%M:%S} {line}")
    rec.save(update_fields=["log"])


def write_env_value(inst, key, value):
    """Change ONE value of the instance's .env (everything else, e.g. the SECRET_KEY, stays untouched)."""
    from apps.provisioning.services import dotenv_value

    path = Path(inst.instance_dir) / ".env"
    lines = path.read_text().splitlines() if path.exists() else []
    new, done = [], False
    for line in lines:
        if line.startswith(f"{key}="):
            new.append(f"{key}={dotenv_value(value)}")
            done = True
        else:
            new.append(line)
    if not done:
        new.append(f"{key}={dotenv_value(value)}")
    path.write_text("\n".join(new) + "\n")
    path.chmod(0o600)


def _assign(inst, release, version):
    inst.release, inst.code_version = release, version
    inst.save(update_fields=["release", "code_version"])
    write_env_value(inst, "CODE_VERSION", version)


def probe(inst, timeout=2.0):
    """``/health/`` of the instance as a dict, or None."""
    req = urllib.request.Request(f"{runner.base_url(inst)}/health/", headers={"Host": inst.subdomain})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r) if r.status == 200 else None
    except Exception:  # noqa: BLE001
        return None


def wait_healthy(inst, version, timeout=None):
    """True once the instance answers with the expected version, a working database and a live worker."""
    deadline = time.monotonic() + (settings.UPGRADE_HEALTH_TIMEOUT if timeout is None else timeout)
    while True:
        body = probe(inst)
        if body and body.get("database") == "ok" and str(body.get("version")) == version and runner.worker_alive(inst):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.5)


def _migrate(inst):
    proc = runner.run_manage(inst, "migrate", "--noinput", timeout=1800)
    if proc.returncode != 0:
        raise ReleaseError(_("migrate failed: %(output)s") % {"output": (proc.stderr or proc.stdout)[-800:].strip()})


# ------------------------------------------------------------------------------------------------ upgrade
def start_upgrade(instance, release, *, user=None, kind="upgrade", to_version=None):
    """Reserve the slot and return the RUNNING ``UpgradeRecord`` (nothing else happens yet)."""
    uni = instance.university
    if uni.status not in (UniversityRegistry.Status.ACTIVE, UniversityRegistry.Status.SUSPENDED):
        raise ReleaseError(_("Only active or suspended universities can be upgraded."))
    target = to_version or release.version
    if target == instance.code_version:
        raise ReleaseError(_("%(short_name)s already runs version %(target)s.") % {"short_name": uni.short_name, "target": target})
    with transaction.atomic():
        UniversityRegistry.objects.select_for_update().get(pk=uni.pk)
        busy = backups.operation_in_progress(uni)
        if busy:
            raise ReleaseError(_("%(busy)s is already running for %(short_name)s.") % {"busy": busy.capitalize(), "short_name": uni.short_name})
        return UpgradeRecord.objects.create(instance=instance, from_version=instance.code_version, to_version=target, kind=kind, started_by=user)


def _finish(rec, status, error=""):
    rec.status, rec.error, rec.finished_at = status, error[:2000], timezone.now()
    rec.save()


def execute_upgrade(rec, release, *, request=None):
    """Run the upgrade reserved by ``start_upgrade``. Never raises: the outcome is the record's status."""
    inst = InstanceRegistry.objects.select_related("university", "release").get(pk=rec.instance_id)
    uni = inst.university
    previous_release, previous_version = inst.release, inst.code_version
    was_running = inst.state == inst.State.RUNNING
    user = rec.started_by
    try:
        _log(rec, f"Upgrade {previous_version} -> {release.version} of {uni.slug}")
        if was_running:
            runner.stop(inst)
            _log(rec, "University stopped")
        try:
            backup = backups.create_backup(uni, kind=BackupRecord.Kind.PRE_UPGRADE, user=user, note=f"before upgrade to {release.version}",
                                           ignore_upgrades=True, request=request)
        except backups.BackupError as exc:
            if was_running:
                runner.start(inst)
            _log(rec, f"Safety backup failed: {exc}")
            _finish(rec, UpgradeRecord.Status.FAILED, f"Nothing was changed: the safety backup failed. {exc}")
            record("instance.upgrade_failed", actor=user, request=request, target=uni.slug, to=release.version, reason="backup")
            return rec
        rec.backup = backup
        rec.save(update_fields=["backup"])
        _log(rec, f"Safety backup #{backup.pk} made ({backup.size_bytes} bytes)")
        try:
            _assign(inst, release, release.version)
            _log(rec, "Release switched; running migrations")
            _migrate(inst)
            _log(rec, "Migrations applied")
            if was_running:
                runner.start(inst)
                _log(rec, "University started; waiting for the new version to answer")
                if not wait_healthy(inst, release.version):
                    raise ReleaseError(_("Version %(version)s did not become healthy within %(seconds)s seconds.") % {"version": release.version, "seconds": settings.UPGRADE_HEALTH_TIMEOUT})
                _log(rec, "Healthy")
            else:
                _log(rec, "University is suspended: not started")
        except Exception as exc:  # noqa: BLE001
            _log(rec, f"FAILED: {exc}")
            return _roll_back(rec, inst, backup, previous_release, previous_version, was_running, str(exc), request)
        _finish(rec, UpgradeRecord.Status.SUCCEEDED)
        record("instance.upgrade", actor=user, request=request, target=uni.slug, from_version=previous_version, to=release.version, backup=backup.pk)
    except Exception as exc:  # noqa: BLE001 - last resort: never leave a RUNNING record that blocks the university
        log.exception("upgrade of %s crashed", uni.slug)
        _finish(rec, UpgradeRecord.Status.FAILED, f"Unexpected error: {exc}")
    return rec


def _roll_back(rec, inst, backup, previous_release, previous_version, was_running, reason, request):
    uni = inst.university
    try:
        if was_running:
            runner.stop(inst)
        backups.verify(backup)
        backups.restore_database(inst, backup.db_file)
        _assign(inst, previous_release, previous_version)
        _log(rec, f"Database restored from backup #{backup.pk}; version {previous_version} is active again")
        if was_running:
            runner.start(inst)
            if not wait_healthy(inst, previous_version):
                raise ReleaseError(_("Version %(previous_version)s did not become healthy after the rollback.") % {"previous_version": previous_version})
            _log(rec, "Healthy again")
    except Exception as exc:  # noqa: BLE001
        _log(rec, f"ROLLBACK FAILED: {exc}")
        _finish(rec, UpgradeRecord.Status.FAILED, f"The upgrade failed ({reason}) AND the automatic rollback failed ({exc}). "
                                                  f"Safety backup #{backup.pk} is intact: restore it by hand.")
        record("instance.rollback_failed", actor=rec.started_by, request=request, target=uni.slug, backup=backup.pk, error=str(exc)[:200])
        return rec
    _finish(rec, UpgradeRecord.Status.ROLLED_BACK, f"Upgrade failed and was rolled back automatically: {reason}")
    record("instance.upgrade_rolled_back", actor=rec.started_by, request=request, target=uni.slug, to=rec.to_version, reason=reason[:200])
    return rec


# ------------------------------------------------------------------------------------------------ manual rollback
def latest_rollbackable(instance):
    """The last successful upgrade whose safety backup is still usable, if the instance still runs the version it installed."""
    up = (UpgradeRecord.objects.filter(instance=instance, kind="upgrade", status=UpgradeRecord.Status.SUCCEEDED, backup__isnull=False)
          .select_related("backup").first())
    if up is None or up.to_version != instance.code_version or up.backup.status != BackupRecord.Status.SUCCEEDED:
        return None
    try:
        backups.verify(up.backup)
    except backups.BackupError:
        return None
    return up


def start_rollback(instance, upgrade, *, user=None):
    if latest_rollbackable(instance) is None or latest_rollbackable(instance).pk != upgrade.pk:
        raise ReleaseError(_("Only the latest successful upgrade, with its safety backup still intact, can be rolled back."))
    return start_upgrade(instance, CodeRelease.objects.filter(version=upgrade.from_version).first(), user=user, kind="rollback",
                         to_version=upgrade.from_version)


def execute_rollback(rec, upgrade, *, request=None):
    """Return to the version before ``upgrade``: the database goes back to the state of the pre-upgrade backup (everything entered since
    then is lost), after a fresh safety backup of the current state."""
    inst = InstanceRegistry.objects.select_related("university", "release").get(pk=rec.instance_id)
    uni, user = inst.university, rec.started_by
    was_running = inst.state == inst.State.RUNNING
    current_release, current_version = inst.release, inst.code_version
    target_release = CodeRelease.objects.filter(version=upgrade.from_version).first()
    try:
        _log(rec, f"Rollback {current_version} -> {upgrade.from_version} using backup #{upgrade.backup_id}")
        if was_running:
            runner.stop(inst)
        try:
            safety = backups.create_backup(uni, kind=BackupRecord.Kind.SAFETY, user=user, note=f"before rolling back to {upgrade.from_version}",
                                           ignore_upgrades=True, request=request)
        except backups.BackupError as exc:
            if was_running:
                runner.start(inst)
            _finish(rec, UpgradeRecord.Status.FAILED, f"Nothing was changed: the safety backup failed. {exc}")
            return rec
        rec.backup = safety
        rec.save(update_fields=["backup"])
        _log(rec, f"Safety backup #{safety.pk} of the current state made")
        backups.verify(upgrade.backup)
        backups.restore_database(inst, upgrade.backup.db_file)
        _assign(inst, target_release, upgrade.from_version)
        _log(rec, "Database restored, previous release active")
        if was_running:
            runner.start(inst)
            if not wait_healthy(inst, upgrade.from_version):
                raise ReleaseError(_("Version %(from_version)s did not become healthy.") % {"from_version": upgrade.from_version})
            _log(rec, "Healthy")
        _finish(rec, UpgradeRecord.Status.SUCCEEDED)
        record("instance.rollback", actor=user, request=request, target=uni.slug, from_version=current_version, to=upgrade.from_version, backup=upgrade.backup_id)
    except Exception as exc:  # noqa: BLE001
        log.exception("rollback of %s failed", uni.slug)
        _log(rec, f"FAILED: {exc}")
        _finish(rec, UpgradeRecord.Status.FAILED, f"Rollback failed: {exc}. Restore a backup by hand if the university is down.")
        record("instance.rollback_failed", actor=user, request=request, target=uni.slug, error=str(exc)[:200])
    return rec
