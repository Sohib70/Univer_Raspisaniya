"""Central platform settings. All secrets come from the environment / .env."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BASE_DIR.parent
load_dotenv(BASE_DIR / ".env")


def env(name, default=None):
    return os.environ.get(name, default)


DEBUG = env("DJANGO_DEBUG", "1") == "1"
SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me" if DEBUG else None)
if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY must be set in production")
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "apps.accounts",
    "apps.audit",
    "apps.universities",
    "apps.instance_manager",
    "apps.provisioning",
    "apps.monitoring",
    "apps.subscriptions",
    "apps.backups",
    "apps.support",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",        # language: cookie (language switcher) > Accept-Language > DEFAULT_LANGUAGE
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.template.context_processors.i18n",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"

# DATABASES = {"default": {
#     "ENGINE": "django.db.backends.postgresql",
#     "NAME": env("CENTRAL_DB_NAME", "unischedule_central"),
#     "USER": env("CENTRAL_DB_USER", "unischedule"),
#     "PASSWORD": env("CENTRAL_DB_PASSWORD", "devpass"),
#     "HOST": env("CENTRAL_DB_HOST", "127.0.0.1"),
#     "PORT": env("CENTRAL_DB_PORT", "5432"),
# }}
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

AUTH_USER_MODEL = "accounts.PlatformAdmin"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

# Source strings are English. Translations: locale/uz (Uzbek, Latin script) and locale/ru. DEFAULT_LANGUAGE is what a visitor sees when
# nothing else is chosen; a signed-in administrator's choice is kept in a cookie. Each university has its OWN default (see
# UniversityRegistry.language), written into its instance .env as DEFAULT_LANGUAGE.
LANGUAGE_CODE = env("DEFAULT_LANGUAGE", "en")
LANGUAGES = [("uz", "Oʻzbekcha"), ("ru", "Русский"), ("en", "English")]      # each in its own language: never translated
LOCALE_PATHS = [BASE_DIR / "locale"]
LANGUAGE_COOKIE_AGE = 365 * 24 * 3600
LANGUAGE_COOKIE_SAMESITE = "Lax"
INSTANCE_DEFAULT_LANGUAGE = env("INSTANCE_DEFAULT_LANGUAGE", "uz")          # preselected language when a university is registered
TIME_ZONE = "Asia/Tashkent"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = Path(env("CENTRAL_MEDIA_ROOT", str(BASE_DIR / "media")))
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Security (production values switch on when DEBUG=0)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = env("DJANGO_SSL_REDIRECT", "0" if DEBUG else "1") == "1"
SECURE_HSTS_SECONDS = 0 if DEBUG else 31536000
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
TRUST_PROXY_HEADERS = env("TRUST_PROXY_HEADERS", "0") == "1"      # behind our own nginx: it terminates TLS and sets X-Forwarded-*
if TRUST_PROXY_HEADERS:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")  # without this SECURE_SSL_REDIRECT would redirect forever behind a TLS proxy
CSRF_TRUSTED_ORIGINS = [o.strip() for o in env("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()]
LOGIN_MAX_FAILURES = int(env("LOGIN_MAX_FAILURES", "5"))           # per username within LOGIN_LOCK_MINUTES (four times as many per IP address)
LOGIN_LOCK_MINUTES = int(env("LOGIN_LOCK_MINUTES", "10"))

# Encryption key for secrets stored in the central DB (instance DB passwords etc.)
FIELD_ENCRYPTION_KEY = env("FIELD_ENCRYPTION_KEY", "")  # urlsafe base64 Fernet key; dev fallback in crypto.py

# Celery / Redis
CELERY_BROKER_URL = env("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
CELERY_RESULT_BACKEND = None
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TASK_ALWAYS_EAGER = env("CELERY_EAGER", "0") == "1"

# Email
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "noreply@unischedule.uz")

# ---- Provisioning ----
PLATFORM_BASE_DOMAIN = env("PLATFORM_BASE_DOMAIN", "unischedule.uz")
PLATFORM_PUBLIC_URL = env("PLATFORM_PUBLIC_URL", "http://127.0.0.1:8000")
# Technical credential used ONLY to create roles/databases for new universities.
PROVISIONING_DB_ADMIN = {
    "host": env("PROVISION_DB_HOST", "127.0.0.1"),
    "port": int(env("PROVISION_DB_PORT", "5432")),
    "user": env("PROVISION_DB_USER", "unischedule"),
    "password": env("PROVISION_DB_PASSWORD", "devpass"),
}
INSTANCE_TEMPLATE_DIR = Path(env("INSTANCE_TEMPLATE_DIR", str(REPO_ROOT / "university_instance")))
INSTANCES_ROOT = Path(env("INSTANCES_ROOT", str(REPO_ROOT / "instances_data")))
INSTANCE_PORT_START = int(env("INSTANCE_PORT_START", "9001"))
INSTANCE_PORT_END = int(env("INSTANCE_PORT_END", "9999"))
INSTANCE_CODE_VERSION = env("INSTANCE_CODE_VERSION", "0.1.0")
INSTANCE_RUNNER = env("INSTANCE_RUNNER", "process")  # "process" (OS processes, dev / small server) | "docker"
CREDENTIAL_LINK_TTL_HOURS = int(env("CREDENTIAL_LINK_TTL_HOURS", "72"))

# What an INSTANCE gets written into its own .env (may differ from what the central process uses: in docker
# compose the instances reach PostgreSQL / Redis by service name, not 127.0.0.1).
INSTANCE_DB_HOST = env("INSTANCE_DB_HOST", PROVISIONING_DB_ADMIN["host"])
INSTANCE_DB_PORT = env("INSTANCE_DB_PORT", str(PROVISIONING_DB_ADMIN["port"]))
INSTANCE_BROKER_URL = env("INSTANCE_BROKER_URL", CELERY_BROKER_URL)
INSTANCE_URL_TEMPLATE = env("INSTANCE_URL_TEMPLATE", "")  # how central reaches an instance, e.g. http://unischedule-{slug}-web:8000

# Process runner: "runserver" (dev) or "gunicorn" (a plain Linux server without docker)
PROCESS_WEB_SERVER = env("PROCESS_WEB_SERVER", "runserver")
PROCESS_WEB_WORKERS = int(env("PROCESS_WEB_WORKERS", "2"))
AUTO_RESTART_WORKER = env("AUTO_RESTART_WORKER", "1") == "1"   # health checks restart a dead Celery worker

# Docker runner
DOCKER_BIN = env("DOCKER_BIN", "docker")
DOCKER_IMAGE_REPO = env("DOCKER_IMAGE_REPO", "unischedule/instance")
DOCKER_NETWORK = env("DOCKER_NETWORK", "unischedule")
DOCKER_PUBLISH_PORTS = env("DOCKER_PUBLISH_PORTS", "1") == "1"   # publish 127.0.0.1:<port> -> 8000 for a host nginx
DOCKER_MEMORY = env("DOCKER_MEMORY", "768m")
DOCKER_CPUS = env("DOCKER_CPUS", "1.0")
DOCKER_WEB_WORKERS = int(env("DOCKER_WEB_WORKERS", "2"))
DOCKER_USER = env("DOCKER_USER", "auto")   # "auto" = the uid:gid of the central process

# Code releases (each university runs from a release directory / image tag)
RELEASES_ROOT = Path(env("RELEASES_ROOT", str(REPO_ROOT / "releases")))
UPGRADE_HEALTH_TIMEOUT = int(env("UPGRADE_HEALTH_TIMEOUT", "40"))

# ---- Routing / TLS (provisioning step 8-9) ----
TLS_MODE = env("TLS_MODE", "none")          # none (dev, plain http) | wildcard (one *.domain certificate) | certbot (per subdomain)
TLS_WILDCARD_CERT = env("TLS_WILDCARD_CERT", "/etc/ssl/unischedule/fullchain.pem")
TLS_WILDCARD_KEY = env("TLS_WILDCARD_KEY", "/etc/ssl/unischedule/privkey.pem")
TLS_CERTBOT_EMAIL = env("TLS_CERTBOT_EMAIL", "admin@unischedule.uz")
ACME_WEBROOT = env("ACME_WEBROOT", "/var/www/certbot")
TLS_CERTBOT_COMMAND = env("TLS_CERTBOT_COMMAND",
                          "certbot certonly --webroot -w {webroot} -d {domain} --non-interactive --agree-tos -m {email}")
NGINX_SITES_DIR = env("NGINX_SITES_DIR", "")            # when set, every vhost is also copied to <dir>/<slug>.conf
NGINX_RELOAD_COMMAND = env("NGINX_RELOAD_COMMAND", "")  # e.g. "nginx -s reload"; empty = do nothing
NGINX_HTTP2_ON = env("NGINX_HTTP2_ON", "0") == "1"             # 1 for nginx >= 1.25.1 (`http2 on;`); 0 = `listen 443 ssl http2;`, understood by every version
NGINX_RATE_LIMIT = env("NGINX_RATE_LIMIT", "0") == "1"       # add limit_req to every university vhost (needs the uni_general / uni_login zones in nginx.conf)

# ---- Backups ----
PG_DUMP_BIN = env("PG_DUMP_BIN", "pg_dump")
PG_RESTORE_BIN = env("PG_RESTORE_BIN", "pg_restore")
BACKUP_RETENTION_DAYS = int(env("BACKUP_RETENTION_DAYS", "14"))   # scheduled / safety / pre-upgrade backups older than this are pruned
BACKUP_KEEP_LAST = int(env("BACKUP_KEEP_LAST", "3"))              # ...but the newest N of each kind are always kept
BACKUP_STALE_MINUTES = int(env("BACKUP_STALE_MINUTES", "120"))    # a "running" backup older than this no longer blocks new ones
BACKUP_STALE_DAYS = int(env("BACKUP_STALE_DAYS", "2"))            # the dashboard warns when an active university has no successful backup this recent
HEALTH_RETENTION_DAYS = int(env("HEALTH_RETENTION_DAYS", "30"))   # health-check history older than this is deleted

# ---- Subscriptions ----
SUBSCRIPTION_ENFORCE = env("SUBSCRIPTION_ENFORCE", "0") == "1"    # suspend universities whose subscription has expired
SUBSCRIPTION_WARN_DAYS = int(env("SUBSCRIPTION_WARN_DAYS", "14"))
SUBSCRIPTION_GRACE_DAYS = int(env("SUBSCRIPTION_GRACE_DAYS", "7"))      # days after the end date before an expired university is suspended
SUBSCRIPTION_TRIAL_DAYS = int(env("SUBSCRIPTION_TRIAL_DAYS", "30"))    # length of the trial given at registration (0 = no end date)

# ---- Periodic tasks (run `celery -A config beat`) ----
from celery.schedules import crontab  # noqa: E402

CELERY_BEAT_SCHEDULE = {
    "health-checks": {"task": "monitoring.check_all", "schedule": 300.0},
    "nightly-backups": {"task": "backups.scheduled_all", "schedule": crontab(hour=int(env("BACKUP_HOUR", "2")), minute=0)},
    "subscription-enforcement": {"task": "subscriptions.enforce", "schedule": crontab(minute=15)},
    "health-retention": {"task": "monitoring.prune", "schedule": crontab(hour=3, minute=30)},
}

CELERY_TASK_ALWAYS_EAGER = True
CELERY_TASK_EAGER_PROPAGATES = True