"""Env-driven production settings for the EduAssess demo project shell.

This is the settings module the repo ``Dockerfile``/``docker-compose.yml``
use (``DJANGO_SETTINGS_MODULE=demo_project.production_settings``). It is
deliberately separate from ``settings.py`` (the synthetic demo, DEBUG on,
published key -- never deploy that one).

Everything sensitive or site-specific comes from the environment; see
``docs/deployment.md`` for the full table. In short:

* ``DJANGO_SECRET_KEY`` -- required, no default. The process refuses to
  start without it or with a ``change-me`` placeholder. Generate one
  with ``python -c "from django.core.management.utils import
  get_random_secret_key; print(get_random_secret_key())"`` and store it
  in your platform's secret store, never in git.
* ``DJANGO_ALLOWED_HOSTS`` -- comma-separated hostnames (required in
  practice; defaults to localhost only).
* ``DJANGO_DEBUG`` -- ``1``/``true`` only for local troubleshooting.
* ``EDUASSESS_DB_PATH`` -- SQLite file path (default ``/data/db.sqlite3``,
  the compose volume). SQLite suits a single small school on one
  container; for Postgres/MySQL or multiple replicas, use your own
  Django project/settings with the appropriate driver -- EduAssess is a
  reusable app, this shell is a starting point, not a requirement.
* ``DJANGO_STATIC_ROOT`` -- where ``collectstatic`` writes (default
  ``/app/staticfiles``). Gunicorn does not serve static files: put a
  reverse proxy/CDN in front, or add WhiteNoise in your own project.
* ``EDUASSESS_SCHOOL_NAME`` -- initial school name (the school-settings
  page branding wins once saved).
* ``DJANGO_LANGUAGE_CODE`` / ``DJANGO_TIME_ZONE`` -- defaults ``en`` /
  ``UTC``. Only English translations ship; see docs/localisation.md.
* ``EDUASSESS_SECURE_COOKIES`` -- Secure session/CSRF cookies
  (default on unless ``DJANGO_DEBUG``). Turn off only for plain-HTTP
  local troubleshooting; browsers will not send Secure cookies over
  HTTP, so logins would silently fail there.
* ``EDUASSESS_HSTS_SECONDS`` -- HSTS max-age (default 31536000 when
  secure cookies are on, else 0). Only enable HSTS once HTTPS works
  for the hostname; browsers remember it.
* ``EDUASSESS_SECURE_SSL_REDIRECT`` -- redirect HTTP to HTTPS
  (default off: behind Render/Railway/nginx the proxy usually does
  this, and enabling both can loop). Turn on only when Django itself
  terminates/sees the original scheme correctly.
* ``EDUASSESS_SESSION_COOKIE_AGE`` -- session lifetime seconds
  (default 28800 = 8 hours); ``EDUASSESS_SESSION_EXPIRE_AT_BROWSER_CLOSE``
  (default on, for shared school computers);
  ``EDUASSESS_COOKIE_SAMESITE`` (default ``Lax``).
* ``EDUASSESS_LOG_LEVEL`` -- log level for EduAssess/Django loggers
  (default ``INFO``). Log lines are key=value structured and pass
  through the core secret-redacting filter when available.

AI provider keys (``EDUASSESS_AI_*``) are read from the environment by
the core at call time; they never belong in settings or the database.
"""
import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent          # examples/django_demo
REPO_ROOT = BASE_DIR.parent.parent                          # repository root
for _path in (str(REPO_ROOT), str(BASE_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)


def _env_bool(name, default=False):
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name, default):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw.strip())
    except ValueError:
        raise ImproperlyConfigured(f"{name} must be an integer, got {raw!r}")


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "")
if not SECRET_KEY or SECRET_KEY.startswith("change-me"):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be set to a real, private value "
        "(not a change-me placeholder). See docs/deployment.md."
    )

DEBUG = _env_bool("DJANGO_DEBUG", False)
ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get(
        "DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1"
    ).split(",")
    if host.strip()
]
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "eduassess_django",
    "demo_app",
]

MIDDLEWARE = [
    # First, so its response phase runs last and it never overwrites
    # a header a view set deliberately (e.g. guardian no-referrer).
    # CSP/security headers: see eduassess_django.middleware
    # (EDUASSESS_CSP / EDUASSESS_SECURITY_HEADERS_ENABLED settings).
    "eduassess_django.middleware.SecurityHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]

ROOT_URLCONF = "demo_project.urls"
WSGI_APPLICATION = "demo_project.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "django.template.context_processors.i18n",
            ],
        },
    },
]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("EDUASSESS_DB_PATH", "/data/db.sqlite3"),
    }
}

