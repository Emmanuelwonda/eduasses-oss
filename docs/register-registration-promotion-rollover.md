# Attendance register, subject registration, promotion batch, term rollover (v1.2)

Additive minor release: the frozen v1.0.0 surface and the v1.1.0
additions are unchanged. Everything here is Django-layer workflow;
the zero-dependency core is untouched. Still synthetic data only,
mock AI provider by default, no live school users or pilot yet.

## Daily attendance register

`AttendanceRecord` (migration `0010`) stores one student's status
per school day: `present`, `absent`, `late`, or `excused`, with the
term/session it belongs to and who marked it. The staff page
`attendance-register/` marks a whole class in one grid (default
present, bulk save, one audit entry with per-status counts);
re-saving a date updates in place. `attendance-register.csv`
exports one class/period as `date,student_id,name,status` with
formula-injection escaping. Teacher-scope enforcement
(`EDUASSESS_ENFORCE_TEACHER_SCOPE`) applies as elsewhere.

**Precedence on report cards:** an explicit term summary
(`Attendance` row, entered by hand) always wins. When none exists
for the term/session, the summary is derived from daily records:
`days_present = present + late`, `days_absent = absent`, excused
days count toward `total_days` only (they lower the percentage
without being recorded as absence), `total_days` = all daily
records for the period. No records and no explicit summary means
no attendance section, exactly as before v1.2.

## Subject registration and electives

`StudentSubjectRegistration` (migration `0010`) records which
subjects a student is registered for in a term/session, flagged
`is_elective` when chosen per-student. The staff page
`subject-registration/` bulk-assigns subjects to a whole class and
adds/removes per-student electives; `api/subject-registrations/`
lists registrations (staff session or read/generate API key,
scope-filtered for staff) and accepts bulk assignment from a
staff session only (API-key scopes are read/generate, neither is a
general write scope). All writes are idempotent and audited.

When **any** registrations exist for a student in a term/session,
only registered subjects count toward that student's results,
broadsheet row, subject analytics and report card for the period.
Scores in unregistered subjects are kept in the database — never
silently dropped — and CSV/XLSX import dry-runs flag them as
`warnings` (shown on the import page; warnings never make a file
invalid). When no registrations exist for the student/period,
behaviour is exactly as before v1.2. The student picker on the
registration page lists scoped active students without pagination
(pilot scale); the attendance CSV export is per class/period.

## Promotion batch workflow

`promotion-batch/` previews the core engine's decision for every
active student in a class (decision, reasons, average, failed
subjects) without writing anything. Staff then confirm the batch
toward a target class, optionally overriding individual decisions
— an override (including resolving a `review`) requires a recorded
reason. Applying finalizes decisions through the existing
approver gate, moves promoted students to the target class
(not-promoted students stay), and writes one `PromotionRecord`
audit row per student (engine decision, override flag and reason,
from/to class, who applied it). Re-applying is idempotent:
students with an existing record for the period are skipped and
never moved twice. `review` decisions without an override are
skipped and reported. The `promotion_batch` management command
does the same from the CLI, dry-run by default (`--apply` to
write, `--username` of a staff/approver user required to apply;
no CLI overrides — resolve reviews on the page where the reason
is recorded).

One honest caveat: for a decision finalized before the batch ran,
the original engine decision is not stored separately, so the
record's `engine_decision` is the finalized decision and
`overridden` is false; contradicting overrides are refused rather
than diverging from the printed finalized decision.

## Term rollover helper

`term-rollover/` (and the `term_rollover` management command,
dry-run by default, `--apply` to write) previews and copies
subject registrations from one term/session to the next
(idempotent; electives preserved; re-running creates nothing
new), and can optionally revoke the old period's guardian links.
Classes are reused as-is — rollover creates no duplicate classes
and moves no students; move students with the promotion batch
first if the new term needs different class membership. It is a
whole-school surface: with teacher-scope enforcement on,
non-exempt staff are refused, mirroring backup/settings.

## Backup

Backups gain additive `attendance_records`,
`subject_registrations` and `promotion_records` sections
(natural keys; staff links restore as labels only, like the rest
of the backup). Older backups without these sections still
restore unchanged.
