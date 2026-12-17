# Django integration

v0.2 adds `eduassess_django`, a reusable Django app layer over the
zero-dependency core: models, admin, and staff views for CSV import,
results, the AI comment approve flow, and report-card PDFs. The core
package does not depend on Django; install the extra only if you use
this layer.

> **Honest status:** this layer is new in v0.2 and has no live school
> users yet. Django layer: verified locally with Django 5.2.20 (system checks clean, migration matches models, end-to-end smoke test in an in-memory database). The
> core test suite runs without Django installed, and core behaviour
> (grading, CSV, AI safeguards) is tested there. Treat the Django
> layer as early software: try it on synthetic data first, and report
> problems via GitHub issues.

## Install

```bash
pip install ".[django]"   # core + Django>=5.0,<6.0
```

## Add to your project

In `settings.py`:

```python
INSTALLED_APPS = [
    # ...
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "eduassess_django",
]
```

In your project's `urls.py`:

```python
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("eduassess/", include("eduassess_django.urls")),
    # ...
]
```

Then create the tables:

```bash
python manage.py migrate
```

## What you get

- **Admin** — the app's models are registered in the Django admin for
  inspection and correction by staff.
- **CSV import view** — upload results in the core CSV format (one row
  per student–subject; see [Quickstart](quickstart.md#csv-format)).
  Invalid rows are rejected with the offending line identified rather
  than partially imported in silence.
- **Results views** — ranked results computed by the core gradebook
  using your configured CA/exam weighting and grade bands. Example
  bands remain examples: configure your school's own scale.
- **AI comment approve flow** — request a draft comment, then approve,
  edit-and-approve, or reject it. A comment stays `pending` until a
  teacher acts, exactly as in the core `CommentWorkflow`; unapproved
  text is not shown on report cards. The audit trail (suggestion vs
  approved text, who acted) is stored with the record.
- **Report PDF view** — download a student's report card as a PDF
  (core `eduassess.pdf_report.render_report_card_pdf`), including the
  teacher-approved comment when one exists.

## Permissions

Views require a logged-in staff user. Anonymous visitors and
non-staff accounts cannot import results, view results, request or
approve AI comments, or download report PDFs through these views.
Create staff accounts with Django's usual user management, and only
give staff status to people who should see student results. The
Django admin keeps its own staff/superuser rules on top of this.

## Settings and environment

AI provider configuration is read from the environment, the same as
the core — do not put keys in `settings.py`:

```bash
export EDUASSESS_AI_API_KEY="..."   # required for a real provider
export EDUASSESS_AI_MODEL="..."     # required: model name
export EDUASSESS_AI_BASE_URL="https://api.openai.com/v1"  # optional
```

With no key/model set, AI features report an honest not-configured
state in the UI; grading, CSV import, results, and report PDFs keep
working, and no fake comment is substituted. What is sent to a
provider (subject totals, grades, average, position — never names or
IDs) and the other safeguards are documented in
[AI safety](ai-safety.md).

## Testing notes

- Core: `python3 -m unittest discover -s tests -v` — runs with no
  Django installed.
- Django layer: verified locally with Django 5.2.20 (checks, migrations, smoke test)
  (`python manage.py check` in a project that includes the app).
- Before using real student data, run through import → results →
  comment approval → PDF with synthetic data in your own project,
  and confirm your staff permissions behave as expected.
