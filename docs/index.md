# Documentation index

EduAssess OSS v1.9.0 builds additively on the v1.0.0 code/API
stability release. It is built and
tested with synthetic data only, has no live school users yet, and the
AI comment feature defaults to a labelled mock provider — see the
[FAQ](../FAQ.md) for the honest status in plain language.

## Getting started

- [Quickstart](quickstart.md) — install, demo/eval, CSV format,
  Python API, PDF report cards, configuration.
- [Examples](../examples/README.md) — synthetic CSV, runnable Django
  demo, and CLI examples.
- [FAQ](../FAQ.md) — mock vs real AI provider, users/pilot status,
  grading presets, notifications, and other common questions.

## Core features

- [Broadsheet & analytics](broadsheet-and-analytics.md) —
  term/session, class broadsheet, subject analytics, student
  progress, bulk report-card ZIP.
- [Report-card domains](report-card-domains.md) — attendance,
  affective/psychomotor ratings, remarks, promotion rules,
  transcripts, CSV dry run, role groups.
- [Data portability](data-portability.md) — Excel (.xlsx)
  import/export, backup/restore, audit viewer, school settings.

## AI comments

- [AI safety](ai-safety.md) — teacher-approval gate, PII-free
  provider payload, invented-score rejection, audit trail, and the
  limits of the synthetic/mock evaluation harness.
- [AI provider setup](ai-provider-setup.md) — `EDUASSESS_AI_*`
  environment variables, error codes, timeout/retries, monthly cap,
  usage/cost accounting, privacy checklist.

## Django layer

- [Django integration](django.md) — installing `eduassess_django`,
  URLs, admin, views, permissions, settings.
- [JSON API](api.md) — staff-authenticated results, broadsheet,
  analytics, transcript, promotions, and AI-usage endpoints.
- [Teacher scope, bulk & verification](teacher-scope-bulk-verification.md)
  — opt-in teacher assignment scoping, bulk and template comment
  generation, report verification codes (v1.1.0).
- [Register, registration, promotion & rollover](register-registration-promotion-rollover.md)
  — daily attendance register, subject registration/electives,
  promotion batch workflow, term rollover helper (v1.2.0).
- [Awards, moderation, simulator & comparison](awards-moderation-simulator-comparison.md)
  — merit awards and certificates, score moderation workflow,
  grade boundary simulator, class/arm comparison (v1.3.0).
- [Guardian access](guardian-access.md) — signed, expiring,
  revocable guardian report links, staff dashboard, API keys, and
  the recorded-only notification outbox.
- [Guardian portal, releases, announcements & comment quality](guardian-portal-releases-announcements.md)
  — staff-linked guardian accounts (no self-signup, host provides
  login), result-release scheduling (no row = released),
  audience/window announcements with recorded-only notifications,
  and comment-quality analytics with explicit denominators
  (v1.4.0).
- [CA components, GPA mode, interventions & class lists](components-gpa-interventions-class-lists.md) —
  component-derived CA with precedence/labelling, credit units and
  GPA/CGPA, the staff-only intervention list, and printable
  register/score-sheet/seating lists (v1.5.0).
- [Exam timetable, ID cards, email dispatch & data quality](timetable-id-cards-email-data-quality.md)
  — clash-checked exam slots with printable timetables and a
  guardian-portal view, printable student ID cards, the
  host-configured `dispatch_outbox` email command (dry-run by
  default), and the staff data-quality dashboard with denominators
  (v1.6.0).
- [Question bank, quizzes & result SMS](question-bank-quizzes-sms.md)
  — staff-only answer keys and CSV format, deterministic paper
  assembly with separate STAFF ONLY marking schemes, online
  quizzes by one-student access code (no student accounts,
  server-checked time limit, teacher-marked short/essay), and
  generation-only result SMS text with GSM/Unicode segment
  warnings (v1.7.0).
- [Assignments, rubrics, mastery & meetings](assignments-rubrics-mastery-meetings.md)
  — homework by one-student submission code or paper record with
  server-computed lateness, weighted rubric grading with stored
  selections, learning-objective mastery with denominators and a
  minimum-evidence rule, and clash-proof parent-teacher meeting
  booking (v1.8.0).
- [Fees, library, behaviour & clinic](fees-library-behaviour-clinic.md)
  — recorded-only fees ledger with no payment gateway (Decimal
  balances, invoice/receipt printing, defaulter denominators),
  library loans/reservations with overdue list, behaviour points
  with house/class totals and no negative leaderboard, and a
  privacy-strict clinic log restricted to the designated health
  role group, audited, excluded from backups by default
  (v1.9.0).
- [Deployment](deployment.md) — Docker/Render/Railway/VPS, env
  table, HTTPS and guardian-link notes, backups.

## Privacy, localisation, and releases

- [Privacy & retention](privacy-and-retention.md) — data inventory,
  PII-to-AI invariant, retention/purge, upload limits, log
  redaction, dependency policy.
- [Localisation](localisation.md) — current English-only status and
  how translations can be contributed (issue #5).
- [API stability](api-stability.md) — what v1.0.0 promises about the
  public code/API surface and what may still change.
- [Release notes for v1.0.0](release-notes-1.0.0.md) — what the
  1.0.0 stability release contains and what remains post-1.0.
- [Releasing](releasing.md) — maintainer checklist: verify, build
  sdist/wheel, tag, GitHub release, PyPI when ready.

## Project

- [README](../README.md) — overview and honest status.
- [Roadmap](../ROADMAP.md) — what v1.0.0 means and the post-1.0
  work that remains (real-provider evaluation, pilot feedback, CI,
  PyPI decision, translations, sourced presets, notification
  sending, Docker CI build).
- [Contributing](../CONTRIBUTING.md) — dev setup, tests, and the
  synthetic-data-only rule.
- [Code of conduct](../CODE_OF_CONDUCT.md)
- [Security policy](../SECURITY.md) — how to report a vulnerability
  privately.
- [Changelog](../CHANGELOG.md)
