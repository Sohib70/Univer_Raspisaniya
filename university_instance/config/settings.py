"""University instance settings. Everything instance-specific comes from INSTANCE_ENV_FILE / env."""
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
if os.environ.get("INSTANCE_ENV_FILE"):
    load_dotenv(os.environ["INSTANCE_ENV_FILE"], override=True)  # the instance file always wins


def env(name, default=None):
    return os.environ.get(name, default)


TESTING = bool(env("DJANGO_TESTING"))
DEBUG = env("DEBUG", "0") == "1"
SECRET_KEY = env("SECRET_KEY", "test-only-insecure-key" if TESTING else None)
if not SECRET_KEY:
    raise RuntimeError("SECRET_KEY is not configured (INSTANCE_ENV_FILE missing?)")
ALLOWED_HOSTS = env("ALLOWED_HOSTS", "localhost,127.0.0.1,testserver").split(",")
CSRF_TRUSTED_ORIGINS = [o for o in env("CSRF_TRUSTED_ORIGINS", "").split(",") if o]

INSTALLED_APPS = [
    "django.contrib.admin", "django.contrib.auth", "django.contrib.contenttypes",
    "django.contrib.sessions", "django.contrib.messages", "django.contrib.staticfiles",
    "rest_framework",
    "apps.core", "apps.audit", "apps.accounts", "apps.academic_years", "apps.buildings", "apps.faculties",
    "apps.departments", "apps.classrooms", "apps.subjects", "apps.teachers", "apps.groups", "apps.students",
    "apps.curriculum", "apps.workloads", "apps.scheduling", "apps.optimization", "apps.notifications",
    "apps.imports", "apps.exports", "apps.analytics",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",        # language: cookie (language switcher) > Accept-Language > DEFAULT_LANGUAGE
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.accounts.middleware.UserLanguageMiddleware",   # a signed-in person's saved language wins on every device
    "apps.accounts.middleware.ForcePasswordChangeMiddleware",
    "apps.audit.middleware.AuditContextMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "apps.accounts.middleware.SupportSessionMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "config.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "templates"], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.template.context_processors.i18n",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
        "apps.core.context_processors.shell",
    ]},
}]
WSGI_APPLICATION = "config.wsgi.application"
# DATABASES = {"default": {
#     "ENGINE": "django.db.backends.postgresql",
#     "NAME": env("DB_NAME"), "USER": env("DB_USER"), "PASSWORD": env("DB_PASSWORD"),
#     "HOST": env("DB_HOST", "127.0.0.1"), "PORT": env("DB_PORT", "5432"),
#     "CONN_MAX_AGE": int(env("DB_CONN_MAX_AGE", "60")),
# }}
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}
AUTH_USER_MODEL = "accounts.User"
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "home"
LOGOUT_REDIRECT_URL = "login"
# Source strings are English. Translations: locale/uz (Uzbek, Latin script) and locale/ru. DEFAULT_LANGUAGE is what a visitor sees when
# neither the language switcher nor the browser (Accept-Language) says otherwise; the platform writes it into every university's .env.
LANGUAGE_CODE = env("DEFAULT_LANGUAGE", "en")
LANGUAGES = [("uz", "Oʻzbekcha"), ("ru", "Русский"), ("en", "English")]      # each in its own language: never translated
LOCALE_PATHS = [BASE_DIR / "locale"]
LANGUAGE_COOKIE_AGE = 365 * 24 * 3600
LANGUAGE_COOKIE_SAMESITE = "Lax"
TIME_ZONE = "Asia/Tashkent"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
WHITENOISE_USE_FINDERS = True          # serves app static without collectstatic (dev/process runner)
WHITENOISE_AUTOREFRESH = DEBUG
MEDIA_URL = "media/"
MEDIA_ROOT = Path(env("MEDIA_ROOT", str(BASE_DIR / "media")))
SERVE_MEDIA = env("SERVE_MEDIA", "1" if (DEBUG or TESTING) else "0") == "1"  # production: nginx serves /media/
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---- security ------------------------------------------------------------------------------------
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_AGE = int(env("SESSION_COOKIE_AGE", str(60 * 60 * 12)))
SESSION_COOKIE_SECURE = not DEBUG and env("INSECURE_COOKIES", "0") != "1"
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
LANGUAGE_COOKIE_SECURE = SESSION_COOKIE_SECURE
CSRF_COOKIE_HTTPONLY = False  # the AJAX layer reads the token from the cookie
X_FRAME_OPTIONS = "DENY"
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_REFERRER_POLICY = "same-origin"
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env("SSL_REDIRECT", "0") == "1"
TRUST_PROXY_HEADERS = env("TRUST_PROXY_HEADERS", "0") == "1"  # behind our nginx
SECURE_HSTS_SECONDS = int(env("HSTS_SECONDS", "0"))
DATA_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 5 * 1024 * 1024
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_IMPORT_ROWS = 20000

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_CLASSES": ["rest_framework.throttling.AnonRateThrottle", "rest_framework.throttling.UserRateThrottle"],
    "DEFAULT_THROTTLE_RATES": {"anon": env("THROTTLE_ANON", "20/min"), "user": env("THROTTLE_USER", "600/min")},
    "DEFAULT_RENDERER_CLASSES": ["rest_framework.renderers.JSONRenderer"],
}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "instance"}}  # throttle counters

# ---- celery ----------------------------------------------------------------------------------------
UNIVERSITY_SLUG = env("UNIVERSITY_SLUG", "")
UNIVERSITY_NAME = env("UNIVERSITY_NAME", "University")
CODE_VERSION = env("CODE_VERSION", "dev")
# Shared ONLY with the central platform: signs the one-time links that open a support session (apps.accounts.support). Empty = support access off.
SUPPORT_SIGNING_KEY = env("SUPPORT_SIGNING_KEY", "")
CELERY_BROKER_URL = env("CELERY_BROKER_URL", "redis://127.0.0.1:6379/0")
CELERY_TASK_DEFAULT_QUEUE = env("CELERY_QUEUE", UNIVERSITY_SLUG or "default")
CELERY_BROKER_TRANSPORT_OPTIONS = {"global_keyprefix": f"{UNIVERSITY_SLUG or 'default'}:"}  # per-university key namespace
CELERY_RESULT_BACKEND = None
CELERY_TASK_ACKS_LATE = True
CELERY_TASK_REJECT_ON_WORKER_LOST = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_BROKER_CONNECTION_RETRY_ON_STARTUP = True
CELERY_TASK_ALWAYS_EAGER = TESTING or env("CELERY_EAGER", "0") == "1"
CELERY_TASK_EAGER_PROPAGATES = True

# ---- e-mail ------------------------------------------------------------------------------------------
EMAIL_BACKEND = env("EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend")
EMAIL_HOST = env("EMAIL_HOST", "localhost")
EMAIL_PORT = int(env("EMAIL_PORT", "25"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env("EMAIL_USE_TLS", "0") == "1"
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "noreply@unischedule.uz")

# ---- solver ----------------------------------------------------------------------------------------
SOLVER_WORKERS = int(env("SOLVER_WORKERS", str(min(8, os.cpu_count() or 1))))

LOGGING = {
    "version": 1, "disable_existing_loggers": False,
    "formatters": {"std": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "std"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {"django.db.backends": {"level": "WARNING"}},
}
