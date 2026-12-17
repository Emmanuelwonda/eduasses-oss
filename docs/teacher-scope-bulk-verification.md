# Teacher scope, bulk comments, template comments, verification (v1.1.0)

All v1.1.0 additions are backwards-compatible (semver minor): nothing
in the frozen v1.0.0 surface was removed or renamed. Data in examples
and tests is synthetic; the AI provider in tests/demos is the labelled
mock provider. There are still no live school users.

## Teacher assignment scoping (opt-in)

`TeacherAssignment` rows link a staff user to a school class and,
optionally, one subject (blank subject = whole class). Manage them in
the Django admin. Enforcement is **off by default**
(`EDUASSESS_ENFORCE_TEACHER_SCOPE = False`), which preserves the exact
v1.0 behaviour.

With enforcement on, non-exempt staff (superusers and the approver
group are exempt) only see and edit their assigned classes/subjects:

- Cohort surfaces (results, broadsheet, analytics, XLSX exports,
  promotions, bulk report ZIP, dashboard, JSON API) are filtered to
  assigned classes.
- Single-student surfaces (detail, report HTML/PDF, report data,
  transcript, generate/decide comment, guardian links) return a clear
  `403` for unassigned classes.
- The score grid requires an assigned class and either a whole-class
  assignment or an assignment for that subject.
- CSV/XLSX import validates every row before writing; an unassigned
  class/subject (or moving a student out of an unassigned class)
  rejects the whole import and imports nothing.
- Whole-school admin surfaces (backup/restore, audit log, API keys,
  outbox, school settings) are exempt-only while enforcement is on.
- API-key-only requests are not teacher-scoped (keys are school-level
  credentials — scope them by read/generate and revoke as before).
- Assignments do not restrict the Django admin itself; host admin
  permissions still govern there.

Backup/restore gained an additive `teacher_assignments` section
(username, class, subject). Restore re-links only to users that
already exist (backups never carry accounts or passwords); older
backups without the section restore unchanged.

## Bulk comment generation

For a class + term/session, generate pending comment drafts for every
active student who has scores and no pending/approved/edited comment
yet (a rejected comment does not block regeneration). Re-running is
idempotent: students with an existing draft/approval are skipped with
a reason. **Nothing is ever auto-approved** — every draft waits for a
teacher decision, exactly like single generation.

- UI: `bulk-generate/` · API: `POST api/bulk-generate-comments/`
  (generate scope) · CLI:
  `python manage.py bulk_generate_comments --class-id ID --term "Term 1" [--session 2026/2027] [--source ai|template] [--dry-run]`
- `--dry-run` (and the UI/API equivalent) reports how many would be
  generated and writes nothing — no approvals, no audit rows.
- AI source reuses single generation per student, so the monthly cap
  and rate limit apply; hitting the cap stops the batch and records
  the remaining students as failed (`monthly_cap_exceeded`), other
  per-student failures are reported and the batch continues.
- The report lists generated / would-generate / skipped / failed
  student IDs with reasons and counts.

## Template comments (no AI needed)

Deterministic, offline comment drafts from the student's real scores:
band wording by average (example thresholds ≥75/≥60/≥45 — not a
national scale), strengths (subjects ≥70, else the strongest) and
next steps (subjects <50, else the weakest). Every draft is labelled
`Template-generated comment (not AI):` and stored with
`provider="template"` and the template version in its provenance, so
it can never be mistaken for AI output. The same teacher-approval
gate applies before anything prints.

- Core: `generate_template_comment(result, templates=None)` with
  school-editable `CommentTemplates` strings. Only safe placeholders
  are allowed (`{average}`, `{best_subject}`, `{best_total}`,
  `{weakest_subject}`, `{weakest_total}`, `{subject_count}`,
  `{strengths}`, `{weaknesses}`); anything else raises `ValueError`.
  No student name, ID or class is used.
- Django: choose `source=template` on the student page, bulk page,
  API or command. Override wording with the
  `EDUASSESS_COMMENT_TEMPLATES` dict setting (keys `excellent`,
  `good`, `developing`, `needs_support`). Works when no AI provider
  is configured, and template drafts do not count toward the AI
  monthly cap/usage.

## Report verification codes

Every report card (HTML, PDF, bulk ZIP, guardian page/PDF) now prints
a short code such as `EA-7K2M-9QX4-3D8P`. It is a checksum (HMAC in
the Django layer, keyed by `EDUASSESS_VERIFICATION_SECRET` or
`SECRET_KEY`) over the student ID, term/session and subject
totals/grades/average — it contains no name or other PII, and it is
not a password or access token. Changing any score, the term or the
student changes the code; position changes deliberately do not.

Staff can check a printed code at `verify-report/` or
`POST api/verify-report/` (read scope, rate-limited via
`EDUASSESS_RATE_LIMIT_VERIFY`). The answer is only match / no-match:
unknown student IDs return a generic no-match, and no other student's
data is exposed. Attempts are audited without recording the code.

Core helpers: `verification_code_for_result`,
`normalize_verification_code`, `verify_report_code`. The HTML/PDF
renderers accept `verification_code=` (default: auto-compute an
unsecreted checksum; pass a string to print a secreted code, or
`False`/`""` to omit the line and reproduce pre-1.1 output). An
unsecreted code is tamper-evident only against casual alteration —
anyone with the algorithm can recompute it — so hosts that need
forgery resistance should use the secreted Django codes.
