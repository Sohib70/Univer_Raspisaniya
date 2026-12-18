"""Deployment settings layer for the CENTRAL platform (copied into the image as ``config/settings_prod.py``).

It imports everything from ``config.settings`` unchanged and only adds what a containerised production run needs
but the application settings do not read from the environment:

* logging to stdout (without it a 500 error is not logged anywhere when DEBUG is off),
* SMTP server settings (``config.settings`` only knows EMAIL_BACKEND and DEFAULT_FROM_EMAIL, yet the one-time
  credential e-mails of the provisioning pipeline must really be delivered),
* WhiteNoise, which serves the collected static files straight from the application container (nginx never needs a copy of them),
* the proxy headers of the nginx in front (secure-request detection and CSRF trusted origin).

Nothing here weakens a protection of the base settings.
"""
from urllib.parse import urlparse

from config.settings import *  # noqa: F401,F403
from config.settings import MIDDLEWARE as _BASE_MIDDLEWARE
from config.settings import PLATFORM_PUBLIC_URL, env

# ---- static files ----------------------------------------------------------------------------------
MIDDLEWARE = list(_BASE_MIDDLEWARE)
MIDDLEWARE.insert(MIDDLEWARE.index("django.middleware.security.SecurityMiddleware") + 1, "whitenoise.middleware.WhiteNoiseMiddleware")

# ---- logging ---------------------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"std": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "std"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", "INFO")},
    "loggers": {"django.db.backends": {"level": "WARNING"}},
}

# ---- e-mail ----------------------------------------------------------------------------------------
EMAIL_HOST = env("EMAIL_HOST", "localhost")
EMAIL_PORT = int(env("EMAIL_PORT", "25"))
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")
EMAIL_USE_TLS = env("EMAIL_USE_TLS", "0") == "1"
EMAIL_USE_SSL = env("EMAIL_USE_SSL", "0") == "1"
EMAIL_TIMEOUT = int(env("EMAIL_TIMEOUT", "20"))

# ---- behind nginx ----------------------------------------------------------------------------------
# nginx terminates TLS and always sets X-Forwarded-Proto; it is the only thing that can reach the application port.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
_public = urlparse(PLATFORM_PUBLIC_URL)
CSRF_TRUSTED_ORIGINS = [o for o in env("CSRF_TRUSTED_ORIGINS", "").split(",") if o] or (
    [f"{_public.scheme}://{_public.netloc}"] if _public.scheme and _public.netloc else [])
