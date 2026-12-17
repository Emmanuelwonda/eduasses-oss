# JSON API (Django layer)

New in v0.3; transcript/promotions in v0.4, generate-comment and
AI usage in v0.5, API keys + pagination/search in v0.6. JSON
endpoints over the same core computations as the HTML pages. No
Django REST Framework dependency — plain `JsonResponse` views in
`eduassess_django`.

## Authentication

Two ways in:

- **Staff session cookie** (the same login as the HTML pages).
  Session-authenticated POSTs keep CSRF protection.
- **API key** — `Authorization: Bearer eak_...` or `X-Api-Key:
  eak_...`. Keys are created by staff on the API keys page, shown
  once, stored only as a hash, and revocable. Scopes: `read`
  (results/broadsheet/analytics/transcript/promotions/ai-usage) and
  `generate` (also `POST api/students/<pk>/generate-comment/`;
  generate implies read). Key actions audit as `api-key:<name>`.

Anonymous, non-staff, bad/revoked-key, or wrong-scope requests
receive **403** JSON (`authentication required`, `staff access
required`, or `insufficient scope`). The API never redirects to a
login page. Guardian-link issue/revoke API endpoints are
staff-session only — API keys cannot mint guardian links.

## Endpoints

All accept optional query parameters `?term=&session=&class_id=`
(`class_id` is the `SchoolClass` primary key). Mounted under wherever
you include `eduassess_django.urls`, e.g. `/eduassess/`.

### `GET api/results/`

Ranked results for the selected term/session/class. Supports
`?q=` search (student id/name/class, case-insensitive) and
`page`/`per_page` pagination (per_page capped at 100; invalid
values return 400). Response keeps the original keys and adds
`pagination` metadata (`page`, `per_page`, `total`, `total_pages`,
`has_next`, `has_previous`); `summary` always covers the whole
cohort, not just the page.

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
have `"average": null` and contribute nothing. Since 1.5.0, when
subjects carry credit units, entries also carry
`"gpa"`/`"credit_units"`/`"quality_points"` and the transcript
`"cgpa"`/`"total_credit_units"` (absent otherwise).

### `GET api/interventions/?term=&session=&class_id=` (1.5.0)

Staff/API-key only — never guardian-visible. The
intervention/remedial list: `{"interventions": {"term", "session",
"rules", "students_assessed", "flagged", "flags": [{"student_id",
"name", "class_name", "reasons": [{"code", "message", "detail"}],
"denominators"}]}}`. Reason codes: `core_below_pass`,
`declining_trend`, `attendance_risk`. See
[components-gpa-interventions-class-lists.md](components-gpa-interventions-class-lists.md).

### `GET api/gpa-summary/?term=&session=&class_id=` (1.5.0)

Semester GPA per student plus the class summary, with credit-unit
denominators and excluded (unit-less) subjects named:
`{"gpa_summary": {"has_credit_units", "scale_is_example", "rows",
"summary"}}`. With no credit units configured,
`has_credit_units` is false and GPAs are `null`, never 0.

### `GET api/promotions/?term=&session=&class_id=`

Stored promotion decisions for the period: student, decision
(`promoted` / `not_promoted` / `review`), reasons, average, failed
subjects, `finalized` flag and who finalized it. Draft (unfinalized)
decisions are included and labelled as such; only finalized
decisions print on report cards. See
[report-card-domains.md](report-card-domains.md).

### `POST api/students/<pk>/generate-comment/`

Generate a pending AI comment suggestion for one student. Form fields:
`term`, `session`, optional `style`
(`concise`/`detailed`/`encouraging`) and `language` (BCP-47 code;
only English is tested). Success is `201` with the suggestion's
provenance (`provider`, `prompt_version`, `style`, `language`,
`usage` — token/cost values are `null` when the provider reported
none). The suggestion is still `pending` and cannot print until a
teacher approves it. AI failures return `503` with
`{"error": ..., "code": ...}` where `code` is one of
`not_configured`, `auth`, `rate_limit`, `timeout`,
`invalid_response`, `monthly_cap_exceeded`. Invalid style/language
returns `400`. CSRF applies, as with the HTML views.

### `GET api/ai-usage/`

This month's real-provider usage: `{"ai_usage": {"month", "calls",
"monthly_cap", "remaining", "prompt_tokens", "completion_tokens",
"total_tokens", "cost_usd", "prompt_version"}}`. Token/cost totals
sum only provider-reported values and are `null` when nothing was
reported. Mock suggestions never count. See
[ai-provider-setup.md](ai-provider-setup.md).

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
