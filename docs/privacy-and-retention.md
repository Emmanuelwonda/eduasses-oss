# Privacy, data handling and retention

EduAssess handles student records, so the design keeps data local,
sends as little as possible anywhere else, and makes the remaining
flows explicit. This page inventories what data exists, what leaves
the system, and how long things should be kept.

> **Honest status:** this is a new, pre-1.0 project with no live
> school users yet; development and evaluation use synthetic data and
> the mock AI provider by default. This document describes technical
> safeguards, not legal advice and not compliance with any specific
> data-protection regime. The school/host deploying EduAssess decides
> its own lawful basis, retention periods and provider terms.

## Data inventory

The core package (`eduassess`) stores nothing: it computes over
objects the host application hands it. The Django layer
(`eduassess_django`) persists the following in the host's database:

| Data | Examples | Notes |
| --- | --- | --- |
| Student identity | student ID, name, class, term, session | Direct identifiers; the most sensitive category here |
| Results | subject CA/exam scores, totals, grades, average, position | Per term/session |
| Report-card extras | attendance, affective/psychomotor domain ratings, teacher/principal remarks, promotion decision | Remarks are free text staff write |
| AI comments | suggestion, teacher-approved/edited text, audit records (actor, action, timestamp) | Unapproved text is never printed or shown to guardians |
| Guardian links | SHA-256 hash of the token, student/term scope, expiry, revocation, access count/last access | The usable link itself is shown once and never stored |
| API keys | hash, short identifying prefix, scope, revocation | The key itself is shown once and never stored |
| Notification outbox | recipient contact, rendered "report ready" message, status | Recorded only; this app never sends. Messages contain no scores |
| School settings | grading bands, weights, domain traits, promotion rules, branding | Configuration, not student data |
| Staff accounts | Django users/groups for teachers and approvers | Managed by the host's Django project |

Exports and backups (CSV/XLSX downloads, broadsheets, transcripts,
bulk report-card ZIPs, JSON backups) contain student names and scores
and must be treated with the same care as the database itself, even
though secrets are excluded from backups (below).

## The PII-to-AI invariant

Report comments are drafted by an AI provider only from a payload
built by one function, `build_provider_payload()`, containing **only**
per-subject name/total/grade, the student's average and class
position, and a fixed instruction. It never contains the student's
name, student ID or class name. Tests assert this, and the evaluation
harness checks it per case plus bias invariance (the same scores
under a different name/ID/class must produce an identical payload).

Limits, stated plainly:

- Scores are still data about a student. Treat a real provider as a
  data processor: check the school's policy and the provider's
  retention/training terms before enabling one. The mock provider and
  the gradebook work fully offline, and with no key configured the
  state is honestly `not_configured`.
- Subject names are sent as configured. Never put student names or
  other personal details in subject names or other free-text fields
  that could reach a payload.
- In a very small class, a distinctive score pattern plus position
  could in principle be re-identifiable by someone who already knows
  the class. Removing direct identifiers cannot remove all inference
  risk.
- AI output is never trusted directly: invented numbers or unknown
  subjects reject the suggestion, and only teacher-approved text can
  be saved, printed or shown through a guardian link
  (see [ai-safety.md](ai-safety.md)).

## Guardian links

A guardian link is a bearer credential for one student's
teacher-approved report for one term/session: signed, expiring
(1–365 days, default 30), revocable immediately, stored only as a
SHA-256 hash, and shown once at issue time. Unknown, malformed,
expired, revoked and not-yet-approved links all return the identical
generic `404 "Report not found."`, and responses send
`Cache-Control: no-store`, `X-Robots-Tag: noindex` and
`Referrer-Policy: no-referrer`. Issue, access and revoke are audited.

Treat a link like a password for that report: send it only to the
guardian's own contact over HTTPS, prefer short expiries, revoke and
re-issue if it is forwarded, and rate-limit the `guardian/` path.
Guardian tokens and API keys are also masked by the log redaction
helpers (`eduassess.security.redact_text` / `RedactingFilter`), so
they should not end up in log files even if a URL is logged.
See [guardian-access.md](guardian-access.md).

## Retention and purging

