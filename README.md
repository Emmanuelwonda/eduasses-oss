# EduAssess OSS

An open-source AI assessment and gradebook toolkit for West African schools —
and any school that wants configurable grading with **teacher-approved** AI
report comments.

> **Honest status:** v1.9.0 builds additively on the v1.0.0
> **code/API stability** release
> (see [docs/api-stability.md](docs/api-stability.md) and the
> [release notes](docs/release-notes-1.0.0.md)) — not a claim of
> production validation. The project is built and tested with
> synthetic data only. It has **no live school users and no pilot
> yet**, and the AI comment feature has not been evaluated against
> a real provider (issue #4); the evaluation harness result is
> 24/24 against the labelled **mock** provider, which is the
> default for demos and tests. A CI workflow file is present in
> the repository source (`.github/workflows/ci.yml`); it may not
> be active on GitHub yet, so do not treat a missing CI badge as
> a passing one. The package is not on PyPI yet. Plain-language
> version: [FAQ.md](FAQ.md).

## Why

Teachers lose hours computing CA + exam totals, ranking classes and writing
report-card comments by hand. Existing tools either hard-code one country's
grading scale or bolt on AI that invents marks and sends student data to a
provider. EduAssess takes the opposite approach:

- **Schools configure everything** — CA/exam weighting and grade bands are
  yours to set. Example bands in the code are labelled as examples; this
  package makes no claim about WAEC, NECO, JAMB or any other body's scale.
- **AI drafts, teachers decide** — a comment is `pending` until a teacher
  approves or edits it. Unapproved text cannot be saved or printed.
- **No student PII leaves the building** — the provider payload contains
  only subject totals, grades and the average. No names, IDs or class.
  This is enforced by tests, not just promised here.
- **No invented scores** — numbers in an AI comment are validated against
  the student's real scores; a mismatch rejects the whole suggestion.
- **Honest not-configured state** — with no API key set, AI features report
  `not_configured`. No fake comment is ever substituted.

## What's in v1.9.0

Additive minor release — the frozen v1.0.0 surface is unchanged.

- **Fees ledger (recorded-only)** — staff `fees/` invoices per
  student/term with line items, staff-recorded payments (method
  label + reference), Decimal balances, overpayment shown as
  credit, printable invoice/receipt HTML/PDF and a defaulter
  list with denominators (`fees/defaulters/`). **No payment
  gateway**: nothing is charged, no card/bank credentials held.
  Currency label is school-configured text, never converted.
  Guardians see only their own child's fees in the portal.
- **Library** — books and copies (`library/`), loans with due
  dates, returns, overdue list and a first-come reservation
  queue (`library/loans/`, `library/reservations/`); one active
  loan per copy enforced in the database, returning a copy
  promotes the next reservation. No fines are computed.
- **Behaviour points** — positive/negative incident records
  (`behaviour/`) with house totals when houses are set, else
  class totals. Deliberately no public leaderboard of negative
  points. Guardians see their own child's summary; staff-only
  detail notes never reach the portal.
- **Clinic / health log (privacy-strict)** — visit records at
  `clinic/` visible only to the designated health role group
  (`EDUASSESS_HEALTH_GROUP`, default `EduAssess Health`) plus
  superusers; ordinary staff get 403. No diagnosis field, no
  medical claims by the system — staff free text only. Every
  access is audited, guardians see only their own child's
  guardian summary, and backups **exclude clinic visits by
  default** (explicit `--include-clinic` opt-in only).
- Details: [docs/fees-library-behaviour-clinic.md](docs/fees-library-behaviour-clinic.md).
  Still synthetic data only, mock AI by default, no live users yet.

## What's in v1.8.0

Additive minor release — the frozen v1.0.0 surface is unchanged.

- **Assignments / homework** — staff `assignments/` per class and
  subject; students submit text with a one-student code
  (`assignment-submit/<code>/`, hash only stored) or staff record
  paper submissions. Lateness is computed server-side, grading is
  by score and/or rubric with feedback, and applying a grade to a
  CA component is explicit and audited. Guardians see their own
  child's class assignments in the portal; signed links list them
  too.
- **Rubrics** — criteria x levels with weights (`rubrics/` builder
  + printable sheet); weighted totals normalise each criterion by
  its own maximum, and per-criterion selections are stored with
  the grade.
- **Learning objectives & mastery** — objectives per subject
  (`objectives/`) linked to questions/assignments/scores; mastery
  shows denominators and stays "insufficient evidence" below the
  minimum-evidence rule instead of inventing a percentage. Class
  heatmap, student view, guardian own-child view.
- **Parent-teacher meetings** — staff publish events/slots
  (`meetings/` + printable roster); guardians book one slot per
  child per event from the portal, clash-proof at the database
  level, cancellation by either side audited. No external
  calendar.
- Details: [docs/assignments-rubrics-mastery-meetings.md](docs/assignments-rubrics-mastery-meetings.md).
  Still synthetic data only, mock AI by default, no live users yet.

## What's in v1.7.0

Additive minor release — the frozen v1.0.0 surface is unchanged.

- **Question bank** — staff `question-bank/` (+ CSV import/export,
  delete) for the school's own MCQ/short/essay questions. Answer
  keys are staff-only; no question content ships with the package
  and nothing is presented as exam-board material.
- **Papers & marking schemes** — assemble a paper at `quizzes/`
  from (topic, difficulty, count) buckets with a recorded seed
  (same bank + spec + seed = same paper; shortfalls are listed,
  never silently padded). Printable paper HTML/PDF never contains
  answers; the separate marking scheme is labelled STAFF ONLY.
- **Online quizzes** — off until staff enable them; students have
  no accounts and sit one attempt with a one-student access code
  (`quiz/<code>/`, only a hash stored). Time limits are checked
  server-side, MCQ auto-marks, short/essay stay teacher-marked,
  and applying a score to a CA component is an explicit, audited
  staff action — never automatic.
- **Result SMS text** — staff `sms-results/` (+ CSV) generates
  per-student summaries with GSM/Unicode segment counts and
  warnings for the school's own SMS provider. Generation only:
  nothing is sent, no credentials are held, and the CSV phone
  column is blank for the school to fill.
- Details: [docs/question-bank-quizzes-sms.md](docs/question-bank-quizzes-sms.md).
  Still synthetic data only, mock AI by default, no live users yet.

## What's in v1.6.0

Additive minor release — the frozen v1.0.0 surface is unchanged.

- **Exam timetable** — staff `exam-timetable/` with class/venue/
  invigilator clash detection: a clashing slot is not saved
  silently, warnings show and saving anyway needs explicit
  confirmation (audited). Printable per-class HTML/PDF; guardians
  see only their own child's class timetable in the portal.
- **Student ID cards** — printable sheets/PDF per class with
  branding, deterministic `EA-ID-…` code and a photo placeholder
  box (no photo upload).
- **Email dispatch** — `dispatch_outbox` management command,
  dry-run by default; `--send` dispatches pending email outbox
  rows through the host project's Django email backend only (no
  credentials in the app), marking sent only on backend success
  and recording retries/errors. Announcement rows never dispatch.
