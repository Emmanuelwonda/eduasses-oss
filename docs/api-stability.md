# API stability (v1.0.0)

EduAssess OSS 1.0.0 freezes the **code/API surface** described below.
"Stable" means: within the 1.x series, the names, commands, endpoints,
response keys, and configuration names listed here will not be removed,
renamed, or given incompatible meanings. Additions (new names, new
optional flags, new JSON keys) may appear in minor releases; see
"Semantic versioning and deprecation policy" below.

What 1.0.0 does **not** claim:

- It is not a claim of real-provider AI evaluation. The bundled
  evaluation is synthetic/mock and stays labelled as such; a
  real-provider evaluation is post-1.0 work.
- It is not a claim of pilot users or adoption. No users are claimed.
- It does not make the experimental/internal surface below stable.

Supported platform for the frozen surface: Python >= 3.10 for the
zero-dependency core; the Django layer targets Django >= 5.0, < 6.0
(the `django` extra). Dropping a Python or Django version is a major
change (see policy below).

## Stable surface

### 1. Core Python API: `eduassess.__all__`

The frozen import surface is exactly the names in
`eduassess.__all__`, imported from the top-level package
(`from eduassess import weighted_total`). At 1.0.0 those 56 names are:

- Version/prompt: `__version__`, `PROMPT_VERSION`
- AI comments: `AIError`, `CommentWorkflow`, `MockProvider`,
  `MonthlyCallCap`, `OpenAICompatibleProvider`, `ProviderUsage`
- Broadsheet/analytics: `broadsheet`, `export_broadsheet_csv`,
  `render_broadsheet_html`, `student_progress`, `subject_analytics`
- Bulk reports: `BulkEntry`, `build_bulk_report_zip`
- Branding/layout: `SchoolBranding`, `ReportLayout`, `contrast_ratio`,
  `best_text_colour`, `contrast_warning`
- Gradebook: `class_summary`, `grade_for`, `rank_students`,
  `weighted_total`
- Report PDF: `render_report_card_pdf` (returns PDF `bytes` starting
  with `%PDF`)
- Models: `EXAMPLE_BANDS`, `GradeBand`, `GradingConfig`, `Student`,
  `SubjectScore`
- Report-card domains: `AttendanceSummary`, `DomainConfig`,
  `DomainRating`, `PromotionDecision`, `PromotionRules`, `Remark`,
  `ReportCardExtras`, `evaluate_promotion`
- Transcript: `build_transcript`
- XLSX: `write_xlsx`, `read_xlsx`, `import_students_xlsx`,
  `validate_students_xlsx`, `export_students_xlsx`,
  `export_results_xlsx`, `export_broadsheet_xlsx`
- Security helpers: `FixedWindowRateLimiter`, `RateLimitResult`,
  `RedactingFilter`, `check_upload_size`, `escape_csv_cell`,
  `escape_csv_row`, `redact_text`, `retention_cutoff`, `safe_filename`,
  `validate_zip_entries`

Also stable, as behaviour of the names above:

- Documented signatures: required positional parameters keep their
  order and meaning; new parameters, if any, are added with defaults
  (keyword-only where practical).
- Documented return shapes: e.g. `class_summary` returns
  `{"students", "class_average", "highest_average", "lowest_average"}`;
  `broadsheet` returns `{"subjects", "rows"}` with row keys
  `student_id`, `name`, `class_name`, `term`, `session`, `scores`,
  `grades`, `total`, `average`, `position` (a subject a student did
  not take is an absent key, never a fabricated 0);
  `subject_analytics` values have `count`, `mean`, `median`,
  `minimum`, `maximum`, `pass_rate`, `distribution`;
  `build_transcript(...).to_dict()` has `student_id`, `name`,
  `entries` (each `session`, `term`, `class_name`, `subjects`,
  `average`, `position`), `cumulative_average`.
- The teacher-approval gate: a `CommentWorkflow` suggestion stays
  `pending` with no usable approved text until `approve(teacher)` is
  called; `require_approved_text()` raises before approval. This
  safety behaviour will not be weakened in 1.x.
- `escape_csv_cell` formula-injection escaping (trigger-leading
  strings gain a leading `'`; non-strings pass through unchanged).
- `EXAMPLE_BANDS` is an example configuration only. The name is
  stable; it makes no claim to match any examination body's scale,
  and schools must configure their own bands.
- `PROMPT_VERSION` the name is stable and every suggestion records
  it, but its **value** may change in a minor release when the prompt
  changes — that is what it is for. Do not hard-code the string.