# LocMem cache: correct for one container/process group, but each
# gunicorn worker has its own copy, so cache-version bumps do not
# propagate between workers (entries still expire by timeout). For
# multiple workers/replicas configure a shared Redis/Memcached cache
# in your own settings -- see docs/deployment.md.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
    }
}

STATIC_URL = "static/"
STATIC_ROOT = os.environ.get("DJANGO_STATIC_ROOT", "/app/staticfiles")
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LANGUAGE_CODE = os.environ.get("DJANGO_LANGUAGE_CODE", "en")
TIME_ZONE = os.environ.get("DJANGO_TIME_ZONE", "UTC")
USE_I18N = True
USE_TZ = True

LOGIN_REDIRECT_URL = "/eduassess/"
LOGOUT_REDIRECT_URL = "/accounts/login/"

# Behind a TLS-terminating proxy (Render/Railway/nginx) trust its
# forwarded-proto header. Cookies are Secure unless DEBUG is on or
# EDUASSESS_SECURE_COOKIES explicitly turns them off.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
EDUASSESS_SECURE_COOKIES = _env_bool("EDUASSESS_SECURE_COOKIES", not DEBUG)
SESSION_COOKIE_SECURE = EDUASSESS_SECURE_COOKIES
CSRF_COOKIE_SECURE = EDUASSESS_SECURE_COOKIES
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

# HSTS only makes sense over working HTTPS, so it follows the
# secure-cookie switch unless EDUASSESS_HSTS_SECONDS overrides it.
SECURE_HSTS_SECONDS = _env_int(
    "EDUASSESS_HSTS_SECONDS", 31536000 if EDUASSESS_SECURE_COOKIES else 0
)
SECURE_HSTS_INCLUDE_SUBDOMAINS = _env_bool(
    "EDUASSESS_HSTS_INCLUDE_SUBDOMAINS", False
)
SECURE_HSTS_PRELOAD = _env_bool("EDUASSESS_HSTS_PRELOAD", False)
# Default off: the TLS proxy normally redirects already, and doing it
# in both places can loop. Enable only when Django sees the true scheme.
SECURE_SSL_REDIRECT = _env_bool("EDUASSESS_SECURE_SSL_REDIRECT", False)

SESSION_COOKIE_AGE = _env_int("EDUASSESS_SESSION_COOKIE_AGE", 8 * 60 * 60)
SESSION_EXPIRE_AT_BROWSER_CLOSE = _env_bool(
    "EDUASSESS_SESSION_EXPIRE_AT_BROWSER_CLOSE", True
)
_samesite = os.environ.get("EDUASSESS_COOKIE_SAMESITE", "Lax").strip()
if _samesite not in ("Lax", "Strict", "None"):
    raise ImproperlyConfigured(
        "EDUASSESS_COOKIE_SAMESITE must be Lax, Strict or None, "
        f"got {_samesite!r}"
    )
SESSION_COOKIE_SAMESITE = _samesite
CSRF_COOKIE_SAMESITE = _samesite

EDUASSESS_SCHOOL_NAME = os.environ.get("EDUASSESS_SCHOOL_NAME", "School")

# Structured key=value logging to stdout (the platform collects it).
# When the core's secret-redacting filter is importable it scrubs
# API keys/tokens from every record; without it, logging still works
# (EduAssess code never logs secrets deliberately either way).
_LOG_LEVEL = os.environ.get("EDUASSESS_LOG_LEVEL", "INFO").strip().upper()
if _LOG_LEVEL not in ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"):
    raise ImproperlyConfigured(
        f"EDUASSESS_LOG_LEVEL must be a logging level, got {_LOG_LEVEL!r}"
    )
try:
    from eduassess.security import RedactingFilter as _RedactingFilter  # noqa: F401
except Exception:
    _LOG_FILTERS = {}
    _LOG_HANDLER_FILTERS = []
else:
    _LOG_FILTERS = {"redacting": {"()": "eduassess.security.RedactingFilter"}}
    _LOG_HANDLER_FILTERS = ["redacting"]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "filters": _LOG_FILTERS,
    "formatters": {
        "structured": {
            "format": (
                "time=%(asctime)s level=%(levelname)s "
                "logger=%(name)s message=%(message)s"
            ),
        },
    },
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
            "formatter": "structured",
            "filters": _LOG_HANDLER_FILTERS,
        },
    },
    "loggers": {
        "eduassess": {
            "handlers": ["console"], "level": _LOG_LEVEL,
            "propagate": False,
        },
        "eduassess_django": {
            "handlers": ["console"], "level": _LOG_LEVEL,
            "propagate": False,
        },
        "django": {
            "handlers": ["console"], "level": _LOG_LEVEL,
            "propagate": False,
        },
        "django.request": {
            "handlers": ["console"], "level": "WARNING",
            "propagate": False,
        },
    },
    "root": {"handlers": ["console"], "level": "WARNING"},
}