- **Data-quality dashboard** — staff `data-quality/` (+ CSV):
  missing scores per subject, pending-comment ageing, duplicate
  names/IDs, attendance gaps, orphan registrations and stale
  guardian links, every check with denominators and a fix link.
- Details: [docs/timetable-id-cards-email-data-quality.md](docs/timetable-id-cards-email-data-quality.md).
  Still synthetic data only, mock AI by default, no live users yet.

## What's in v1.5.0

Additive minor release — the frozen v1.0.0 surface is unchanged,
and with no CA components configured and no credit units set,
behaviour is exactly as before.

- **CA components** — split CA into named components (maximum +
  weight within CA) configured in school settings; recorded
  component scores derive the CA total (missing components excluded
  and renormalised, never zero), which wins over manual CA and is
  labelled derived (`†`, API `ca_source`). Score-grid component
  columns and `component:<name>` CSV columns.
- **Tertiary GPA mode** — subject credit units, school-configured
  grade-point scale (shipped default is a labelled example 5.0
  scale), semester GPA + class summary (`gpa-summary/`), and a
  GPA/CGPA section on transcripts when units are present.
- **Intervention / remedial list** — staff-only `interventions/`
  (+ CSV/API): below pass in configured core subjects, declining
  term trend, attendance risk, each with reasons and denominators;
  thresholds school-configured with labelled example defaults.
  Never shown to guardians.
