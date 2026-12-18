"""Idempotent, resumable provisioning pipeline.

Each step records itself in job.completed_steps; a retry resumes after the last good step.
Secrets are never written to logs: all error text is scrubbed before it is stored.
"""
import json
import re
import secrets
import socket
import time
import urllib.request
from pathlib import Path

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone, translation
from django.utils.translation import gettext as _

from apps.audit.services import record
from apps.instance_manager import routing, runner
from apps.instance_manager.models import CodeRelease, InstanceRegistry
from apps.universities.models import UniversityRegistry
from config.crypto import decrypt

from . import db
from .models import ProvisioningJob


def _scrub(text, secrets_list):
    for s in secrets_list:
        if s:
            text = text.replace(s, "***")
    return text


def new_support_key():
    """Shared secret with ONE instance, used to sign short-lived support-access tokens (see apps.support)."""
    return secrets.token_urlsafe(48)


def dotenv_value(value):
    """Render a value so python-dotenv (instance settings) reads back exactly the same string.

    Plain values stay unquoted (readable, grep-able); anything with spaces / '#' / quotes / '$' is single-quoted.
    A literal ``${`` would be treated as variable interpolation by dotenv, so the ``$`` is dropped there.
    """
    value = str(value).replace("\r", " ").replace("\n", " ").replace("${", "{")
    if re.fullmatch(r"[A-Za-z0-9_@%+=:,./-]*", value):
        return value
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


def render_env(values):
    return "".join(f"{k}={dotenv_value(v)}\n" for k, v in values.items())


def _allocate_port():
    used = set(InstanceRegistry.objects.values_list("port", flat=True))
    for port in range(settings.INSTANCE_PORT_START, settings.INSTANCE_PORT_END + 1):
        if port in used:
            continue
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("No free instance port available")


# ---- steps -------------------------------------------------------------------------------
def step_allocate(job, uni):
    if InstanceRegistry.objects.filter(university=uni).exists():
        return "instance record already exists"
    ident = "uni_" + uni.slug.replace("-", "_")
    release = CodeRelease.objects.filter(is_default=True).first()
    inst = InstanceRegistry(
        university=uni,
        subdomain=f"{uni.slug}.{settings.PLATFORM_BASE_DOMAIN}",
        db_name=ident, db_user=ident,
        port=_allocate_port(),
        instance_dir=str(settings.INSTANCES_ROOT / uni.slug),
        code_version=release.version if release else settings.INSTANCE_CODE_VERSION,
        release=release,
    )
    inst.set_db_password(secrets.token_urlsafe(32))
    inst.set_support_key(new_support_key())
    inst.save()
    return f"allocated {inst.subdomain} port {inst.port} (release {inst.code_version})"


def step_create_db_role(job, uni):
    inst = uni.instance
    db.ensure_role(inst.db_user, inst.db_password)
    return f"role {inst.db_user} ready"


def step_create_database(job, uni):
    inst = uni.instance
    db.ensure_database(inst.db_name, inst.db_user)
    db.harden_cluster()
    return f"database {inst.db_name} ready"


def instance_env_values(inst, uni, secret_key):
    """Everything an instance needs - and nothing it must not know (no central credentials, no other university's data)."""
    https = routing.tls_mode() != "none"
    values = {
        "SECRET_KEY": secret_key,
        "DEBUG": "1" if settings.DEBUG else "0",
        "ALLOWED_HOSTS": f"{inst.subdomain},127.0.0.1,localhost",
        "DB_NAME": inst.db_name, "DB_USER": inst.db_user, "DB_PASSWORD": inst.db_password,
        "DB_HOST": settings.INSTANCE_DB_HOST, "DB_PORT": str(settings.INSTANCE_DB_PORT),
        "MEDIA_ROOT": runner.media_root_for_env(inst),
        "UNIVERSITY_SLUG": uni.slug,
        "UNIVERSITY_NAME": uni.full_name,
        "CODE_VERSION": inst.code_version,
        "CELERY_BROKER_URL": settings.INSTANCE_BROKER_URL,
        "SUPPORT_SIGNING_KEY": inst.support_key,
        "DEFAULT_LANGUAGE": uni.language,
    }
    if https:   # TLS terminates at nginx: trust its headers, send cookies only over https, and let nginx add HSTS
        values.update({"TRUST_PROXY_HEADERS": "1", "CSRF_TRUSTED_ORIGINS": f"https://{inst.subdomain}"})
    else:       # dev / staging without TLS: secure cookies would make logging in impossible
        values["INSECURE_COOKIES"] = "1"
    return values