Objects returned by stable functions (for example the ranked results
from `rank_students`) keep their documented attributes
(`student_id`, `name`, `class_name`, `subjects`, `average`,
`position`, `term`, `session`; each subject has `subject`, `total`,
`grade`). Their import paths are not part of the frozen surface —
see "Experimental/internal" below.

`eduassess_django.__version__` is also stable and always equals
`eduassess.__version__` (enforced by tests).

### 2. CLI: `eduassess` / `python -m eduassess`

The console script `eduassess` and `python -m eduassess` are the same
entry point. Subcommand names, flags, and exit codes are stable:

| Command | Flags | Exit codes |
|---|---|---|
| `demo` | — | 0. Synthetic data, mock AI provider, labelled as such. |
| `eval` | `--json`, `--report FILE.md` | 0 when all synthetic/mock checks pass, 1 otherwise. |
| `broadsheet` | `--input FILE` (required), `--term TERM` | 0; prints broadsheet CSV. |
| `analytics` | `--input FILE` (required), `--term TERM` | 0; prints subject-analytics JSON. |
| `bulk-reports` | `--input FILE`, `--output FILE` (both required), `--comments-json FILE`, `--school NAME`, `--term TERM` | 0 on success; 2 for unreadable/malformed comments JSON. Only students with teacher-supplied approved comments get PDFs. |
| `validate-csv` | `--input FILE` (required), `--json` | 0 valid, 1 row errors found, 2 unreadable file. Dry run: imports nothing. |

`--help`/`-h` works at the top level and on every subcommand and
exits 0. Unknown commands/flags are argparse errors (exit 2).
Machine-readable output keys are stable: `eval --json` summary keys
and the `validate-csv --json` report (`valid`, `rows`, `students`,
`scores`, `errors` with `line`/`message`) only gain keys in 1.x.
Human-readable prose (demo text, help text, error wording) may be
reworded in any release — do not parse it.

The students-CSV input format is stable: header
`student_id,name,class_name,subject,ca_score,exam_score,ca_max,exam_max,term,session`,
with `ca_max`/`exam_max`/`term`/`session` optional. New optional
columns may be added in minor releases; existing columns will not be
renamed or reinterpreted in 1.x.

### 3. Django JSON API

Endpoints are mounted wherever the host includes
`eduassess_django.urls` (examples below assume that mount point is the
root of the shown path). Route paths and URL names
(`app_name = "eduassess"`) for these endpoints are stable. See
[api.md](api.md) for usage; this section freezes the shapes as
implemented in `eduassess_django/views.py`. Where api.md summarises a
shape in shorthand, the wrapped shape below is the contract.

Authentication is stable: staff session cookie, or API key
(`Authorization: Bearer …` / `X-Api-Key: eak_…`) with `read` scope
(generate implies read) for read endpoints and `generate` scope for
generate-comment. Guardian-link issue/revoke are staff-session only;
API keys cannot mint guardian links. Auth failures are JSON, never a
login redirect: `403 {"error": "authentication required"}`,
`403 {"error": "staff access required"}`, or
`403 {"error": "insufficient scope", "code": "insufficient_scope"}`.
Rate limiting returns a generic `429` JSON error. Error bodies always
carry an `error` string; some also carry a stable `code`.

All list-style endpoints accept optional `?term=&session=&class_id=`.

- `GET api/health/` (read) →
  `{"status", "version", "app_version", "db_ok", "ai_configured",
  "counts": {"students", "classes", "pending_approvals"}}`.
  `ai_configured` reports key presence only, never the key; counts
  are `null` (not invented zeroes) when the database cannot be read.
- `GET api/results/` (read; also `?q=`, `page`, `per_page` capped at
  100, invalid values → `400`) →
  `{"term", "session", "class_id", "query", "summary", "results",
  "pagination", …}` where `summary` is the `class_summary` shape over
  the whole cohort, each result is
  `{"student_id", "name", "class_name", "term", "session", "subjects":
  [{"subject", "total", "grade"}], "total", "average", "position"}`,
  and `pagination` is `{"page", "per_page", "total", "total_pages",
  "has_next", "has_previous"}` (also mirrored as top-level aliases).
- `GET api/broadsheet/` (read) →
  `{"term", "session", "class_id", "broadsheet": {"subjects", "rows"}}`
  with the core broadsheet row shape above.
- `GET api/analytics/` (read) →
  `{"term", "session", "class_id", "analytics": {subject: {…}}}`
  with the core subject-analytics value shape above.
- `GET api/transcript/<pk>/` (read) →
  `{"transcript": {"student_id", "name", "entries", "cumulative_average"}}`
  with the core transcript entry shape above; a term with no recorded
  scores has `"average": null`.