- **Printable class lists** — register list, blank score sheet
  (component columns when configured) and seating list
  (alphabetical, or random with a deterministic seed), HTML + PDF
  with branding, teacher-scope respected.
- Details: [docs/components-gpa-interventions-class-lists.md](docs/components-gpa-interventions-class-lists.md).
  Still synthetic data only, mock AI by default, no live users yet.

## What's in v1.4.0

Additive minor release — the frozen v1.0.0 surface is unchanged.

- **Guardian portal** — staff-linked guardian accounts (no
  self-signup; the host project provides login/passwords). A
  guardian sees only their linked students' teacher-approved
  reports; other students are indistinguishable from nonexistent.
  Signed guardian links keep working alongside it.
- **Result-release scheduling** — hold one class/term/session's
  guardian visibility until a release time, or unrelease (clear
  the time; the row stays) to withdraw it. No release row =
  released as before, so upgrading hides nothing; staff
  visibility is never gated.
- **Announcements** — staff notices to a chosen guardian audience,
  visible only inside their start/end window. Notification rows
  are recorded in the outbox only; nothing is ever sent.
- **Comment-quality analytics** — staff `comment-analytics/` page
  (core `eduassess.comment_analytics`): approval/edit/reject rates
  and median edit similarity by draft source (AI vs template),
  every figure with its denominator, small-sample labels under 10
  decided, no student names. Mock-provider drafts count under AI,
  and similarity measures teacher edits, not AI quality.
- Details: [docs/guardian-portal-releases-announcements.md](docs/guardian-portal-releases-announcements.md).
  Still synthetic data only, mock AI by default, no live users yet.

## What's in v1.3.0

Additive minor release — the frozen v1.0.0 surface is unchanged.

- **Merit awards & certificates** — overall top N, subject best,
  most improved across terms, perfect attendance from the register;
  ties always included, criteria and denominators stated on every
  award. Certificate HTML/PDF with branding and verification code,
  bulk ZIP; forged awards 404 because endpoints recompute from data.
- **Score moderation** — propose a mark change with a mandatory
  reason, approver (a different user when separation of duties is
  on) approves/rejects, originals preserved, reversible, fully
  audited; moderated subjects marked `*` in results/broadsheet/API.
- **Grade boundary simulator** — what-if bands and CA/exam weights:
  preview distribution, pass rate and changed grades versus current.
  Writes nothing; applying is only via the school-settings flow.
- **Class/arm comparison** — average, pass rate, subject heat table
  and attendance rate per class with denominators everywhere and a
  small-cohort warning under 10 students; CSV export, teacher-scope
  respected.
- Details: [docs/awards-moderation-simulator-comparison.md](docs/awards-moderation-simulator-comparison.md).
  Still synthetic data only, mock AI by default, no live users yet.

## What's in v1.2.0

Additive minor release — the frozen v1.0.0 surface is unchanged.

- **Daily attendance register** — whole-class grid
  (present/absent/late/excused), CSV export, teacher-scope
  respected. Report attendance: explicit term summary wins,
  otherwise derived from daily records.
- **Subject registration/electives** — class bulk-assign and
  per-student electives; when registrations exist, only
  registered subjects count toward results/broadsheet/analytics/
  report, and unregistered-subject scores are kept and flagged
  as import warnings. No registrations = previous behaviour.
- **Promotion batch** — preview engine decisions with reasons,
  confirm/override per student (reason mandatory), apply moves
  promoted students and records an audit row per student;
  idempotent, dry-run by default in the CLI.
- **Term rollover** — copy subject registrations to the new
  term/session, optional guardian-link archiving, counts
  preview, dry-run by default.
- Details: [docs/register-registration-promotion-rollover.md](docs/register-registration-promotion-rollover.md).
  Still synthetic data only, mock AI by default, no live users yet.

## What's in v1.1.0

Additive minor release — the frozen v1.0.0 surface is unchanged.

- **Teacher assignment scoping (opt-in)** — `TeacherAssignment`
  rows (user + class + optional subject); with
  `EDUASSESS_ENFORCE_TEACHER_SCOPE` on, non-exempt staff only
  see/edit assigned classes/subjects across results, grid, import,
  reports and generation. Default off = v1.0 behaviour.
- **Bulk comment generation** — class + term drafts for students
  missing one, idempotent, dry-run counts, monthly cap and rate
  limit respected, per-student report. Never auto-approved.