def step_write_env(job, uni):
    inst = uni.instance
    d = Path(inst.instance_dir)
    (d / "media").mkdir(parents=True, exist_ok=True)
    (d / "backups").mkdir(exist_ok=True)
    env_path = d / ".env"
    secret_key = secrets.token_urlsafe(50)
    if env_path.exists():  # keep the existing SECRET_KEY so sessions survive a retry
        for line in env_path.read_text().splitlines():
            if line.startswith("SECRET_KEY="):
                secret_key = line.split("=", 1)[1]
    env_path.write_text(render_env(instance_env_values(inst, uni, secret_key)))
    env_path.chmod(0o600)
    return "instance env written (mode 600)"


def step_migrate(job, uni):
    proc = runner.run_manage(uni.instance, "migrate", "--noinput")
    if proc.returncode != 0:
        raise RuntimeError("migrate failed:\n" + proc.stderr[-2000:])
    return "migrations applied"


def step_bootstrap(job, uni):
    pw = decrypt(job.initial_admin_password_enc) if job.initial_admin_password_enc else None
    if not pw:
        raise RuntimeError("initial admin password is no longer available; cannot bootstrap")
    proc = runner.run_manage(
        uni.instance, "bootstrap_instance",
        "--admin-email", uni.admin_email, "--admin-name", uni.admin_full_name,
        "--admin-phone", uni.admin_phone,
        extra_env={"INSTANCE_ADMIN_PASSWORD": pw},
    )
    if proc.returncode != 0:
        raise RuntimeError("bootstrap failed:\n" + _scrub(proc.stderr[-2000:], [pw]))
    return "initial configuration and admin created"


def step_configure_routing(job, uni):
    return routing.configure(uni.instance)


def _health_ok(inst, timeout=1.5):
    req = urllib.request.Request(f"{runner.base_url(inst)}/health/", headers={"Host": inst.subdomain})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200 and json.load(r).get("database") == "ok"
    except Exception:
        return False


def step_start_instance(job, uni):
    inst = uni.instance
    runner.start(inst)
    for __ in range(60):
        if _health_ok(inst):
            break
        if not runner.web_alive(inst):
            raise RuntimeError("instance process exited during startup; see instance.log")
        time.sleep(0.5)
    else:
        raise RuntimeError("instance did not become healthy within 30s")
    time.sleep(0.5)  # a worker that cannot import the project dies within a moment
    if not runner.worker_alive(inst):
        raise RuntimeError("the Celery worker exited during startup; see worker.log")
    return f"instance running on port {inst.port} with its Celery worker (queue '{uni.slug}')"


def step_deliver_credentials(job, uni):
    raw_token = job.issue_credential_token()  # only the hash is stored; the raw token lives in the e-mail
    job.save(update_fields=["credential_token", "credential_token_expires"])
    link = f"{settings.PLATFORM_PUBLIC_URL}/credentials/{raw_token}/"
    with translation.override(uni.language):          # the e-mail speaks the language chosen for this university
        send_mail(
            subject=_("UniSchedule: %(short_name)s is ready") % {"short_name": uni.short_name},
            message=_("Hello %(name)s,\n\nYour UniSchedule environment is ready: %(url)s/\nLogin: %(login)s\n\n"
                      "Retrieve your one-time password here (valid %(hours)sh, can be opened once):\n%(link)s\n") % {
                "name": uni.admin_full_name, "url": routing.public_url(uni.instance), "login": uni.admin_email,
                "hours": settings.CREDENTIAL_LINK_TTL_HOURS, "link": link},
            from_email=None, recipient_list=[uni.admin_email],
        )
    return "one-time credential link emailed to the university admin"