- `GET api/promotions/` (read) →
  `{"term", "session", "class_id", "promotions": [ … ]}` where each
  item is `{"student_id", "name", "class_name", "term", "session",
  "decision", "reasons", "average", "failed_subjects", "finalized",
  "decided_by"}`; `decision` is `promoted` / `not_promoted` /
  `review`, and unfinalized drafts are included and labelled via
  `finalized: false`.
- `POST api/students/<pk>/generate-comment/` (generate; form/JSON
  fields `term`, `session`, optional `style`, `language`) → `201`
  `{"id", "student_id", "term", "session", "status", "provider",
  "prompt_version", "style", "language", "usage", "suggestion_text"}`.
  The suggestion is `pending` and cannot print until a teacher
  approves it. AI failures → `503 {"error", "code"}` with `code` one
  of `not_configured`, `auth`, `rate_limit`, `timeout`,
  `invalid_response`, `monthly_cap_exceeded`; invalid input → `400`
  with `code: "invalid_request"`. Token/cost values in `usage` are
  `null` when the provider reported none.
- `GET api/ai-usage/` (read) →
  `{"ai_usage": {"month", "calls", "monthly_cap", "remaining",
  "prompt_tokens", "completion_tokens", "total_tokens", "cost_usd",
  "prompt_version"}}`. Totals sum only provider-reported values and
  are `null` when nothing was reported; mock suggestions never count.
- `POST api/students/<pk>/guardian-links/` (staff session only;
  fields `days`, `label`, `term`, `session`) → `201` guardian-link
  object `{"id", "label", "term", "session", "expires_at",
  "revoked_at", "created_at", "last_accessed_at", "access_count",
  "is_active"}` plus `student_id`, `url` (the signed URL, returned
  once), and the same object nested under `guardian_link`.
  Unknown student → `404 {"error": "student not found"}`.
- `POST api/guardian-links/<link_id>/revoke/` (staff session only) →
  the guardian-link object plus `"revoked": true`. Unknown link →
  `404 {"error": "guardian link not found"}`.

JSON clients must ignore unknown keys: minor releases may add keys,
but will not remove/rename keys, change a value's type, or change the
meaning of existing keys, status codes, or `code` strings in 1.x.
The public guardian report routes (`guardian/<token>/` and
`guardian/<token>/report.pdf`) keep their path shape; every failure
(unknown/expired/revoked token, no approved report) stays a generic
404 that does not distinguish the cases.

### 4. Configuration names: `EDUASSESS_*`

Configuration names are stable in 1.x: a name below will not be
renamed or reinterpreted; a rename, if ever needed, goes through the
deprecation policy with the old name kept working for at least one
minor release. Note the two kinds — only the first group is read
from the process environment by the package itself; the second group
is Django settings (set in the host project's settings module, not
the environment, unless the host maps them itself).

Environment variables read by the core AI provider:

- `EDUASSESS_AI_API_KEY`, `EDUASSESS_AI_BASE_URL`, `EDUASSESS_AI_MODEL`,
  `EDUASSESS_AI_TIMEOUT`, `EDUASSESS_AI_MAX_RETRIES`

Django settings read by `eduassess_django`:

- AI: `EDUASSESS_AI_STYLE`, `EDUASSESS_AI_LANGUAGE`,
  `EDUASSESS_AI_MONTHLY_CALL_CAP`, `EDUASSESS_AI_TIMEOUT`,
  `EDUASSESS_AI_MAX_RETRIES` (settings override the environment
  defaults for timeout/retries)
- Grading/reporting: `EDUASSESS_SCHOOL_NAME`, `EDUASSESS_CA_WEIGHT`,
  `EDUASSESS_EXAM_WEIGHT`, `EDUASSESS_CA_MAX`, `EDUASSESS_EXAM_MAX`,
  `EDUASSESS_GRADE_BANDS`, `EDUASSESS_DOMAIN_TRAITS`,
  `EDUASSESS_PROMOTION_RULES`, `EDUASSESS_BRANDING`,
  `EDUASSESS_REPORT_LAYOUT`
- Access: `EDUASSESS_TEACHER_GROUP`, `EDUASSESS_APPROVER_GROUP`,
  `EDUASSESS_SEPARATION_OF_DUTIES`, `EDUASSESS_REQUIRE_APPROVER_GROUP`
