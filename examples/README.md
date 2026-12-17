# Examples

Everything here uses **synthetic data only** — invented students,
labelled as such. There are no live school users of this project
yet; these examples exist so you can evaluate it safely. Never put
real student data in the demo.

## `synthetic_students.csv`

A tiny students/scores file in the import format: 2 synthetic
students (`SYN-001`, `SYN-002`), 3 subjects each, with
`term,session` columns (`Demo Term`, `Demo Session`).

From the repository root, try it with the CLI (zero dependencies,
Python 3.10+):

```bash
# Dry-run validation: list row errors, import nothing
python3 -m eduassess validate-csv --input examples/synthetic_students.csv

# Class broadsheet (students x subjects) as CSV
python3 -m eduassess broadsheet --input examples/synthetic_students.csv

# Subject analytics as JSON
python3 -m eduassess analytics --input examples/synthetic_students.csv

# Bulk report-card ZIP (see note below)
python3 -m eduassess bulk-reports \
  --input examples/synthetic_students.csv \
  --output /tmp/report-cards.zip
```

Note on `bulk-reports`: only students with a **teacher-approved**
comment get a PDF. Without `--comments-json` (a JSON mapping of
`student_id` to `{"approved_text": ..., "teacher": ...}`), the ZIP
contains `manifest.json` listing everyone as skipped, with reasons.
That is the approval gate working as designed, not an error.

`broadsheet`, `analytics`, and `bulk-reports` also accept
`--term TERM` to filter by the CSV's term values.

## CLI demo and evaluation (no files needed)

```bash
python3 -m eduassess demo   # synthetic data, labelled mock AI provider
python3 -m eduassess eval   # 24 synthetic cases vs the mock provider
python3 -m eduassess eval --report eval-report.md   # markdown report
```

The eval numbers describe the mock provider and the safety checks —
not any real model's quality. See [../FAQ.md](../FAQ.md).

## `django_demo/` — runnable Django demo

A demo project wiring up the `eduassess_django` app: staff results
pages, broadsheet, subject analytics, staff JSON API,
teacher-gated AI comment approval, and bulk report-card ZIP
download. Full walkthrough: [django_demo/README.md](django_demo/README.md).

> **Demo only.** It runs with `DEBUG = True` and a hard-coded,
> published `SECRET_KEY`. Never deploy it, never reuse that key,
> and never put real student data in it.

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
created. The seed creates 1 synthetic class, 3 synthetic students
(`SYNTH-001` … `SYNTH-003`), 3 subjects, Term 1 and Term 2 scores
for session `2026/2027`, one teacher-approved synthetic comment,
and one pending one — so you can see that pending comments never
print (the bulk ZIP contains one PDF plus a manifest). AI comment
generation uses the mock provider unless a real provider key is set
in the environment (`EDUASSESS_AI_*`; never paste a key into code or
chat). The demo database is a local `db.sqlite3` next to
`manage.py`; delete it and re-run `migrate` + `seed_demo` to start
over.

## Where next

- [Documentation index](../docs/index.md)
- [Quickstart](../docs/quickstart.md) — CSV format and Python API
- [FAQ](../FAQ.md) — honest status: no live users, mock AI by
  default, recorded-only notifications
