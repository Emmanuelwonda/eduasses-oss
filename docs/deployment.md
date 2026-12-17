# Deployment

How to run the EduAssess Django layer for a real school. EduAssess is a
reusable Django app (`eduassess_django`) plus a zero-dependency core; you
can add it to your own Django project (see [Django integration](django.md))
or use the container setup in this repo.

> **Honest status:** EduAssess is early software with no live school users
> yet. Try any deployment with synthetic data first, keep backups, and
> check staff permissions before entering real student data. The repo
> `Dockerfile`/`docker-compose.yml` run the `examples/django_demo`
> project shell with env-driven production settings
> (`demo_project.production_settings`) — **not** the synthetic demo
> settings, which have `DEBUG = True` and a published secret key and must
> never be deployed.

## Option A: Docker (single container, SQLite)

Suits one small school on one host. SQLite lives on a named volume;
there is one web container and no separate database/cache service.

```bash
# 1. Generate a secret key (store it in your platform's secret store):
python3 -c "import secrets; print(secrets.token_urlsafe(50))"

# 2. Put real values in docker-compose.yml's environment (or a local
#    .env / your platform's env settings). The app refuses to start
#    while DJANGO_SECRET_KEY is a change-me placeholder.
#    Set DJANGO_ALLOWED_HOSTS to your hostname.

# 3. Build and run:
docker compose up --build -d

# 4. Create the first staff login:
docker compose exec web python examples/django_demo/manage.py createsuperuser
```

Then open `http://localhost:8000/eduassess/` (behind HTTPS in real use —
see below), log in, and set branding/layout on the **School settings**
page. Migrations run automatically on container start
(`EDUASSESS_RUN_MIGRATIONS=0` disables that; see scaling notes).

Without compose: `docker build -t eduassess .` then
`docker run -e DJANGO_SECRET_KEY=... -e DJANGO_ALLOWED_HOSTS=... -v eduassess-data:/data -p 8000:8000 eduassess`.

## Option B: Render / Railway / similar PaaS

Generic steps (exact dashboard labels vary by platform):

1. Create a **web service** from this repo, using the `Dockerfile`
   (both platforms auto-detect it), or a Python service with build
   command `pip install ".[django,deploy]"` and start command
   `gunicorn demo_project.wsgi:application --bind 0.0.0.0:$PORT`
   (with `PYTHONPATH=examples/django_demo:.` and
   `DJANGO_SETTINGS_MODULE=demo_project.production_settings`).
2. Set the environment variables from the table below — at minimum
   `DJANGO_SECRET_KEY` (real value, platform secret store) and
   `DJANGO_ALLOWED_HOSTS` (your `*.onrender.com` / `*.up.railway.app`
   hostname plus any custom domain). The platform usually injects
   `PORT`; the image honours it.
3. **Persistence:** the container filesystem is ephemeral on most PaaS
   free tiers. Either attach a persistent disk/volume mounted at
   `/data` (SQLite), or — better beyond a trial — use the platform's
   managed Postgres with your own Django settings (see scaling).
   Without one of these, every redeploy loses the database.
4. Run migrations as the platform's release/pre-deploy command if it
   offers one (`python examples/django_demo/manage.py migrate`), and
   set `EDUASSESS_RUN_MIGRATIONS=0` on the web service. With a single
   instance the default migrate-on-start is fine.
5. Create a staff user via the platform shell/one-off job:
   `python examples/django_demo/manage.py createsuperuser`.
6. Static files: `collectstatic` runs at image build into
   `/app/staticfiles`, but gunicorn does not serve them. The staff
   pages work without static assets; the Django admin will be unstyled
   until you serve `/static/` from a proxy/CDN or add WhiteNoise in
   your own project settings.

## Option C: VPS (your own server)

1. Install Python 3.12+ (or Docker and use Option A behind a proxy).
2. Clone, create a virtualenv, `pip install ".[django,deploy]"`.
3. Set the environment variables below in a systemd unit or `.env`
   file readable only by the service user.
4. `python examples/django_demo/manage.py migrate` and
   `... collectstatic` with
   `DJANGO_SETTINGS_MODULE=demo_project.production_settings`.
5. Run gunicorn under systemd, bound to localhost, and put
   nginx/Caddy in front for TLS and `/static/`:
   `gunicorn demo_project.wsgi:application --bind 127.0.0.1:8000 --workers 2`.
6. Schedule backups (below) with cron/systemd timers.