- Limits/retention: `EDUASSESS_MAX_UPLOAD_BYTES`,
  `EDUASSESS_MAX_BACKUP_BYTES`, `EDUASSESS_CACHE_TIMEOUT`,
  `EDUASSESS_RATE_LIMIT_GENERATE`, `EDUASSESS_RATE_LIMIT_GUARDIAN`,
  `EDUASSESS_RATE_LIMIT_API_AUTH_FAILURES`,
  `EDUASSESS_RETENTION_GUARDIAN_DAYS`,
  `EDUASSESS_RETENTION_OUTBOX_DAYS`, `EDUASSESS_RETENTION_AUDIT_DAYS`
- Security headers: `EDUASSESS_SECURITY_HEADERS_ENABLED`,
  `EDUASSESS_CSP`, `EDUASSESS_TRUST_PROXY`
- Notifications: `EDUASSESS_NOTIFICATION_<CHANNEL>_CONFIGURED`
  (e.g. `..._EMAIL_...`, `..._SMS_...`, `..._WHATSAPP_...`) — see
  the recorded-only caveat below; setting it never makes EduAssess
  send anything.

The bundled example/deployment settings additionally read these
environment variables; their names are stable for those example
settings, but they are not read by the reusable app itself:
`EDUASSESS_DB_PATH`, `EDUASSESS_DEMO_DB`, `EDUASSESS_SCHOOL_NAME`,
`EDUASSESS_SECURE_COOKIES`, `EDUASSESS_HSTS_SECONDS`,
`EDUASSESS_HSTS_INCLUDE_SUBDOMAINS`, `EDUASSESS_HSTS_PRELOAD`,
`EDUASSESS_SECURE_SSL_REDIRECT`, `EDUASSESS_SESSION_COOKIE_AGE`,
`EDUASSESS_SESSION_EXPIRE_AT_BROWSER_CLOSE`,
`EDUASSESS_COOKIE_SAMESITE`, `EDUASSESS_LOG_LEVEL`,
`EDUASSESS_HEALTHCHECK_KEY`, `EDUASSESS_RUN_MIGRATIONS`.

Defaults may be tightened for security in a minor/patch release
(announced in the changelog); a default change that would silently
alter grades, rankings, or who can access data is treated as breaking
and waits for a major release.

## Experimental / internal surface

The following may change in any release (with a changelog note when
user-visible). Do not build on them:

- **Underscore names** anywhere (`_private` functions, attributes,
  modules), and anything not listed above.
- **Undocumented modules and submodule import paths**, e.g.
  `eduassess.access`, `eduassess.csv_io`, `eduassess.evaluation`,
  `eduassess.report`, `eduassess.cli` internals, and
  `eduassess_django.services` / `.models` / `.views` functions and
  model fields. Import from `eduassess` (the `__all__` surface)
  instead. The Django app label `eduassess_django`, its migrations,
  and upgrading via `migrate` are supported; direct model-field
  access is not a public API.
- **Template internals**: template file names beyond Django's
  override-by-same-path convention, block names, context variable
  names, CSS classes, and HTML structure of the staff pages and
  rendered report cards. Rendered output may be restyled in minor
  releases; the data on it follows the stable shapes above.
- **Notification outbox (recorded-only)**: EduAssess records
  "report ready" notifications in an outbox and **never sends them**;
  a host must wire its own sender. The outbox row shape, statuses,
  and the `EDUASSESS_NOTIFICATION_<CHANNEL>_CONFIGURED` semantics are
  experimental in 1.x, and no 1.x release will start sending without
  that being an explicit, documented feature.
- **Non-English AI scaffold**: `language` accepts a BCP-47 code and
  `EDUASSESS_AI_LANGUAGE` exists, but only English output is tested.
  Non-English comment quality/wording is experimental, as is the
  template-translation (i18n) scaffold — English is the source
  language and no translation quality is claimed. The teacher
  approval gate applies regardless of language.
- **AI wording and provider behaviour**: suggestion text, mock
  provider output, the synthetic evaluation dataset and its checks,
  and real-provider responses are not stable output. The synthetic/
  mock labels on demo and evaluation output stay; the numbers are
  not a quality claim about any real provider.
- **Exact prose**: help text, demo output, error message wording
  (the JSON `error` string contents, as opposed to `code` values),
  and log lines.

## Semantic versioning and deprecation policy

