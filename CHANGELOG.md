# Changelog

All notable changes to this project will be documented here.
Format follows Keep a Changelog; versions follow Semantic Versioning.

## [Unreleased]

## [1.9.0] - 2026-12-17

Additive minor release: no breaking changes to the frozen v1.0.0
surface or the 1.1.0-1.8.0 additions. With no invoices, books,
behaviour records or clinic visits created, behaviour is exactly
as before. Still synthetic data only, mock AI provider by
default, no live school users or pilot, and no real-provider
evaluation yet (issue #4). See
docs/fees-library-behaviour-clinic.md.

### Added
- Fees ledger, recorded-only with no payment gateway (core
  `eduassess.fees`: `FeeLineInfo`, `FeePaymentInfo`,
  `InvoiceSummary`, `invoice_summary`, `defaulter_summary`,
  `format_money`, invoice/receipt HTML+PDF renderers; Django
  `FeeInvoice`, `FeeLineItem`, `FeePayment`, migration `0017`,
  `SchoolSettings.currency_label`). Staff `fees/` + detail,
  printable invoice/receipt, `fees/defaulters/` with
  denominators; Decimal money, overpayment shown as credit,
  school-configured currency label never converted. Guardians
  see only their own child's fees in the portal; scope-limited
  teachers are refused the whole fees surface.
- Library (core `eduassess.library`: `LoanInfo`,
  `ReservationInfo`, `loan_status`, `is_overdue`,
  `overdue_days`, `next_reservation`, `reservation_queue`;
  Django `LibraryBook`, `BookCopy`, `LibraryLoan`,
  `LibraryReservation`). Staff `library/`, `library/loans/`
  (issue/return/overdue) and `library/reservations/`; one
  active loan per copy via conditional unique constraint,
  return promotes the first waiting reservation, no fines
  computed. Guardian own-child portal view.
- Behaviour points (core `eduassess.behaviour`:
  `BehaviourRecordInfo`, `PointsSummary`, `summarise_points`,
  `points_by_student`, `points_by_group`, example
  `BEHAVIOUR_CATEGORIES`; Django `BehaviourRecord`,
  `Student.house`). Staff `behaviour/` with house totals when
  houses are set, else class totals; deliberately no public
  negative-points leaderboard. Guardian own-child summary;
  staff-only detail notes never reach the portal.
- Clinic/health log, privacy-strict (core `eduassess.clinic`:
  `ClinicVisitInfo` with no staff-notes/diagnosis fields,
  `guardian_clinic_summary`, `clinic_visit_counts`; Django
  `ClinicVisit`). Staff `clinic/` restricted to the designated
  health role group (`EDUASSESS_HEALTH_GROUP`, default
  `EduAssess Health`) plus superusers — ordinary staff get 403,
  including in the admin. No diagnosis field and no medical
  claims; every access audited without note text; guardians
  see only their own child's guardian summary.
- Additive backup sections `fee_invoices` (nested line items
  and payments, money as strings), `library_books`,
  `book_copies`, `library_loans`, `library_reservations` and
  `behaviour_records` (older backups restore unchanged).
  Clinic visits are **excluded from backups by default** and
  included only with the explicit opt-in
  (`export_backup(include_clinic=True)` /
  `manage.py export_backup --include-clinic`); the backup
  download page never includes them.

### Changed
- Version 1.9.0 (single-sourced as before). `SECURITY.md`
  supported line is now latest 1.9.x.

## [1.8.0] - 2026-12-17

Additive minor release: no breaking changes to the frozen v1.0.0
surface or the 1.1.0-1.7.0 additions. With no assignments,
rubrics, objectives or meeting events created, behaviour is
exactly as before. Still synthetic data only, mock AI provider by
default, no live school users or pilot, and no real-provider
evaluation yet (issue #4). See
docs/assignments-rubrics-mastery-meetings.md.

### Added
- Assignments/homework (core `eduassess.assignments` lateness and
  scaling helpers; Django `Assignment` + `AssignmentSubmission`,
  migration `0016`). Staff `assignments/` + detail: one-student
  submission codes at `assignment-submit/<code>/` (hash only
  stored, shown once, rate-limited, generic 404s), staff-recorded
  paper submissions, server-computed late flag, grading with
  feedback, explicit audited apply-to-CA-component. Guardians see
  their own child's class assignments in the portal and via
  signed links (`guardian/<token>/assignments/`).
- Rubrics (core `eduassess.rubrics`: `Rubric`, `RubricCriterion`,
  `RubricLevel`, `validate_rubric`, `parse_rubric_spec`,
  `grade_rubric`, `render_rubric_html`; Django `Rubric`). Staff
  builder `rubrics/` + printable sheet; weighted totals normalise
  each criterion by its own maximum; per-criterion selections are
  stored on graded submissions.
- Learning objectives and mastery (core `eduassess.mastery`:
  `Evidence`, `MasteryResult`, `compute_mastery`; Django
  `LearningObjective`, objective links on `Question`, `Score` and
  `Assignment`). Staff `objectives/` linking, class heatmap
  `objectives/mastery/`, student view, guardian own-child view.
  Denominators always shown; below the minimum-evidence rule
  (`EDUASSESS_MASTERY_MIN_EVIDENCE`, default 3) mastery is
  labelled insufficient evidence with no percentage.
- Parent-teacher meeting slots (Django `MeetingEvent`,
  `MeetingSlot`, `MeetingBooking`). Staff `meetings/` + roster;
  guardian portal booking, one active booking per child per
  event and per slot enforced by conditional unique constraints;
  cancellation by either side audited; no external calendar.
- Additive backup sections `rubrics`, `learning_objectives`,
  `assignments`, `assignment_submissions`, `meeting_events`,
  `meeting_slots`, `meeting_bookings` (older backups restore
  unchanged; submission access-code hashes are excluded).

### Changed
- Version 1.8.0 (single-sourced as before). `SECURITY.md`
  supported line is now latest 1.8.x.

## [1.7.0] - 2026-12-17

Additive minor release: no breaking changes to the frozen v1.0.0
surface or the 1.1.0–1.6.0 additions. With no questions entered
and online quizzes not enabled, behaviour is exactly as before.
Still synthetic data only, mock AI provider by default, no live
school users or pilot, and no real-provider evaluation yet
(issue #4). No question content ships with the package and
nothing is presented as exam-board material. See
docs/question-bank-quizzes-sms.md.

### Added
- Question bank (core `eduassess.question_bank`: `BankQuestion`,
  `validate_question`, `parse_questions_csv`,
  `export_questions_csv`, zero-dependency; Django `Question`
  model, migration `0015`). Staff `question-bank/` with CSV
  import (MCQ options separated by `|`, answer by letter or exact
  option text, per-line errors with valid rows still importing),
  staff-only CSV export including answer keys (formula-escaped),
  and delete. Answer keys/model answers are staff-only data and
  never reach student/guardian surfaces except as question text
  and options on a quiz attempt.
- Paper assembly and marking schemes (core `assemble_paper`,
  `mark_mcq`, paper/scheme HTML/PDF renderers; Django `Quiz` +
  `QuizQuestion` models). Deterministic selection for a recorded
  seed; insufficient buckets raise/list every shortfall instead
  of silently padding from the wrong topic/difficulty; no
  duplicate questions on a paper. Marks/type/correct answer are
  snapshotted at assembly. `quizzes/` (+ detail, `paper/`,
  `paper.pdf`, `scheme/`, `scheme.pdf`): the paper never contains
  answers or explanations, the scheme is labelled STAFF ONLY.
- Online quizzes (Django `QuizAttempt` model): off until staff
  enable them; students have no accounts and sit one attempt per
  one-student access code at `quiz/<code>/` (only the code hash
  is stored, shown once at issue). Optional time limit enforced
  server-side; MCQ auto-marked on submission; short/essay answers
  stay pending until teacher marking
  (`quizzes/<pk>/attempts/<id>/mark/`). Applying a score to a CA
  component (`quizzes/<pk>/attempts/<id>/apply-component/`) is
  an explicit, audited staff action, never automatic.
- Result SMS text generation (core `eduassess.sms_text`:
  `gsm_septets`, `sms_segments`, `format_result_sms`,
  `result_sms_csv`). Staff `sms-results/` + CSV: per-student
  average/position/verification-code summaries fitted to a
  segment limit, `₦` and curly punctuation transliterated to
  stay GSM, Unicode names warned about (70/67-char segments).
  Generation only — nothing is sent, no provider credentials are
  held, and the CSV `phone` column is blank for the school to
  fill from its own records.
- Additive backup sections `questions`, `quizzes`,
  `quiz_questions` and `quiz_attempts` (older backups restore
  unchanged; quiz access-code hashes are excluded).

### Changed
- Version 1.7.0 (single-sourced as before). `SECURITY.md`
  supported line is now latest 1.7.x.

## [1.6.0] - 2026-12-17

Additive minor release: no breaking changes to the frozen v1.0.0
surface or the 1.1.0–1.5.0 additions. With no exam slots created
and no dispatch run, behaviour is exactly as before. Still
synthetic data only, mock AI provider by default, no live school
users or pilot, and no real-provider evaluation yet (issue #4).
See docs/timetable-id-cards-email-data-quality.md.

### Added
- Exam timetable (core `eduassess.timetable`: `ExamSlotInfo`,
  `detect_clashes`, printable HTML/PDF, zero-dependency; Django
  `ExamSlot` model, migration `0014`). Staff `exam-timetable/`
  with class/venue/invigilator clash detection across same-date
  slots: a clashing slot is not saved silently — warnings render
  and saving anyway requires explicit confirmation; blocked,
  confirmed, plain and delete actions are audited. Printable
  per-class timetable HTML/PDF with branding, teacher-scope
  respected; guardian portal shows only the child's own class
  timetable (`portal/students/<pk>/timetable/`).
- Student ID cards (core `eduassess.id_cards`): printable sheets
  and PDF per class (`id-cards/`), branding, deterministic
  `EA-ID-…` checksum code over student ID + class, labelled photo
  placeholder box (no photo upload), active students only.
- Email dispatch: `dispatch_outbox` management command, dry-run
  by default; `--send` dispatches `channel=email`,
  `status=pending` outbox rows through the host project's Django
  email backend only (no credentials in the app;
  `DEFAULT_FROM_EMAIL` sender). Rows are marked `sent`/`sent_at`
  only on backend success; failures stay pending with
  `retry_count` incremented and truncated `last_error` recorded.
  Announcement, SMS/WhatsApp and `not_configured` rows are never
  dispatched. `--limit` caps a run.
- Data-quality dashboard: staff `data-quality/` + CSV with
  count/denominator/percentage and fix links for missing scores
  per subject, pending-comment ageing buckets, duplicate names
  within class and duplicate student IDs, attendance register
  gaps and missing summaries, orphan subject registrations, and
  expired/revoked guardian links. Read-only; teacher-scope
  respected; CSV formula-escaped.
- Additive backup section `exam_slots` (older backups restore
  unchanged).

### Changed
- Version 1.6.0 (single-sourced as before). `SECURITY.md`
  supported line is now latest 1.6.x.

## [1.5.0] - 2026-12-17

Additive minor release: no breaking changes to the frozen v1.0.0
surface or the 1.1.0/1.2.0/1.3.0/1.4.0 additions. With no CA
components configured and no subject credit units set, behaviour is
exactly as before. Still synthetic data only, mock AI provider by
default, no live school users or pilot, and no real-provider
evaluation yet (issue #4). Example scales/thresholds are labelled
examples, not national or institutional claims. See
docs/components-gpa-interventions-class-lists.md.

### Added
- CA components (core `eduassess.components`: `AssessmentComponent`,
  `derive_ca_total`, zero-dependency; Django `AssessmentComponent` +
  `ComponentScore` models, migration `0013`, managed on the
  school-settings page). Derived CA = weighted sum of component
  percentages scaled to the CA maximum, rounded to two decimals.
  Precedence: any recorded component score for a
  student/subject/term/session means derived CA wins over manual CA
  and is labelled (`†` in results/broadsheet/student pages,
  `ca_source: "components"` in the API). Missing components are
  excluded and weights renormalised — never zero; a recorded zero
  counts in full. Score-grid component columns; `component:<name>`
  CSV import/export columns (unknown components flagged in the dry
  run and rejected before any write).
- Tertiary GPA mode (core `eduassess.gpa`): subject credit units,
  school-editable grade-point scale (labelled example 5.0 scale by
  default), semester GPA and unit-weighted CGPA, `gpa-summary/`
  page + CSV + `api/gpa-summary/`, and a GPA/CGPA section on
  transcripts (HTML/PDF/CSV/API) when units are present. No units =
  unchanged behaviour; no-data GPAs are `None`, never 0.
- Intervention/remedial list (core `eduassess.intervention`):
  below pass in configured core subjects, declining term trend and
  attendance risk (explicit summary wins over the register), each
  flag with reasons and denominators, thresholds school-configured
  with labelled example defaults. Staff-only `interventions/` page
  + CSV + `api/interventions/`; no guardian exposure.
- Printable class lists (core `eduassess.class_lists`): register
  list, blank score sheet (component columns when configured) and
  seating list (alphabetical, or random with a deterministic seed
  printed on the list), HTML + PDF with branding, teacher-scope
  respected (`class-lists/`, `class-lists/print/`,
  `class-lists/print.pdf`).
- Additive backup sections for CA components and component scores;
  subject credit units and GPA-scale/intervention settings ride
  additively in existing sections (older backups restore unchanged).

### Changed
- Version 1.5.0 (single-sourced as before). `SECURITY.md`
  supported line is now latest 1.5.x.

## [1.4.0] - 2026-12-17

Additive minor release: no breaking changes to the frozen v1.0.0
surface or the 1.1.0/1.2.0/1.3.0 additions. Still synthetic data
only, mock AI provider by default, no live school users or pilot,
and no real-provider evaluation yet (issue #4). See
docs/guardian-portal-releases-announcements.md.

### Added
- Guardian portal: staff-linked guardian accounts (no self-signup;
  the host project provides login/passwords), each guardian seeing
  only their linked students' teacher-approved reports, with
  other students indistinguishable from nonexistent. Signed
  guardian report links are unchanged and keep working alongside.
- Result-release scheduling: staff can hold one
  class/term/session's guardian visibility until a release time
  and unrelease (clear the time; the row stays explicitly
  unreleased) to withdraw it. No release row means released
  (pre-v1.4 behaviour), so upgrading hides nothing; staff
  visibility is never gated and unreleasing deletes nothing.
- Announcements: staff notices targeted at a guardian audience,
  visible only inside their start/end window. Notification rows
  are recorded in the existing outbox only — nothing is ever sent
  by this app.
- Comment-quality analytics (core `eduassess.comment_analytics`:
  `edit_similarity`, `summarise_comment_quality`, zero-dependency;
  staff `comment-analytics/` page): approval/edit/reject rates
  over decided comments and median draft-to-final edit similarity,
  overall and by source (AI vs template), denominators explicit,
  rates are no-data (never 0%) when nothing is decided,
  small-sample label under 10 decided, no student names.
  Mock-provider drafts count under the AI source; similarity
  measures teacher edits, not AI quality.
- Additive backup sections for guardian account links, release
  settings and announcements (older backups without them still
  restore; passwords, token hashes and recipients stay excluded).

### Changed
- Version 1.4.0 (single-sourced as before). `SECURITY.md`
  supported line is now latest 1.4.x.

## [1.3.0] - 2026-12-17

Additive minor release: no breaking changes to the frozen v1.0.0
surface or the 1.1.0/1.2.0 additions. Still synthetic data only,
mock AI provider by default, no live school users or pilot, and
no real-provider evaluation yet (issue #4). See
docs/awards-moderation-simulator-comparison.md.

### Added
- Merit awards (core `eduassess.awards`): overall top N, subject
  best, most improved across terms, perfect attendance from the
  daily register — computed from real data, ties always included,
  criteria and denominators stated per award. Certificates
  (`eduassess.certificates`): HTML/PDF with school branding and
  verification code, bulk ZIP with manifest; Django `awards/`
  page per class/term, certificate endpoints recompute awards
  and 404 anything the data does not produce.
- Score moderation workflow: `ModerationRecord` model (migration
  `0011`) — propose with mandatory reason, approver gate with
  separation of duties, originals preserved, reversible, stale
  or superseded changes refused, every transition audited.
  Moderated subjects marked additively (`*` in
  results/broadsheet/student pages, `moderated` flags in API).
  Additive `moderation_records` backup section.
- Grade boundary simulator (core `eduassess.simulator`, pure):
  what-if bands and CA/exam weights previewing distribution,
  pass rate, means and changed-grade count versus current;
  Django `simulator/` page and `api/simulator/` write nothing —
  applying is only via the existing school-settings flow.
- Class/arm comparison analytics: `class-comparison/` page and
  CSV — average, pass rate, per-subject heat table, register
  attendance rate, denominators everywhere, small-cohort
  warning under 10 students, teacher-scope respected.

### Changed
- Version 1.3.0 (single-sourced as before). `SECURITY.md`
  supported line is now latest 1.3.x.

## [1.2.0] - 2026-12-17

Additive minor release: no breaking changes to the frozen v1.0.0
surface or the v1.1.0 additions. Still synthetic data only, mock
AI provider by default, no live school users or pilot, and no
real-provider evaluation yet (issue #4). See
docs/register-registration-promotion-rollover.md.

### Added
- Daily attendance register: `AttendanceRecord` model (student,
  date, term/session, present/absent/late/excused, marked_by;
  migration `0010`), whole-class register grid
  (`attendance-register/`, default present, bulk save, audit),
  per-class CSV export with formula-injection escaping,
  teacher-scope respected. Report-card attendance precedence: an
  explicit term summary wins; otherwise the summary is derived
  from daily records (present+late = present, absent = absent,
  excused counts toward total only).
- Subject registration/electives: `StudentSubjectRegistration`
  model (migration `0010`), class bulk-assign + per-student
  electives UI (`subject-registration/`) and
  `api/subject-registrations/` (staff-session writes), idempotent
  and audited. When registrations exist for a student/period,
  only registered subjects count toward results/broadsheet/
  analytics/report; unregistered-subject scores are kept and
  flagged as import dry-run `warnings` (never silent drops,
  never invalid). No registrations = pre-v1.2 behaviour.
- Promotion batch workflow: `promotion-batch/` preview of engine
  decisions with reasons (writes nothing), staff confirm with
  per-student overrides (mandatory recorded reason, incl.
  resolving `review`), apply finalizes via the approver gate,
  moves promoted students to the target class, writes
  `PromotionRecord` audit rows, idempotent re-apply.
  `promotion_batch` management command, dry-run by default.
- Term rollover helper: `term-rollover/` checklist page and
  `term_rollover` management command (dry-run by default):
  copies subject registrations to the new term/session
  idempotently (electives preserved), optional guardian-link
  archiving for the old period, counts preview. Classes are
  reused; no students are moved by rollover itself.
- Additive backup sections `attendance_records`,
  `subject_registrations`, `promotion_records` (natural keys;
  older backups still restore).

### Changed
- Version 1.2.0 (single-sourced as before). `SECURITY.md`
  supported line is now latest 1.2.x.

## [1.1.0] - 2026-12-17

Additive minor release: no breaking changes to the frozen v1.0.0
surface. Still synthetic data only, mock AI provider by default, no
live school users or pilot, and no real-provider evaluation yet
(issue #4). See docs/teacher-scope-bulk-verification.md.

### Added
- Teacher assignment scoping: `TeacherAssignment` model (user +
  class + optional subject, migration `0009`), admin registration,
  backup/restore section (additive; old backups restore unchanged).
  Opt-in `EDUASSESS_ENFORCE_TEACHER_SCOPE` (default off = v1.0
  behaviour); when on, non-exempt staff (superusers/approvers
  exempt) are filtered/403'd to assigned classes/subjects across
  results, broadsheet, analytics, score grid, CSV/XLSX import
  (validate-before-write, imports nothing on rejection), reports,
  transcripts, generation and guardian links. API-key-only requests
  are not teacher-scoped.
- Bulk comment generation for a class + term/session (UI
  `bulk-generate/`, API `POST api/bulk-generate-comments/`,
  `bulk_generate_comments` management command with `--dry-run`):
  eligible = active, has scores, no pending/approved/edited comment;
  idempotent re-runs skip with reasons; monthly cap/rate limit
  respected; per-student generated/skipped/failed report; drafts
  are pending only, never auto-approved.
- No-AI template comments: core `eduassess.comment_templates`
  (deterministic band/strength/weakness wording, school-editable
  safe-placeholder templates, labelled "Template-generated comment
  (not AI)"), `source=template` on single/bulk/API generation,
  `provider="template"` provenance, `EDUASSESS_COMMENT_TEMPLATES`
  setting. Works with no AI configured; excluded from AI cap/usage.
- Report verification codes: core `eduassess.verification`
  (`EA-XXXX-XXXX-XXXX`, checksum over student ID/term/session/
  scores, no PII; HMAC when secreted), printed on HTML/PDF/bulk
  ZIP/guardian reports, staff `verify-report/` page and
  `POST api/verify-report/` returning match/no-match only
  (rate-limited, audited without the code). Renderers accept
  `verification_code=` (`False`/`""` reproduces pre-1.1 output).
- Nine new `eduassess.__all__` exports (template + verification
  names); `docs/teacher-scope-bulk-verification.md`.

### Changed
- Version 1.1.0 (single-sourced as before). `SECURITY.md` supported
  line is now latest 1.1.x.

## [1.0.0] - 2026-12-17

Stable code/API release. v1.0.0 freezes the public surface built
across v0.1-v0.9 and commits to semantic versioning for it. It is
not a production-validation claim: there are still no live school
users or pilot, and the AI evaluation has not yet been run against
a real provider (mock provider, synthetic data only; issue #4).
See docs/release-notes-1.0.0.md and ROADMAP.md for what remains.

### Added
- `docs/api-stability.md`: stable surface (the 56 names in
  `eduassess.__all__`, the six `eduassess` CLI subcommands with
  flags/exit codes, Django JSON API endpoint paths and response
  shapes including the wrapped broadsheet/analytics shapes,
  `api/health/`, guardian-link shapes, auth error bodies,
  pagination keys, and `EDUASSESS_*` environment/setting names),
  experimental/internal surface (underscore names, undocumented
  module paths, template internals, recorded-only notification
  outbox, non-English AI/i18n scaffold, AI wording and
  `PROMPT_VERSION` value), and the semver/deprecation policy
  (replacement first, at least one minor with a deprecation
  warning where practical, removal only in the next major;
  security/bug-fix exemption noted here).
- Backwards-compatibility tests (`tests/test_v10_compat.py`):
  frozen `__all__` importability, version single-source
  assertions, key public-function behaviour, CLI `--help` for the
  top level and every subcommand, and JSON API endpoint/key pins.
- `docs/index.md` documentation table of contents, `FAQ.md`
  (honest status: mock vs real AI, no users yet, example grading
  presets, recorded-only notifications), `examples/README.md`
  gallery, `CODE_OF_CONDUCT.md`, refreshed `CONTRIBUTING.md`
  (dev setup, test/eval commands, synthetic-data-only rule), and
  `docs/release-notes-1.0.0.md`.
- `ROADMAP.md` reframed post-1.0: real-provider evaluation (#4),
  pilot feedback, CI active on GitHub, PyPI decision, sourced
  presets (#3), localisation (#5), notification sending.

### Changed
- Version 1.0.0, single-sourced from `eduassess.__version__`
  (pyproject dynamic version; `eduassess_django.__version__`
  equality test-enforced). Development Status classifier is now
  `5 - Production/Stable`; Apache licence classifier added.
- `SECURITY.md` supported versions: latest 1.0.x.
- README honest-status block updated to the v1.0.0 stability
  framing (no users/pilot, mock/synthetic eval, CI possibly
  inactive, not on PyPI).

## [0.9.0] - 2026-12-17

### Added
- Core `eduassess.security` (zero-dependency): CSV
  formula-injection escaping applied to all CSV exports,
  `safe_filename`, upload-size checks, zip entry/size/ratio
  guards (traversal/symlink/duplicate rejection), log redaction
  (`redact_text`/`RedactingFilter` — keys, bearer tokens,
  passwords, guardian-link tokens), fixed-window rate limiter
  with injectable clock, retention cutoff helper. Bulk ZIP gains
  PDF-count/total-size caps.
- Django `SecurityHeadersMiddleware`: CSP (no inline script;
  documented `style-src 'unsafe-inline'`), nosniff, referrer and
  permissions policies, frame denial, COOP; never overwrites
  view-set headers. Configurable via `EDUASSESS_CSP` /
  `EDUASSESS_SECURITY_HEADERS_ENABLED`.
- Cache-based rate limiting on guardian report links, API-key
  auth failures (failures only) and comment generation
  (`EDUASSESS_RATE_LIMIT_*`); generic 429 + `Retry-After`, no
  enumeration leak; fail-open on cache errors, documented.
- Upload size/type limits on CSV/XLSX/backup imports, checked
  before reading (`EDUASSESS_MAX_UPLOAD_BYTES` /
  `EDUASSESS_MAX_BACKUP_BYTES`); audit CSV export escaped.
- `purge_expired` management command (dry-run default) for
  expired guardian links, old notification outbox and old audit
  rows (`EDUASSESS_RETENTION_*_DAYS`).
- Hardened production settings example: env-gated secure
  cookies, HSTS, SSL redirect, session age/browser-close,
  structured logging with redaction filter; generic 404/500
  templates.
- `docs/privacy-and-retention.md`, expanded `SECURITY.md`
  (supported versions, disclosure, hardening checklist), and
  `ROADMAP.md` toward v1.0 with honest remaining gaps.

## [0.8.0] - 2026-12-17

### Added
- Core `eduassess.branding`: `SchoolBranding` (name/motto/
  address, validated `#RRGGBB` primary colour, validated logo
  URL — `javascript:`/`data:`/protocol-relative rejected, never
  fetched) and `ReportLayout` (classic/compact, show/hide
  domains/attendance/remarks/promotion/position, footer text),
  WCAG `contrast_ratio`/`best_text_colour`/`contrast_warning`.
  Report HTML/PDF, bulk ZIP and transcript accept
  `branding=`/`layout=`; defaults preserve prior output.
- Django branding/layout settings (migration `0007`) on the
  school settings page with preview and contrast warning;
  applied to reports, bulk, guardian page/PDF, dashboard and
  transcript. Resolution DB → `EDUASSESS_BRANDING`/
  `EDUASSESS_REPORT_LAYOUT` settings dicts → core defaults.
- Performance: indexes on hot paths (migration `0008`), N+1
  fixes (prefetch/select_related, query-count smoke checks),
  versioned broadsheet/analytics caching with explicit
  invalidation on score save/import/grid/backup/settings
  (per-worker LocMem caveat documented).
- Deployment: `Dockerfile` (non-root, env-driven, healthcheck),
  demo-labelled `docker-compose.yml`, `deploy` extra
  (gunicorn), production settings example refusing missing/
  placeholder secrets, `docs/deployment.md`. Image verified
  statically only — not built in CI here.
- Accessibility (skip-link, focus styles, aria, lang) and i18n
  scaffold (`{% trans %}` markers, English `.po` stub,
  `docs/localisation.md`; translations wanted, issue #5).

## [0.7.0] - 2026-12-17

### Added
- Core `eduassess.xlsx_io`: zero-dependency `.xlsx` write/read
  (stdlib zip+XML, inline/shared strings, deterministic bytes,
  sheet selection, zip-bomb and DOCTYPE guards). Formulas are
  never executed — cached values only, uncached formulas rejected.
  `import_students_xlsx`/`validate_students_xlsx` reuse CSV
  validation with spreadsheet row numbers;
  `export_students_xlsx`/`export_results_xlsx`/
  `export_broadsheet_xlsx` mirror the CSV exports (missing subject
  is a blank cell, never 0). Verified readable by openpyxl and
  LibreOffice, and reads their output.
- Score entry grid (`score-grid/`): class+subject+term CA/exam
  entry for all students at once, per-cell validation, blank =
  unchanged (never zero), partial save with error summary, one
  audit entry per batch. Staff-only, CSRF, plain HTML.
- `results.xlsx`/`broadsheet.xlsx` downloads; import page accepts
  `.xlsx` with CSV-identical dry-run/errors.
- Backup/restore: versioned JSON (`schema_version: 1`) export via
  staff page and `export_backup`/`import_backup` commands.
  Secrets excluded entirely (API keys, guardian token hashes,
  notification recipients, user accounts) and named in the
  payload `excluded` list. Restore dry-runs with created/updated/
  conflict/error report, applies idempotently by natural keys.
- Audit log viewer (`audit/`, filter action/actor/date) + CSV
  export; `api/health/` (version, `db_ok`, `ai_configured`
  presence-only, counts) behind staff/API-key auth.
- Database-backed school settings (migration `0006`): weighting,
  CA/exam maxima, grade bands, domain traits, promotion rules
  with shared validation; resolution DB → Django settings → core
  defaults, unchanged behaviour when no row exists.
- `docs/data-portability.md`.

## [0.6.0] - 2026-12-17

### Added
- Core access helpers (`eduassess.access`): hashed expiring tokens
  (constant-time compare, timezone-aware expiry/revocation checks),
  pagination + search filtering, report-ready notification templates
  (email/SMS/WhatsApp; no scores in the message), and accessible
  inline SVG bar charts (escaped, `role="img"`, no external assets).
- Staff dashboard page: class/student counts, pending approvals,
  AI usage vs cap, recent audit, subject pass-rate and grade
  distribution charts with data tables alongside.
- Guardian report access: signed, expiring (1-365 days), revocable
  links per student + term/session (migration `0005`; only the token
  hash is stored). Staff issue/revoke UI + API; the public guardian
  view shows only that student's teacher-approved report and PDF.
  Unknown/expired/revoked/malformed/not-yet-approved all return the
  identical generic 404; access is audited; responses are
  `no-store`/`noindex`/`no-referrer`.
- API keys: hashed, revocable, scoped (`read` / `generate`; generate
  implies read), shown once at creation, staff-managed page.
  `Authorization: Bearer` or `X-Api-Key` alongside staff session
  auth; session POSTs keep CSRF protection. `api/results/` gains
  `?q=` search and `page`/`per_page` pagination with metadata
  (existing response keys preserved).
- Notification outbox (recorded-only): report-ready email/SMS/
  WhatsApp records rendered from real data, staff queue page, and
  `list_notification_outbox` management command. Nothing is sent:
  channels are `not_configured` unless the host sets
  `EDUASSESS_NOTIFICATION_<CHANNEL>_CONFIGURED`, and even then rows
  stay `pending` for the host's own sender.
- `docs/guardian-access.md`; API docs updated for key auth and
  pagination.

### Changed
- Version bumped to 0.6.0.

## [0.5.0] - 2026-12-17

### Added
- AI provider hardening (`eduassess.ai`): configurable timeout
  (`EDUASSESS_AI_TIMEOUT`) and bounded retries with exponential
  backoff (`EDUASSESS_AI_MAX_RETRIES`; timeouts, HTTP 429 and 5xx
  only — auth and malformed responses are not retried). Structured
  errors with stable codes: `not_configured`, `auth`, `rate_limit`,
  `timeout`, `invalid_response`, `monthly_cap_exceeded`. Error
  messages never include the provider response body or API key.
- Prompt versioning (`PROMPT_VERSION =
  "eduassess-report-comment/v2"`) recorded in core audit records and
  evaluation reports. Comment style options
  (`concise`/`detailed`/`encouraging`, validated) and a language
  parameter (BCP-47 scaffold; only English is tested — other codes
  are passed to the provider, output untested, teacher gate applies).
- Token/cost accounting from provider-reported usage only; absent
  usage is unknown (`None`), never estimated. Per-school monthly
  call cap helper (`MonthlyCallCap`, `check_monthly_cap`).
- Evaluation: markdown report generator (`eval --report FILE.md`)
  with per-check table, dataset SHA-256, prompt version and provider
  label; adversarial synthetic cases added (prompt injection in a
  subject name, unicode names/subjects, extreme scores, long
  punctuated subject names) plus a `no_injection_echo` check.
  Dataset is now 24 synthetic cases; mock labelling preserved.
- Django migration `0004_ai_provenance`: `prompt_version`, `style`,
  `language`, and provider-reported usage fields on
  `CommentApproval` (admin shows them read-only). Settings:
  `EDUASSESS_AI_STYLE`, `EDUASSESS_AI_LANGUAGE`,
  `EDUASSESS_AI_TIMEOUT`, `EDUASSESS_AI_MAX_RETRIES`,
  `EDUASSESS_AI_MONTHLY_CALL_CAP`. New staff API:
  `POST api/students/<pk>/generate-comment/` (201 pending suggestion,
  or 503 with reason code) and `GET api/ai-usage/`. HTML generate
  errors now show the reason code.
- Packaging: complete `pyproject.toml` (classifiers, keywords,
  project URLs, Django extra, template package data), `MANIFEST.in`,
  `docs/ai-provider-setup.md`, `docs/releasing.md`. Distribution
  artifacts are built locally for verification only and are not
  committed; nothing was published to PyPI.

### Changed
- Mock provider no longer echoes instruction-like or digit-bearing
  subject names in the comment body (exact names remain in the
  structured `strengths` list where validation checks them).
- Version bumped to 0.5.0.

## [0.4.0] - 2026-12-17

### Added
- Report-card completeness (`eduassess.domains`): attendance summary
  (validated present/absent/total counts, computed percentage),
  affective/psychomotor domain ratings (school-configured trait
  lists, 1-5 scale; example traits labelled as examples, no national
  claims), class-teacher/principal remarks with mandatory author
  attribution, and a promotion decision engine (school-configured
  minimum average, maximum failed subjects, core-subject pass;
  decision plus reasons from real numbers, `review` when data is
  missing).
- Report-card HTML/PDF and bulk ZIP include attendance, domains,
  remarks and promotion when provided; absent sections are omitted.
- Cumulative transcript across terms/sessions
  (`eduassess.transcript`): HTML, PDF and CSV, cumulative average
  weighted by subjects taken; empty terms contribute nothing.
- CSV dry-run validation (`validate_students_csv`, CLI
  `validate-csv`, Django import-page option): lists every row error
  with line numbers and imports nothing. Duplicate subject rows are
  now reported as errors.
- Django migration `0003_report_domains`: `Attendance`,
  `DomainRating`, `Remark`, `PromotionDecision` models plus
  `CommentApproval.generated_by`; admin registrations; report-data
  entry page; transcript page/PDF/CSV; `api/transcript/<pk>/` and
  `api/promotions/` endpoints.
- Role groups helper (teachers vs approvers) with optional
  approver-only approval/finalization and separation of duties
  (comment generator cannot approve their own comment) via
  `EDUASSESS_REQUIRE_APPROVER_GROUP` / `EDUASSESS_SEPARATION_OF_DUTIES`
  settings. Only finalized promotion decisions print.
- Documentation: `docs/report-card-domains.md`.

### Changed
- Version bumped to 0.4.0.

## [0.3.0] - 2026-12-17

### Added
- Term/session support: optional `term`/`session` on core `Student`
  and CSV import/export (backward compatible), `session` field on
  Django `Score`/`CommentApproval` with migration `0002_session`.
- Class broadsheet (`eduassess.broadsheet`): students x subjects
  matrix as data, CSV, and HTML; missing subjects are blank, never 0.
- Subject analytics (mean/median/pass rate/grade-band distribution)
  and student progress across terms (deltas, trend from real
  averages only).
- Bulk report cards (`eduassess.bulk`): ZIP of PDFs containing only
  teacher-approved comments, with a `manifest.json` listing skipped
  students and reasons. CLI `bulk-reports`; Django download button.
- Staff-authenticated JSON API (no DRF): `api/results/`,
  `api/broadsheet/`, `api/analytics/`; broadsheet and analytics
  pages in Django.
- Runnable demo project in `examples/django_demo/` with idempotent
  synthetic `seed_demo` command.
- CLI `broadsheet` and `analytics` subcommands.
- Documentation: `docs/broadsheet-and-analytics.md`, `docs/api.md`.

### Changed
- Version bumped to 0.3.0.

## [0.2.0] - 2026-12-17

### Added
- Django reusable app layer (`eduassess_django`, optional `django`
  extra): models, admin, and staff-only views for CSV import, results,
  the AI comment approve/edit/reject flow with stored audit trail, and
  report-card PDF download.
- PDF report cards via `eduassess.pdf_report.render_report_card_pdf`,
  enforcing the same teacher-approval gate as the HTML renderer.
- Expanded synthetic evaluation dataset (at least 18 cases; still
  synthetic data, mock provider by default).
- Documentation: `docs/quickstart.md`, `docs/ai-safety.md`, and
  `docs/django.md`, linked from the README.

### Changed
- Version bumped to 0.2.0 in `pyproject.toml` and
  `eduassess/__init__.py`.
- README updated for v0.2 features, documentation links, and roadmap
  (Django layer and PDF report cards marked done; real-provider
  evaluation, pilot feedback, PyPI release, and localisation next).
- Honest-status wording clarified: new project, synthetic-data testing,
  mock-provider evaluation, no live school users yet, and the CI
  workflow file is present in the repository source but may not be
  active on GitHub yet.

## [0.1.0] - unreleased
First public release candidate. Not yet published.

### Added
- Gradebook core: configurable CA/exam weighting, school-configured grade
  bands, competition ranking, class summary.
- CSV import/export for students and results.
- HTML report-card rendering (print-ready).
- AI report comments: OpenAI-compatible provider adapter (environment key
  only), deterministic mock provider, structured-output validation,
  invented-score rejection, PII-free provider payload, teacher
  approve/edit/reject gate with audit records, honest not-configured state.
- Evaluation harness on synthetic data: score accuracy, tone, invented
  facts, gendered language, PII and bias-invariance checks.
- CLI demo and eval commands; 25 unit tests.