## Environment variables

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `DJANGO_SECRET_KEY` | **Yes** | — (refuses to start) | Django secret key. Generate a fresh one; never commit it. Rotating it invalidates sessions and guardian-link signatures. |
| `DJANGO_ALLOWED_HOSTS` | Yes in practice | `localhost,127.0.0.1` | Comma-separated hostnames the site answers to. |
| `DJANGO_DEBUG` | No | `0` | `1` only for local troubleshooting. Never in production. |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | No | empty | Comma-separated `https://...` origins, if you serve from multiple domains. |
| `PORT` | No | `8000` | Port gunicorn binds (platforms inject this). |
| `WEB_CONCURRENCY` | No | `2` | Gunicorn worker count. |
| `EDUASSESS_DB_PATH` | No | `/data/db.sqlite3` | SQLite file (production-settings shell only). |
| `DJANGO_STATIC_ROOT` | No | `/app/staticfiles` | `collectstatic` output directory. |
| `EDUASSESS_RUN_MIGRATIONS` | No | `1` | `0` = don't migrate on container start. |
| `EDUASSESS_SCHOOL_NAME` | No | `School` | Initial school name; branding saved on the school-settings page wins. |
| `DJANGO_LANGUAGE_CODE` / `DJANGO_TIME_ZONE` | No | `en` / `UTC` | UI language (English only today — see [Localisation](localisation.md)) and timezone. |
| `EDUASSESS_HEALTHCHECK_KEY` | No | unset | Read-scoped API key for a real container healthcheck (below). |
| `EDUASSESS_CACHE_TIMEOUT` | No | `300` (Django setting) | Broadsheet/analytics cache seconds; `0` disables storing. Set as a Django setting in your own project. |
| `EDUASSESS_AI_API_KEY` | No | unset | AI provider key. Without it (or without a model) the deterministic **mock** provider is used and comments are labelled `mock`. Never put this in settings/code/chat. |
| `EDUASSESS_AI_MODEL` | With key | unset | Provider model name. |
| `EDUASSESS_AI_BASE_URL` | No | provider default | OpenAI-compatible base URL. |
| `EDUASSESS_AI_TIMEOUT` / `EDUASSESS_AI_MAX_RETRIES` | No | core defaults | Provider timeout (seconds) / extra attempts. |

Django-settings-only options (in your own project's `settings.py`, not
env vars): `EDUASSESS_BRANDING` and `EDUASSESS_REPORT_LAYOUT` dicts
(branding/layout defaults under the school-settings page values),
`EDUASSESS_AI_STYLE`, `EDUASSESS_AI_LANGUAGE`,
`EDUASSESS_AI_MONTHLY_CALL_CAP`, grading/domain/promotion settings, and
notification-channel flags. See [Django integration](django.md).

## HTTPS and guardian links

- **Serve over HTTPS.** Staff logins, scores and report cards are
  sensitive. The production settings already set Secure session/CSRF
  cookies and trust `X-Forwarded-Proto` from a TLS-terminating proxy
  (Render/Railway/nginx/Caddy). Terminate TLS at the platform/proxy;
  don't expose gunicorn directly to the internet.
- **Guardian links are bearer credentials.** Anyone holding a guardian
  URL can view that student's approved report until it expires or is
  revoked. HTTPS keeps the token out of transit snooping; the pages
  already send `Cache-Control: no-store`, `X-Robots-Tag: noindex` and
  `Referrer-Policy: no-referrer`. Issue short expiries, revoke when a
  link is shared too widely, and remember only the token hash is stored.
- Rotating `DJANGO_SECRET_KEY` invalidates outstanding guardian links
  (they are signed) — reissue them after a rotation.

## Health checks

`GET /eduassess/api/health/` returns version, `db_ok`, AI-key presence
(never the key) and headline counts — but it requires a staff session
or a read-scoped API key, like the rest of the API. The image
`HEALTHCHECK` (`deploy/healthcheck.py`) therefore works two ways:

- **With `EDUASSESS_HEALTHCHECK_KEY`** set to a read-scoped API key
  (create one on the staff API-keys page): real check, healthy only on
  HTTP 200.
- **Without a key:** HTTP 403 (the auth gate answering) counts as
  healthy. That proves the process is up and routing, **not** that the
  database is reachable. Treat it as liveness only.

## Backups

Two layers, both needed:

1. **EduAssess JSON backup** (portable, secrets excluded):
   ```bash
   python examples/django_demo/manage.py export_backup --output /data/backup-$(date +%F).json
   ```
   Schedule it daily (cron/systemd timer/platform job) and copy the
   file off the host. It contains students, scores, comments,
   attendance, domains, remarks, promotions, school settings
   (including branding/layout) and the audit log — but **not** API
   keys, guardian-link hashes, notification recipients or user
   accounts/passwords. Restore is dry-run by default:
   `python examples/django_demo/manage.py import_backup <file>` then
   re-run with `--apply` after reviewing the report.
2. **Database backup** (for full recovery incl. users): copy the
   SQLite file while the app is stopped (or use `sqlite3 .backup`), or
   your platform's Postgres backups. Test a restore before you need it.

## Scaling caveats (read before growing)

- **SQLite + one container** is the shipped default. It is fine for a
  single school's staff traffic, but concurrent writers serialise.
  Beyond that, run your own Django project with Postgres (add
  `psycopg`) — EduAssess models/migrations are database-agnostic.
- **Cache:** broadsheet/analytics are cached in Django's cache under
  versioned keys, invalidated when scores/settings change. The default
  LocMem cache is per-process: with multiple gunicorn workers a version
  bump in one worker doesn't reach the others (entries still expire by
  `EDUASSESS_CACHE_TIMEOUT`, default 300s). For multiple workers or
  replicas, configure a shared Redis/Memcached cache in your settings.
- **Migrations on start** race if several replicas boot together; run
  migrations once as a release step and set
  `EDUASSESS_RUN_MIGRATIONS=0` (above).
- **Static files** need a proxy/CDN or WhiteNoise (above); gunicorn
  serves only the app.
- **Notifications are not sent by EduAssess.** The outbox records
  queued messages; a school must wire its own email/SMS/WhatsApp sender
  to drain it. Nothing in this deployment sends mail or messages.
- **AI comments** still require teacher approval before printing or
  reaching guardians, whatever provider is configured. With no key the
  mock provider is used and labelled as such.