- **Template comments (no AI)** — deterministic, clearly labelled
  `Template-generated comment (not AI)` drafts from real scores,
  school-editable safe-placeholder templates, same approval gate.
  Works with no AI provider configured.
- **Report verification codes** — `EA-XXXX-XXXX-XXXX` checksum
  (HMAC-secreted in Django) printed on HTML/PDF/bulk/guardian
  reports, with staff verify page/API returning match/no-match only.
- Details: [docs/teacher-scope-bulk-verification.md](docs/teacher-scope-bulk-verification.md).
  Still synthetic data only, mock AI by default, no live users yet.

## What's in v1.0.0

- **Stable public surface** — the code/API promises in
  [docs/api-stability.md](docs/api-stability.md); breaking changes
  after 1.0.0 require a deliberate major-version decision.
- **Documentation** — [docs index](docs/index.md),
  [FAQ](FAQ.md), [examples gallery](examples/README.md), and
  [v1.0.0 release notes](docs/release-notes-1.0.0.md).
- Everything from v0.9 below, unchanged in scope: still synthetic
  data only, mock AI provider by default, notifications
  recorded-only (never sent), grading bands/traits are examples,
  not national standards. Real-provider evaluation and pilot
  feedback remain post-1.0 — see [ROADMAP.md](ROADMAP.md).

## What's in v0.9

- **Security headers** — `SecurityHeadersMiddleware` (CSP with no
  inline script; `style-src 'unsafe-inline'` is the one documented
  weakening because templates/report HTML use inline styles),
  nosniff, referrer/permissions policies, frame denial. Existing
  view headers (e.g. guardian `no-referrer`) are never weakened.
  Note: Django admin's inline JS needs a host `EDUASSESS_CSP`
  override if you use admin behind this middleware.
- **Rate limiting** — cache-based fixed-window limits on guardian
  report links (30/60s), API-key auth failures (10/60s, failures
  only) and comment generation (20/60s), configurable via
  `EDUASSESS_RATE_LIMIT_*`; generic `429` + `Retry-After`, no
  enumeration leak. Fail-open on cache errors (abuse damping, not
  an auth control).
- **Input hardening** — upload size/type limits on CSV/XLSX/backup
  imports (`EDUASSESS_MAX_UPLOAD_BYTES` 5 MiB,
  `EDUASSESS_MAX_BACKUP_BYTES` 20 MiB), CSV formula-injection
  escaping on every export, zip entry/size/ratio guards, filename
  sanitisation, bulk ZIP caps.
- **Privacy + retention** — `purge_expired` management command
  (dry-run by default; `--apply` deletes expired guardian links,
  old outbox rows and old audit rows per `EDUASSESS_RETENTION_*`),
  log redaction filter (keys/tokens/passwords masked), generic
  404/500 pages, hardened production settings example (secure
  cookies, HSTS, session timeout, structured logging). See
  [docs/privacy-and-retention.md](docs/privacy-and-retention.md),
  [SECURITY.md](SECURITY.md) and [ROADMAP.md](ROADMAP.md).

## What's in v0.8

- **School branding** — name, motto, address, primary colour
  (validated hex, WCAG contrast helper + warning) and logo URL
  (validated, never fetched server-side) applied to report
  HTML/PDF headers, guardian pages and the dashboard
  (migration `0007`).
- **Report layout options** — classic/compact, show/hide
  domains, attendance, remarks, promotion and position, plus
  footer text; respected by single, bulk and guardian reports.
- **Performance** — database indexes on hot paths (migration
  `0008`), N+1 fixes with query-count smoke checks, and
  versioned broadsheet/analytics caching invalidated on score
  save/import (shared cache recommended for multi-worker hosts).
- **Deployment readiness** — `Dockerfile` + demo-labelled
  `docker-compose.yml` (non-root, env-driven, healthcheck),
  production settings example, and
  [docs/deployment.md](docs/deployment.md) (Docker/Render/
  Railway/VPS, env table, HTTPS/guardian-link notes, backups).
  The Docker image is verified statically; build it on your host.
- **Accessibility + i18n scaffold** — skip-link, focus styles,
  aria labels, `{% trans %}` markers and an English locale stub.
  Translations are wanted — see
  [docs/localisation.md](docs/localisation.md) and issue #5.

## What's in v0.7