STEPS = [
    ("allocate", step_allocate),
    ("create_db_role", step_create_db_role),
    ("create_database", step_create_database),
    ("write_env", step_write_env),
    ("migrate", step_migrate),
    ("bootstrap", step_bootstrap),
    ("configure_routing", step_configure_routing),
    ("start_instance", step_start_instance),
    ("deliver_credentials", step_deliver_credentials),
]


def run_job(job_id):
    """Run (or resume) a provisioning job. Safe to call twice: a running job is not re-entered."""
    with transaction.atomic():
        job = ProvisioningJob.objects.select_for_update().select_related("university").get(pk=job_id)
        if job.status in (ProvisioningJob.Status.RUNNING, ProvisioningJob.Status.SUCCEEDED):
            return job
        job.status = ProvisioningJob.Status.RUNNING
        job.attempts += 1
        job.started_at = timezone.now()
        job.finished_at = None
        job.last_error = ""
        job.save()
        uni = job.university
        uni.status = UniversityRegistry.Status.PROVISIONING
        uni.save(update_fields=["status"])

    known_secrets = []
    try:
        for name, fn in STEPS:
            if name in job.completed_steps:
                continue
            job.current_step = name
            job.save(update_fields=["current_step"])
            uni.refresh_from_db()
            inst = getattr(uni, "instance", None)
            if inst:
                known_secrets = [inst.db_password]
            msg = fn(job, uni)
            job.completed_steps = job.completed_steps + [name]
            job.append_log(f"[{timezone.now():%H:%M:%S}] {name}: {_scrub(msg, known_secrets)}")
            job.save(update_fields=["completed_steps", "log"])
        job.status = ProvisioningJob.Status.SUCCEEDED
        job.current_step = ""
        uni.status = UniversityRegistry.Status.ACTIVE
        record("provisioning.succeeded", target=uni.slug, attempts=job.attempts)
    except Exception as exc:  # noqa: BLE001 - recorded, job stays resumable
        err = _scrub(f"{type(exc).__name__}: {exc}", known_secrets)
        job.status = ProvisioningJob.Status.FAILED
        job.last_error = err
        job.append_log(f"[{timezone.now():%H:%M:%S}] FAILED at {job.current_step}: {err}")
        uni.status = UniversityRegistry.Status.FAILED
        record("provisioning.failed", target=uni.slug, step=job.current_step, error=err[:500])
    job.finished_at = timezone.now()
    job.save()
    uni.save(update_fields=["status"])
    return job


def retry_job(job, *, request=None):
    from .tasks import run_provisioning

    if job.status != ProvisioningJob.Status.FAILED:
        raise ValueError("Only failed jobs can be retried.")
    record("provisioning.retry", request=request, target=job.university.slug)
    transaction.on_commit(lambda: run_provisioning.delay(job.pk))


def consume_credentials(token):
    """Return (job, password) once; wipes the stored password. Returns None if invalid/expired/used."""
    if not token:
        return None
    with transaction.atomic():
        job = ProvisioningJob.objects.select_for_update().filter(credential_token=ProvisioningJob.hash_token(token)).first()
        if not job or not job.has_valid_credentials():
            return None
        password = decrypt(job.initial_admin_password_enc)
        job.initial_admin_password_enc = ""
        job.credential_token = ""
        job.save(update_fields=["initial_admin_password_enc", "credential_token"])
        record("credentials.revealed", target=job.university.slug)
    return job, password
