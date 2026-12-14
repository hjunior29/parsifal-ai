# flake8: noqa

from django.core.exceptions import ImproperlyConfigured

from .base import *

# The default key is public (it lives in the repository): anyone could forge sessions with it.
SECRET_KEY = config("SECRET_KEY", default="")
if SECRET_KEY in ("parsifal.settings.local", "change-me", ""):
    raise ImproperlyConfigured("Set SECRET_KEY (e.g. in .env) before running with the production settings.")

# ==============================================================================
# SECURITY SETTINGS
# ==============================================================================

# Set PARSIFAL_HTTPS=True when the instance is served over HTTPS (directly or behind a reverse proxy that sets
# X-Forwarded-Proto). Plain HTTP on a trusted network keeps the defaults below off so cookies and redirects work.
PARSIFAL_HTTPS = config("PARSIFAL_HTTPS", default=False, cast=bool)

CSRF_COOKIE_SECURE = PARSIFAL_HTTPS
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = PARSIFAL_HTTPS

SECURE_SSL_REDIRECT = PARSIFAL_HTTPS
SECURE_HSTS_SECONDS = 60 * 60 * 24 * 7 * 52 if PARSIFAL_HTTPS else 0  # one year
SECURE_HSTS_INCLUDE_SUBDOMAINS = PARSIFAL_HTTPS
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

CSRF_TRUSTED_ORIGINS = config("CSRF_TRUSTED_ORIGINS", default="", cast=Csv())

# On Fly.io (which sets FLY_APP_NAME on every machine) the app's own address, https://<app>.fly.dev, works
# without configuration. A custom domain still goes in ALLOWED_HOSTS and CSRF_TRUSTED_ORIGINS.
ALLOWED_HOSTS = config("ALLOWED_HOSTS", default="127.0.0.1,localhost", cast=Csv())
FLY_APP_NAME = config("FLY_APP_NAME", default="")
if FLY_APP_NAME:
    _fly_host = f"{FLY_APP_NAME}.fly.dev"
    if "*" not in ALLOWED_HOSTS and _fly_host not in ALLOWED_HOSTS:
        ALLOWED_HOSTS = [*ALLOWED_HOSTS, _fly_host]
    if f"https://{_fly_host}" not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS = [*CSRF_TRUSTED_ORIGINS, f"https://{_fly_host}"]


# ==============================================================================
# EMAIL SETTINGS
# ==============================================================================

# No SMTP: the only e-mail is the password reset ("Forgot your password?"), and it is written to the log
# (docker compose logs, journalctl, fly logs), where the administrator copies the link.
EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
DEFAULT_FROM_EMAIL = "Parsifal <noreply@localhost>"
SERVER_EMAIL = DEFAULT_FROM_EMAIL
EMAIL_SUBJECT_PREFIX = "[Parsifal] "
