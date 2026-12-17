# EduAssess Django demo (synthetic data only)

A runnable demo of the `eduassess_django` app: staff results pages,
broadsheet, subject analytics, a staff JSON API, teacher-gated AI
comment approval, and bulk report-card ZIP download.

> **Warning — demo only.** This project runs with `DEBUG = True` and a
> hard-coded, published `SECRET_KEY`. Never deploy it, never reuse that
> key, and never put real student data in it. Everything seeded here
> is synthetic and labelled as such.

## Run it

From a clone of the repository (no package install needed — the demo
settings add the repo root to `sys.path`; you only need Django):

```bash
cd examples/django_demo
pip install django
python manage.py migrate
python manage.py seed_demo        # synthetic data; safe to re-run
python manage.py createsuperuser  # your own staff login for the demo
python manage.py runserver
```

Then open <http://127.0.0.1:8000/> and log in with the superuser you
created. You will land on the staff results page.

## What the seed creates

- 1 synthetic class, 3 synthetic students (`SYNTH-001` … `SYNTH-003`),
  3 subjects, scores for Term 1 and Term 2 of session `2026/2027`.
- One teacher-approved synthetic comment (for `SYNTH-001`, Term 1) and
  one pending synthetic comment (for `SYNTH-002`, Term 1).
- A `synthetic_demo_teacher` user with an unusable password, used only
  to attribute the approved comment. It cannot log in.

Re-running `seed_demo` updates the same rows; counts do not grow.

## Things to try

- **Results / Broadsheet / Analytics** pages, filtering by
  session `2026/2027`, term `Term 1` or `Term 2`, and class.
- **Bulk ZIP** on the broadsheet page (Term 1): the ZIP contains one
  PDF (only `SYNTH-001` has an approved comment) plus `manifest.json`
  listing the other students as skipped. Pending comments never print.
- **JSON API** (staff session required; anonymous/non-staff get
  `403` JSON, no login redirect):
  - `GET /eduassess/api/results/?term=Term%201&session=2026/2027`
  - `GET /eduassess/api/broadsheet/?term=Term%201&session=2026/2027`
  - `GET /eduassess/api/analytics/?term=Term%201&session=2026/2027`
- **Comment flow**: open a student, generate a suggestion (mock
  provider unless a real provider key is set in the environment —
  never paste a key into code or chat), then approve/edit/reject it.
  Only approved text appears on report cards.

The demo database is a local `db.sqlite3` file next to `manage.py`
(override the path with the `EDUASSESS_DEMO_DB` environment variable).
Delete it and re-run `migrate` + `seed_demo` to start over.