EduAssess OSS follows [Semantic Versioning](https://semver.org/)
from 1.0.0:

- **MAJOR** (2.0.0): breaking changes to the stable surface —
  removing/renaming a `__all__` name, CLI command/flag, JSON
  endpoint/key/`code`, or `EDUASSESS_*` name; changing documented
  return shapes, exit codes, or status codes incompatibly; dropping
  a supported Python/Django version.
- **MINOR** (1.1.0): backwards-compatible additions — new `__all__`
  names, optional CLI flags, JSON endpoints/keys, configuration
  names, and deprecations (below). A minor release never removes
  stable surface.
- **PATCH** (1.0.1): backwards-compatible bug and security fixes.
  A fix may change behaviour that was plainly a bug or a security
  hole (for example a CSV-escaping or access-control fix) even if
  someone depended on the old behaviour; such changes are called
  out in the changelog.

Deprecation process for stable surface:

1. The replacement (if any) ships first, in a minor release.
2. The deprecated name/flag/key/setting keeps working for **at least
   one full minor release** after the deprecation is announced, and
   is marked deprecated in the changelog and docs; Python-level
   deprecations also emit `DeprecationWarning` where practical
   (CLI/JSON/config deprecations warn via docs/changelog, and via a
   stderr or response-header note where that cannot break parsers).
3. Removal happens only in the next **major** release.

Experimental/internal surface (above) is exempt: it may change or be
removed in a minor release, with a changelog note when user-visible.
Security fixes are exempt from the waiting period but not from the
changelog note.

## Version single-sourcing

`eduassess.__version__` in `eduassess/__init__.py` is the single
source of truth for the package version. `pyproject.toml` declares
`dynamic = ["version"]` with
`version = { attr = "eduassess.__version__" }` under
`[tool.setuptools.dynamic]`, so the distribution version is read
from that attribute at build time — there is no second version
string to bump in `pyproject.toml`.

`eduassess_django.__version__` deliberately remains a literal string
in `eduassess_django/__init__.py` (that module imports nothing, so
the Django package stays importable without Django and without
pulling in the core). It must be bumped in the same commit as
`eduassess.__version__`; `tests/test_v10_compat.py` (and the older
packaging tests) assert the two are equal and that `pyproject.toml`
still points at `eduassess.__version__`, so a missed bump fails the
test suite instead of shipping mismatched versions.

To cut a release: bump `__version__` in both `__init__.py` files,
update the changelog, run the full test suite and the synthetic/mock
evaluation, and build the sdist/wheel to confirm the distribution
version matches.

## Additions in 1.1.0 (additive)

1.1.0 is a minor release: everything frozen above is unchanged, and
the following are **added** to the stable surface from 1.1.0:

- Nine `eduassess.__all__` names: `TEMPLATE_PROVIDER`,
  `TEMPLATE_VERSION`, `CommentTemplates`,
  `DEFAULT_COMMENT_TEMPLATES`, `TemplateComment`,
  `generate_template_comment`, `verification_code_for_result`,
  `normalize_verification_code`, `verify_report_code`.
- Renderer keyword `verification_code=` on the HTML/PDF report
  renderers and `verification_secret=` / `BulkEntry.verification_code`
  on the bulk ZIP builder (manifest shape unchanged). Note the new
  default: reports now print a verification-code line unless
  `verification_code=False`/`""` is passed.
- Django: `TeacherAssignment` model + migration `0009`; settings
  `EDUASSESS_ENFORCE_TEACHER_SCOPE` (default off),
  `EDUASSESS_COMMENT_TEMPLATES`, `EDUASSESS_VERIFICATION_SECRET`,
  `EDUASSESS_RATE_LIMIT_VERIFY`; pages `bulk-generate/` and
  `verify-report/`; API endpoints `POST api/bulk-generate-comments/`
  and `POST api/verify-report/`; `source` field (`ai`/`template`,
  default `ai`) on comment generation; `bulk_generate_comments`
  management command; additive `teacher_assignments` backup section
  (older backups without it still restore).

## Additions in 1.2.0 (additive)

1.2.0 is a minor release: everything frozen above and the 1.1.0
additions are unchanged, and the following are **added** to the
stable surface from 1.2.0:

- Django models `AttendanceRecord`, `StudentSubjectRegistration`
  and `PromotionRecord` + migration `0010`; pages
  `attendance-register/` (+ `attendance-register.csv`),
  `subject-registration/`, `promotion-batch/` and
  `term-rollover/`; API endpoint `api/subject-registrations/`
  (GET staff/read-or-generate key, POST staff-session only);
  management commands `promotion_batch` and `term_rollover`
  (both dry-run by default, `--apply` to write).
- Behaviour additions, all opt-in by data existing: report-card
  attendance derives from daily register records only when no
  explicit term summary exists (explicit summary wins); results,
  broadsheet, analytics and reports count only registered
  subjects only when registrations exist for that student/period
  (otherwise pre-1.2 behaviour); import dry-runs gain an additive
  `warnings` list for unregistered-subject scores (validity
  unchanged).
- Additive backup sections `attendance_records`,
  `subject_registrations` and `promotion_records` (older backups
  without them still restore).

## Additions in 1.3.0 (additive)

1.3.0 is a minor release: everything frozen above and the
1.1.0/1.2.0 additions are unchanged, and the following are
**added** to the stable surface from 1.3.0:

- Core modules `eduassess.awards` (`Award`, `StudentAverage`,
  `SubjectAwardEntry`, attendance-record input type, `AWARD_KINDS`,
  `overall_top`, `subject_best`, `most_improved`,
  `perfect_attendance`), `eduassess.simulator`
  (`AssessmentWeights`, `SimulationResult`,
  `simulate_grade_boundaries`, `simulate_weights` — pure, writes
  nothing) and `eduassess.certificates`
  (`render_certificate_html`, `render_certificate_pdf`), all
  exported from `eduassess.__all__`.
- Django `ModerationRecord` model + migration `0011`; pages
  `moderation/`, `awards/` (+ `awards/certificate/`,
  `awards/certificate.pdf`, `awards/certificates.zip`),
  `simulator/` and `class-comparison/`
  (+ `class-comparison.csv`); API endpoints `api/moderations/`
  (GET list, POST propose staff-session),
  `api/moderations/<id>/decide/` (approve/reject/reverse) and
  `api/simulator/` (preview only, writes nothing).
- Additive result markers, present only when moderated:
  `"moderated": true` per subject and `"moderated_subjects"` in
  API results, `moderated_subjects` on broadsheet rows.
- Additive backup section `moderation_records` (older backups
  without it still restore; restore never re-applies marks).

## Additions in 1.4.0 (additive)

1.4.0 is a minor release: everything frozen above and the
1.1.0/1.2.0/1.3.0 additions are unchanged, and the following are
**added** to the stable surface from 1.4.0:

- Core module `eduassess.comment_analytics`
  (`edit_similarity`, `summarise_comment_quality` — pure,
  zero-dependency, no student identifiers accepted or returned),
  exported from `eduassess.__all__`. Rate denominators are decided
  comments (approved + edited + rejected); rates are `None`, never
  0, when nothing is decided; unknown sources bucket as `other`.
- Django guardian portal with staff-linked accounts (no
  self-signup; host provides login), result-release scheduling
  (no release row means released; unrelease withdraws guardian
  visibility without deleting data), audience/window
  announcements with recorded-only outbox notifications, and the
  staff `comment-analytics/` page. Signed guardian links are
  unchanged.
- Additive backup sections for guardian account links, release
  settings and announcements (older backups without them still
  restore; secrets remain excluded).

## Additions in 1.5.0 (additive)

1.5.0 is a minor release: everything frozen above and the
1.1.0/1.2.0/1.3.0/1.4.0 additions are unchanged, and the following
are **added** to the stable surface from 1.5.0:

- Core modules `eduassess.components` (`AssessmentComponent`,
  `DerivedCA`, `derive_ca_total`, `validate_components`,
  `components_from_dicts`), `eduassess.gpa` (`GradePointBand`,
  `EXAMPLE_GRADE_POINT_SCALE` — a labelled example 5.0 scale,
  `CourseResult`, `semester_gpa`, `cumulative_gpa`,
  `class_gpa_summary`, `grade_points_for`), `eduassess.intervention`
  (`InterventionRules`, `EXAMPLE_INTERVENTION_RULES` — labelled
  example thresholds, `flag_interventions`) and
  `eduassess.class_lists` (`ClassListStudent`, `order_class_list`,
  `render_class_list_html`, `render_class_list_pdf`), all pure and
  zero-dependency, exported from `eduassess.__all__`. Missing CA
  components are excluded and weights renormalised (never zero);
  no-data GPA is `None`, never 0.
- Additive keyword-only `SubjectScore.component_scores` /
  `SubjectScore.credit_units`; CSV `component:<name>` and
  `credit_units` columns (exported only when present, so the
  historical CSV shape is unchanged otherwise).
- Transcript GPA fields, present only when credit units are
  supplied: entry `gpa`/`credit_units`/`quality_points`, transcript
  `cgpa`/`total_credit_units`, matching CSV columns and
  HTML/PDF lines.
- Django `AssessmentComponent` + `ComponentScore` models
  (migration `0013`), `Subject.credit_units`, and
  `SchoolSettings.gpa_scale` / `intervention_rules` JSON settings.
  Pages `interventions/` (+ CSV, staff only), `gpa-summary/`
  (+ CSV) and `class-lists/` (+ printable HTML/PDF); API endpoints
  `api/interventions/` and `api/gpa-summary/` (staff/API-key read
  scope, never guardian-visible).
- Additive result markers, present only when component scores
  derive the CA: `"ca_source": "components"` per subject and
  `"ca_derived_subjects"` in API results, `ca_derived_subjects` on
  broadsheet rows.
- Additive backup sections `assessment_components` and
  `component_scores`, plus additive `credit_units` /
  `gpa_scale` / `intervention_rules` fields in existing sections
  (older backups without them still restore unchanged).

## Additions in 1.6.0 (additive)

1.6.0 is a minor release: everything frozen above and the
1.1.0–1.5.0 additions are unchanged, and the following are
**added** to the stable surface from 1.6.0:

- Core modules `eduassess.timetable` (`ExamSlotInfo`,
  `TimetableClash`, `CLASH_KINDS`, `detect_clashes`,
  `slot_end_time`, `render_timetable_html`,
  `render_timetable_pdf`) and `eduassess.id_cards` (`IdCard`,
  `id_card_code`, `render_id_card_sheet_html`,
  `render_id_cards_pdf`), pure and zero-dependency, exported from
  `eduassess.__all__`. Touching slots (end == start) never clash;
  empty venue/invigilator never clash; `slot_end_time` hours may
  exceed 23 and never wrap.
- Django `ExamSlot` model (migration `0014`) and additive
  `NotificationOutbox.retry_count` / `last_error` / `sent_at`
  fields. Pages `exam-timetable/` (+ printable HTML/PDF),
  `id-cards/` (+ printable HTML/PDF), `data-quality/` (+ CSV),
  guardian-portal `portal/students/<pk>/timetable/` (own child
  only), and the `dispatch_outbox` management command (dry-run by
  default; `--send` dispatches pending email rows via the host
  email backend only; announcement rows never dispatch).
- Additive backup section `exam_slots` (older backups without it
  still restore unchanged).

## Additions in 1.7.0 (additive)

1.7.0 is a minor release: everything frozen above and the
1.1.0–1.6.0 additions are unchanged, and the following are
**added** to the stable surface from 1.7.0:

- Core modules `eduassess.question_bank` (`QUESTION_TYPES`,
  `QUESTION_DIFFICULTIES`, `BankQuestion`, `Paper`,
  `PaperSection`, `InsufficientQuestionsError`,
  `validate_question`, `normalise_answer_key`,
  `parse_questions_csv`, `export_questions_csv`,
  `assemble_paper`, `mark_mcq`, `render_question_paper_html`,
  `render_question_paper_pdf`, `render_marking_scheme_html`,
  `render_marking_scheme_pdf`) and `eduassess.sms_text`
  (`SmsText`, `gsm_septets`, `sms_segments`,
  `format_result_sms`, `result_sms_csv`), pure and
  zero-dependency, exported from `eduassess.__all__`. Paper
  renderers never contain answers/explanations; marking-scheme
  renderers are separate and labelled staff-only. Paper assembly
  is deterministic for a given seed and raises
  `InsufficientQuestionsError` listing every shortfall rather
  than padding from the wrong bucket. `mark_mcq` ignores
  non-MCQ questions (teacher-marked, never auto-marked). SMS
  helpers generate text only; nothing is sent.
- Django `Question`, `Quiz`, `QuizQuestion` and `QuizAttempt`
  models (migration `0015`). Pages `question-bank/` (+
  `export.csv`, `<pk>/delete/`), `quizzes/` (+ `<pk>/` detail,
  `paper/`, `paper.pdf`, `scheme/`, `scheme.pdf`,
  `attempts/<id>/mark/`, `attempts/<id>/apply-component/`),
  the public one-student-code attempt page `quiz/<code>/`, and
  `sms-results/` (+ `.csv`, phone column blank). Online quizzes
  are off until staff enable them; students have no accounts;
  time limits are server-checked; applying an attempt score to
  a CA component is explicit and audited, never automatic.
- Additive backup sections `questions`, `quizzes`,
  `quiz_questions` and `quiz_attempts` (older backups without
  them still restore unchanged; quiz access-code hashes are
  excluded from backups, like other secrets).

## Additions in 1.8.0 (additive)

1.8.0 is a minor release: everything frozen above and the
1.1.0-1.7.0 additions are unchanged, and the following are
**added** to the stable surface from 1.8.0:

- Core modules `eduassess.rubrics` (`Rubric`, `RubricCriterion`,
  `RubricLevel`, `CriterionGrade`, `RubricGrade`,
  `validate_rubric`, `rubric_from_dicts`, `rubric_to_dicts`,
  `parse_rubric_spec`, `grade_rubric`, `render_rubric_html`),
  `eduassess.mastery` (`DEFAULT_MIN_EVIDENCE`,
  `MASTERY_STATUSES`, `Evidence`, `MasteryResult`,
  `compute_mastery`) and `eduassess.assignments`
  (`submission_is_late`, `scale_to_max`), pure and
  zero-dependency, exported from `eduassess.__all__`. Rubric
  grading requires a known level for every criterion; mastery
  below the minimum-evidence rule returns
  `insufficient_evidence` with `percent=None`, never an invented
  percentage.
- Django `Rubric`, `LearningObjective`, `Assignment`,
  `AssignmentSubmission`, `MeetingEvent`, `MeetingSlot` and
  `MeetingBooking` models (migration `0016`, including objective
  links on `Question`/`Score`). Pages `assignments/` (+ detail,
  `submissions/<id>/apply-component/`), the public
  one-student-code page `assignment-submit/<code>/`, `rubrics/`
  (+ `<pk>/print/`), `objectives/` (+ `mastery/` heatmap,
  `student/<pk>/`), `meetings/` (+ `<pk>/` roster), guardian
  portal `portal/students/<pk>/assignments|mastery|meetings/`
  (own child only) and signed-link
  `guardian/<token>/assignments/`. Applying an assignment grade
  to a CA component is explicit and audited; meeting booking is
  clash-proof via conditional unique constraints.
- Additive backup sections `rubrics`, `learning_objectives`,
  `assignments`, `assignment_submissions`, `meeting_events`,
  `meeting_slots` and `meeting_bookings` (older backups without
  them still restore unchanged; submission access-code hashes
  are excluded from backups, like other secrets).

## Additions in 1.9.0 (additive)

1.9.0 is a minor release: everything frozen above and the
1.1.0-1.8.0 additions are unchanged, and the following are
**added** to the stable surface from 1.9.0:

- Core modules `eduassess.fees` (`FEE_STATUSES`, `FeeLineInfo`,
  `FeePaymentInfo`, `InvoiceSummary`, `DefaulterSummary`,
  `to_decimal`, `validate_fee_amount`, `invoice_summary`,
  `format_money`, `defaulter_summary`, `render_invoice_html`,
  `render_invoice_pdf`, `render_receipt_html`,
  `render_receipt_pdf`), `eduassess.library` (`LOAN_STATUSES`,
  `RESERVATION_STATUSES`, `LoanInfo`, `ReservationInfo`,
  `loan_status`, `is_overdue`, `overdue_days`,
  `validate_loan_dates`, `next_reservation`,
  `reservation_queue`), `eduassess.behaviour`
  (`BEHAVIOUR_CATEGORIES`, `BehaviourRecordInfo`,
  `PointsSummary`, `validate_behaviour_points`,
  `summarise_points`, `points_by_student`, `points_by_group`)
  and `eduassess.clinic` (`ClinicVisitInfo`,
  `guardian_clinic_summary`, `clinic_visit_counts`), pure and
  zero-dependency, exported from `eduassess.__all__`. Money is
  `Decimal`; fees are recorded-only (no payment gateway, no
  currency conversion); behaviour has no negative-points
  leaderboard function; `ClinicVisitInfo` has no staff-notes or
  diagnosis fields and `guardian_clinic_summary` drops them.
- Django `FeeInvoice`, `FeeLineItem`, `FeePayment`,
  `LibraryBook`, `BookCopy`, `LibraryLoan`,
  `LibraryReservation`, `BehaviourRecord` and `ClinicVisit`
  models (migration `0017`, including `Student.house` and
  `SchoolSettings.currency_label`). Pages `fees/` (+ detail,
  `invoice/`, `invoice.pdf`, payment `receipt/` + `.pdf`,
  `defaulters/`), `library/` (+ `loans/`, `reservations/`),
  `behaviour/`, `clinic/` (+ detail; designated health role
  group `EDUASSESS_HEALTH_GROUP` plus superusers only, audited)
  and guardian portal
  `portal/students/<pk>/fees|library|behaviour|clinic/` (own
  child only). One active library loan per copy is enforced by
  a conditional unique constraint.
- Additive backup sections `fee_invoices`, `library_books`,
  `book_copies`, `library_loans`, `library_reservations` and
  `behaviour_records` (older backups without them still restore
  unchanged). Clinic visits are excluded from backups by
  default and appear as `clinic_visits` only under the explicit
  opt-in (`export_backup(include_clinic=True)` /
  `manage.py export_backup --include-clinic`).