The school/host sets retention periods per category — for example how
long expired/revoked guardian links, notification-outbox rows, AI
usage/audit records, exports and log files are kept after they stop
being operationally useful, and how long student records themselves
are kept after a student leaves. This project does not prescribe
those periods; record them in the school's own policy, including any
legal-hold exceptions, and review them periodically.

Mechanics provided for carrying a policy out:

- `eduassess.security.retention_cutoff(days, now)` computes a
  validated "delete records strictly older than this instant" cutoff
  (timezone-aware; a naive `now` is rejected rather than guessed).
- The Django layer provides a `purge_expired` management command for
  expiring operational records. It is **dry-run by default**: running
  it reports what would be deleted and deletes nothing; deletion
  happens only when the operator explicitly applies it (see the
  command's `--help` for the exact option in your version). Always
  run the dry run first, check the counts against your policy, and
  take a backup before applying.
- Purging the database does not purge copies: JSON backups, database
  backups, exported spreadsheets/ZIPs and log files need their own
  expiry, in their own storage, on the same policy.
- Deleting a student record is a host/school decision. There is no
  automated data-subject-request workflow; exports (CSV/XLSX,
  transcript, backup) support answering access requests manually.

## Backups: secrets excluded

The JSON backup export carries an explicit `excluded` list and never
exports secrets: API keys, guardian-link token hashes and
notification recipients are excluded entirely, so a backup file
cannot leak usable credentials. Guardian links and API keys must be
re-issued after a restore. Restore is an idempotent upsert and
dry-runs by default (`import_backup` writes only with `--apply`).

A backup still contains student names and scores: store and transfer
it encrypted, with access limited to the people who may see student
records. A full database backup (for disaster recovery including
staff users) additionally contains password/key hashes — protect it
at least as strictly. Test restores before you need them.
See [data-portability.md](data-portability.md) and
[deployment.md](deployment.md).

## Spreadsheet and archive safety

- **CSV formula injection:** string cells in CSV exports (students,
  results, broadsheet including subject headers, transcript) that
  begin — after any leading spaces/tabs/CR — with `=`, `+`, `-`, `@`,
  `|` or `%` are prefixed with a single quote
  (`eduassess.security.escape_csv_cell`), so a spreadsheet displays
  them as text instead of evaluating them as a formula. Only
  trigger-leading values change; ordinary names/subjects export
  byte-for-byte identically and round-trip exactly. A
  trigger-leading value that is exported and re-imported gains the
  protective quote — intentional, and visible rather than silent.
  Numbers passed as numbers are never escaped.
- **XLSX:** formulas are never executed on import (only a cached
  value is read; a formula with no cached value is rejected), macros
  are ignored, and malformed/oversized archives are rejected.
- **Upload limits:** the Django layer caps upload size via the
  `EDUASSESS_MAX_UPLOAD_BYTES` setting (core default
  `DEFAULT_MAX_UPLOAD_BYTES`, 5 MiB). ZIP/XLSX entry lists are
  validated before parsing (`validate_zip_entries`): no absolute or
  `..` paths, no backslash separators, no symlinks, no duplicate
  entries, and caps on entry count, per-entry and total uncompressed
  size, and compression ratio (zip-bomb heuristic).
- **Bulk exports:** a bulk report-card ZIP is capped by default at
  500 PDFs / 100 MiB of PDF bytes, and PDF filenames are flattened
  through `safe_filename`, so a hostile student ID cannot become a
  path inside the archive.

## Logs

Never log API keys, guardian links, passwords or full student
records. As a safety net, attach `eduassess.security.RedactingFilter`
to log handlers: it masks known key formats (`sk-...`, `eak_...`,
`gdl_...`), `Authorization`/`X-Api-Key` values, `password=`/`token=`
style assignments, URL userinfo passwords and guardian-link token
segments, while leaving ordinary prose alone. The health endpoint
reports only whether an AI provider is configured, never the key.

## Dependency policy

The core package has **zero runtime dependencies** — Python standard
library only — and the Django layer depends only on Django. That
keeps the supply-chain surface for student data as small as
possible: no third-party code parses uploads, renders reports or
talks to the AI provider. New runtime dependencies should be treated
as a security-relevant change requiring explicit justification and
review, not a convenience.
