# JSON API (Django layer)

New in v0.3; transcript and promotions endpoints added in v0.4. Read-only JSON endpoints over the same core computations
as the HTML pages. No Django REST Framework dependency — plain
`JsonResponse` views in `eduassess_django`.

## Authentication

Staff session cookie only (the same login as the HTML pages). There is
no token auth, pagination, or write endpoint yet.

- Anonymous or non-staff requests receive **403** with a JSON body:
  `{"error": "authentication required"}` or
  `{"error": "staff access required"}`. The API never redirects to a
  login page.
- Staff users (`is_staff=True`) get `200` JSON.

## Endpoints

All accept optional query parameters `?term=&session=&class_id=`
(`class_id` is the `SchoolClass` primary key). Mounted under wherever
you include `eduassess_django.urls`, e.g. `/eduassess/`.

### `GET api/results/`

Ranked results for the selected term/session/class.

```json
{
  "term": "Term 1",
  "session": "2026/2027",
  "class_id": null,
  "summary": {"students": 3, "class_average": 58.45,
              "highest_average": 77.67, "lowest_average": 39.67},
  "results": [
    {"student_id": "SYNTH-001", "name": "...", "class_name": "...",
     "term": "Term 1", "session": "2026/2027", "total": 233.0,
     "average": 77.67,
     "position": 1,
     "subjects": [{"subject": "Mathematics", "total": 82.0,
                   "grade": "A"}]}
  ]
}
```

(Example values are from the synthetic demo seed.)

### `GET api/broadsheet/`

The students × subjects matrix: `{"subjects": [...], "rows": [...]}` —
see [broadsheet-and-analytics.md](broadsheet-and-analytics.md) for the
row shape. Missing subjects are absent keys, never zeros.

### `GET api/analytics/`

Per-subject statistics keyed by subject name: `count`, `mean`,
`median`, `minimum`, `maximum`, `pass_rate` (percent), and
`distribution` across the configured grade bands.

### `GET api/transcript/<pk>/`

Cumulative transcript for one student across all recorded
terms/sessions: `{"transcript": {"student_id", "name", "entries":
[{"session", "term", "class_name", "subjects", "average",
"position"}], "cumulative_average"}}`. The cumulative average is
weighted by subjects taken per term; terms with no recorded scores
have `"average": null` and contribute nothing.

### `GET api/promotions/?term=&session=&class_id=`

Stored promotion decisions for the period: student, decision
(`promoted` / `not_promoted` / `review`), reasons, average, failed
subjects, `finalized` flag and who finalized it. Draft (unfinalized)
decisions are included and labelled as such; only finalized
decisions print on report cards. See
[report-card-domains.md](report-card-domains.md).

## Trying it

The demo project seeds synthetic data and mounts everything:

```bash
cd examples/django_demo
pip install django
python manage.py migrate
python manage.py seed_demo        # synthetic data only, idempotent
python manage.py runserver
```

Then log in as a staff user you create (`createsuperuser`) and visit
`/eduassess/api/results/`. The demo settings are intentionally
insecure (DEBUG on, published demo key) and labelled as such — never
deploy them.