- **Score entry grid** — staff enter CA/exam for a whole class +
  subject + term in one keyboard-friendly table. Blank never becomes
  zero; valid rows save even when others error (partial save with a
  per-student error summary); every batch is audited.
- **Excel (.xlsx) import/export, zero dependency** —
  `eduassess.xlsx_io` reads/writes `.xlsx` with only the standard
  library. `results.xlsx`/`broadsheet.xlsx` downloads; the import
  page accepts `.xlsx` with the same dry-run validation as CSV.
  Formulas are never executed (cached values only; uncached
  formulas are rejected), macros are ignored.
- **Backup/restore** — versioned JSON export (staff page +
  `export_backup`/`import_backup` commands) with secrets excluded
  entirely (API keys, guardian token hashes, recipients named in
  the payload's `excluded` list). Restore dry-runs first with a
  conflict report, then applies idempotently.
- **Audit viewer/export, health, school settings** — filterable
  audit log with CSV export; `api/health/` (version, DB ok, AI
  configured yes/no without the key, counts); database-backed
  school settings (weighting, bands, traits, promotion rules,
  migration `0006`) with validation and fallback to Django
  settings/defaults. See
  [docs/data-portability.md](docs/data-portability.md).

## What's in v0.6

- **Staff dashboard** — class/student counts, pending approvals, AI
  usage vs monthly cap, recent audit, subject pass-rate and grade
  distribution charts (accessible inline SVG with data tables, no
  external assets).
- **Guardian report links** — signed, expiring, revocable links per
  student + term. Only the hash is stored; the guardian sees only
  that student's teacher-approved report (HTML + PDF). Bad, expired,
  revoked or not-yet-approved all return the same generic 404, and
  access is audited. See [docs/guardian-access.md](docs/guardian-access.md).
- **API keys + pagination/search** — hashed, revocable, scoped
  (`read` vs `generate`) API keys shown once, alongside staff
  session auth; `api/results/` supports `?q=&page=&per_page=`.
- **Notification outbox (recorded-only)** — report-ready email/SMS/
  WhatsApp records rendered from real data. Nothing is sent without
  a provider configured by the host school; unconfigured channels
  are honestly `not_configured`. List them with
  `python manage.py list_notification_outbox`.

## What's in v0.5

- **AI provider hardening** — request timeout, bounded retries with
  backoff (timeouts/429/5xx only), structured error codes
  (`not_configured`, `auth`, `rate_limit`, `timeout`,
  `invalid_response`, `monthly_cap_exceeded`) surfaced honestly in
  the Django UI and as HTTP 503 JSON from the API. No stack traces,
  no fake comments.
- **Prompt versioning + provenance** — every suggestion records
  `PROMPT_VERSION`, style (`concise`/`detailed`/`encouraging`) and
  language (BCP-47 scaffold; only English is tested). Django
  migration `0004` stores these plus provider-reported token/cost
  usage — absent usage stays unknown, never estimated. Per-school
  monthly call cap (`EDUASSESS_AI_MONTHLY_CALL_CAP`) and
  `GET api/ai-usage/`. See
  [docs/ai-provider-setup.md](docs/ai-provider-setup.md).
- **Evaluation reporting** — `python3 -m eduassess eval --report
  eval-report.md` writes a markdown report (per-check table, dataset
  SHA-256, prompt version, provider label). Dataset grew to 24
  synthetic cases including adversarial ones: prompt injection in a
  subject name, unicode names/subjects, extreme scores. Mock
  labelling preserved: this measures safeguards, not real-model
  quality.
- **Packaging/release readiness** — complete `pyproject.toml`
  (classifiers, URLs, Django extra, template package data),
  `MANIFEST.in`, and a maintainer
  [releasing guide](docs/releasing.md). Not published to PyPI.

## What's in v0.4

- **Report-card completeness** — attendance summary, affective &
  psychomotor domain ratings (school-configured traits, 1–5),
  class-teacher and principal remarks (always attributed), and a
  **promotion decision engine** (school-configured rules; decision
  plus reasons from real numbers, `review` when data is missing).
  HTML/PDF/bulk report cards include these sections when provided
  and omit them cleanly when absent.
- **Cumulative transcript** across terms/sessions — HTML, PDF, CSV,
  cumulative average weighted by subjects taken.
- **CSV dry run** — `python3 -m eduassess validate-csv --input
  scores.csv` lists every row error with line numbers and imports
  nothing (also an option on the Django import page).
- **Django**: migration `0003` (attendance/domains/remarks/promotion
  models), report-data entry page, transcript downloads,
  `api/transcript/<pk>/` + `api/promotions/`, teacher/approver role
  groups with optional separation of duties. See
  [docs/report-card-domains.md](docs/report-card-domains.md).

## What's in v0.3

- **Term/session support** in the core models and CSV format
  (optional `term,session` columns; older CSV files still import),
  and a `session` field in Django (migration `0002`).
- **Class broadsheet** — students × subjects matrix as data, CSV, or
  HTML (`eduassess.broadsheet`), plus broadsheet page and JSON API in
  Django. A subject not taken is blank, never a zero.
- **Subject analytics** — count, mean, median, min/max, pass rate,
  and grade-band distribution per subject; **student progress**
  across terms (deltas and a trend label from real averages only).
- **Bulk report cards** — a ZIP of PDFs for a whole class
  (`eduassess.bulk`, CLI `bulk-reports`, Django download button).
  Only teacher-approved comments are included; everyone else is
  listed with the reason in `manifest.json` inside the ZIP.
- **JSON API** (staff-authenticated, no DRF): `api/results/`,
  `api/broadsheet/`, `api/analytics/`. See [docs/api.md](docs/api.md).
- **Runnable demo project** in
  [examples/django_demo](examples/django_demo/README.md):
  `pip install django`, migrate, `seed_demo` (synthetic data only),
  runserver.
- CLI gains `broadsheet`, `analytics`, and `bulk-reports`
  subcommands. See
  [docs/broadsheet-and-analytics.md](docs/broadsheet-and-analytics.md).

From v0.2: Django app layer (`eduassess_django`), PDF report cards
with the teacher-approval gate, and a 20-case synthetic evaluation
harness. The core remains zero-dependency; Django is only needed for
the app layer.

## Install

Requires Python 3.10+. Zero runtime dependencies for the core.

```bash
git clone <repository-url>
cd eduassess-oss
python3 -m eduassess demo   # synthetic data, mock AI provider
python3 -m eduassess eval   # evaluation harness
python3 -m unittest discover -s tests -v
```

Or install as a package: `pip install .`
With the Django layer: `pip install ".[django]"`

## Quickstart

```python
from eduassess import GradingConfig, Student, SubjectScore, rank_students
from eduassess.ai import CommentWorkflow, MockProvider

config = GradingConfig(ca_weight=40, exam_weight=60)  # bands: EXAMPLE_BANDS
students = [
    Student("S1", "Ada", "JSS 2", [SubjectScore("Mathematics", 34, 48)]),
    Student("S2", "Bola", "JSS 2", [SubjectScore("Mathematics", 20, 30)]),
]
ranked = rank_students(students, config)
print(ranked[0].name, ranked[0].average, ranked[0].position)

workflow = CommentWorkflow(ranked[0])
workflow.suggest(MockProvider())          # status: pending
workflow.approve("Mrs Teacher")           # only now may it be printed
print(workflow.approved_text)
```

CSV import/export is in `eduassess.csv_io`; report cards in
`eduassess.report` (HTML) and `eduassess.pdf_report` (PDF). See
[examples/README.md](examples/README.md) for a synthetic CSV, the
Django demo and CLI examples, and [docs/quickstart.md](docs/quickstart.md)
for the full tour, including the CSV format and PDF example.

## AI provider configuration

Any OpenAI-compatible chat-completions endpoint works. The key is read from
the environment only — never put it in code or config files:

```bash
export EDUASSESS_AI_API_KEY="..."        # your key, in your shell/secret store
export EDUASSESS_AI_MODEL="..."          # model name your provider offers
export EDUASSESS_AI_BASE_URL="https://api.openai.com/v1"   # optional
```

What is and is not sent to a provider, the teacher gate, invented-score
rejection, and the audit trail are documented in
[docs/ai-safety.md](docs/ai-safety.md).

## Evaluation

`python3 -m eduassess eval` runs the harness on an expanded set of
synthetic students (24 cases as of v0.5, including adversarial
prompt-injection/unicode/extreme-score cases; no real student data)
with the mock provider. Rubric: structured-output validity, score
accuracy, tone, no invented facts, no gendered language, no PII in
payload, bias invariance (same scores under a different name/ID/class
must produce an identical payload), and no injection echo.
`--report FILE.md` writes a markdown report with the dataset hash
and prompt version.

These numbers describe the mock provider and the safety checks — they are
not a claim about any real model's quality. Run the harness against your
own provider before trusting it with real comments, and see
[docs/ai-safety.md](docs/ai-safety.md) for the harness's limits.

## Documentation

Full table of contents: [docs/index.md](docs/index.md). Common
questions, honestly answered: [FAQ.md](FAQ.md). Runnable examples:
[examples/README.md](examples/README.md).

- [API stability](docs/api-stability.md) — what v1.0.0 promises
  about the public code/API surface, plus v1.1.0 additions.
- [Teacher scope, bulk & verification](docs/teacher-scope-bulk-verification.md)
  — opt-in teacher scoping, bulk/template comments, report codes.
- [Release notes for v1.0.0](docs/release-notes-1.0.0.md) — what
  the stability release contains and what remains post-1.0.
- [Quickstart](docs/quickstart.md) — install, demo/eval, CSV format,
  Python API, PDF report cards, configuration.
- [AI safety](docs/ai-safety.md) — teacher gate, PII redaction,
  invented-score rejection, audit trail, eval limits, data handling.
- [Django integration](docs/django.md) — installing `eduassess_django`,
  URLs, admin, views, permissions, settings.
- [Broadsheet & analytics](docs/broadsheet-and-analytics.md) —
  term/session, broadsheet, subject analytics, progress, bulk ZIP.
- [JSON API](docs/api.md) — staff-authenticated results, broadsheet,
  and analytics endpoints; demo project walkthrough.
- [Report-card domains](docs/report-card-domains.md) — attendance,
  affective/psychomotor ratings, remarks, promotion rules,
  transcripts, CSV dry run, role groups.
- [AI provider setup](docs/ai-provider-setup.md) — env vars, error
  codes, timeout/retries, monthly cap, usage/cost accounting,
  privacy checklist.
- [Guardian access](docs/guardian-access.md) — signed expiring
  report links, dashboard, API keys, notification outbox.
- [Privacy & retention](docs/privacy-and-retention.md) — data
  inventory, PII-to-AI invariant, retention/purge, upload limits,
  log redaction, dependency policy.
- [Deployment](docs/deployment.md) — Docker/Render/Railway/VPS,
  env table, HTTPS/guardian-link notes, backups.
- [Data portability](docs/data-portability.md) — Excel import/export,
  backup/restore, audit viewer, school settings.
- [Localisation](docs/localisation.md) — English-only status;
  translations wanted (issue #5).
- [Roadmap](ROADMAP.md) — post-1.0 work and honest remaining gaps.
- [Releasing](docs/releasing.md) — maintainer checklist: verify,
  build sdist/wheel, tag, GitHub release, PyPI when ready.

## Roadmap

- [x] Django reusable app layer (models, admin, views) over this core
- [x] PDF report cards
- [x] Expanded synthetic evaluation dataset
- [x] Term/session, class broadsheet, subject analytics, progress
- [x] Bulk report-card ZIP (teacher-approved comments only)
- [x] Staff JSON API and runnable Django demo project
- [x] Attendance, domains, remarks, promotion engine, transcripts
- [x] CSV dry-run validation and teacher/approver role groups
- [ ] Real-provider evaluation run with published results
- [ ] Pilot feedback from teachers/schools trying it on synthetic or
      their own data, and fixes from that feedback
- [ ] Verified, sourced grading presets (only with citations)
- [x] Packaging metadata + maintainer releasing guide
- [x] Staff dashboard, guardian report links, scoped API keys,
      pagination/search, recorded-only notification outbox
- [ ] PyPI release (maintainer decision; not yet published)
- [ ] Localisation (i18n) of comment templates
- [x] v1.0.0 code/API stability release (validation items above
      remain post-1.0; see [ROADMAP.md](ROADMAP.md))
- [x] v1.1.0 teacher scoping, bulk/template comments, verification codes

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) and the
[Code of Conduct](CODE_OF_CONDUCT.md). Questions:
[FAQ.md](FAQ.md). Security reports:
[SECURITY.md](SECURITY.md). Licence: [Apache-2.0](LICENSE).
