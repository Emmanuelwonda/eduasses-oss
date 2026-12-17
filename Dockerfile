# EduAssess OSS -- container image for the Django layer (v0.8).
#
# Runs the examples/django_demo project shell with the env-driven
# production settings (demo_project.production_settings), NOT the
# synthetic demo settings. You must supply DJANGO_SECRET_KEY and
# DJANGO_ALLOWED_HOSTS at runtime; the app refuses to start with a
# missing/change-me secret. See docs/deployment.md before deploying --
# in particular: gunicorn does not serve static files (use a reverse
# proxy/CDN or WhiteNoise in your own project), and the default SQLite
# database on the /data volume suits one small school / one container.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=demo_project.production_settings \
    PYTHONPATH=/app/examples/django_demo:/app \
    EDUASSESS_DB_PATH=/data/db.sqlite3 \
    DJANGO_STATIC_ROOT=/app/staticfiles \
    PORT=8000

WORKDIR /app

# Package + demo project shell only (no tests/docs in the image).
COPY pyproject.toml README.md LICENSE ./
COPY eduassess ./eduassess
COPY eduassess_django ./eduassess_django
COPY examples/django_demo ./examples/django_demo
COPY deploy/healthcheck.py ./deploy/healthcheck.py

RUN pip install --no-cache-dir ".[django,deploy]" \
    && addgroup --system eduassess \
    && adduser --system --ingroup eduassess --home /app eduassess \
    && mkdir -p /data /app/staticfiles \
    && chown -R eduassess:eduassess /data /app

# collectstatic at build time. The throwaway key below exists only so
# settings import during collectstatic; it is not used at runtime
# (runtime requires a real DJANGO_SECRET_KEY from the environment).
# Static files land in /app/staticfiles for your proxy/CDN to serve.
RUN DJANGO_SECRET_KEY=build-only-collectstatic-not-a-real-secret \
    python examples/django_demo/manage.py collectstatic --noinput \
    && chown -R eduassess:eduassess /app/staticfiles

USER eduassess
VOLUME ["/data"]
EXPOSE 8000

# Health: GET /eduassess/api/health/ requires a staff session or a
# read-scoped API key. Set EDUASSESS_HEALTHCHECK_KEY to such a key for
# a real check (HTTP 200 + db_ok). Without it, an HTTP 403 still proves
# the app process is answering, but does NOT prove the database is up
# -- that limitation is deliberate and documented in
# docs/deployment.md; do not treat the no-key check as DB health.
# (deploy/healthcheck.py implements exactly this.)
HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD ["python", "deploy/healthcheck.py"]

# Migrations run on start by default (single-container convenience).
# With multiple replicas, run migrations once as a release step and set
# EDUASSESS_RUN_MIGRATIONS=0 on the app containers.
CMD ["sh", "-c", "if [ \"$EDUASSESS_RUN_MIGRATIONS\" != \"0\" ]; then python examples/django_demo/manage.py migrate --noinput; fi && exec gunicorn demo_project.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers ${WEB_CONCURRENCY:-2} --timeout 60"]
