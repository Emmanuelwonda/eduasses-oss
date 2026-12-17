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
# forwarded-proto header; cookies are Secure unless DEBUG is on.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"

EDUASSESS_SCHOOL_NAME = os.environ.get("EDUASSESS_SCHOOL_NAME", "School")
