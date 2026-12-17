# Exam timetable, ID cards, email dispatch & data quality (v1.6.0)

Additive minor release. Everything below is opt-in by use: with no
exam slots, no dispatch run, behaviour is exactly as before.
Synthetic data only in tests/demos, mock AI provider by default, no
live school users or pilot yet, and no real-provider evaluation yet
(issue #4).

## Exam timetable

Core `eduassess.timetable` (zero-dependency): `ExamSlotInfo`,
`detect_clashes`, `slot_end_time`, `render_timetable_html`,
`render_timetable_pdf`. Clash kinds are `class`, `venue` and
`invigilator`: two slots on the same date whose times genuinely
overlap (one ending exactly when the other starts is **not** a
clash) clash when they share the class, a non-empty venue, or a
non-empty invigilator label (case/whitespace-insensitive). One pair
can produce several clashes; messages name both subjects and times.

Django `ExamSlot` model (migration `0014`): class + subject,
term/session, date, start time, duration (1–720 minutes), venue and
invigilator label. Staff `exam-timetable/` lists slots per class
with add/delete and printable per-class HTML/PDF (branding applied).
Adding a slot runs clash detection against all same-date slots —
venue/invigilator clashes cross classes. A clashing slot is **not
saved silently**: the page re-renders with warnings and requires
the explicit confirm checkbox to save anyway; blocked attempts,
confirmed saves, plain creations and deletions are audited.
Teacher-scope is respected, and warnings about slots outside a
scoped teacher's classes are genericised. Guardians see only their
own child's class timetable at `portal/students/<pk>/timetable/`
(other children are indistinguishable from nonexistent); it shows
all terms by default, narrowed with `?term=&session=`.

## Student ID cards

Core `eduassess.id_cards`: `IdCard`, `id_card_code`,
`render_id_card_sheet_html`, `render_id_cards_pdf`. The printed code
is deterministic (`EA-ID-XXXXXX`, checksum over the student ID and
class label only — no name). Cards show name, class, student ID,
code and school branding, with a labelled **Photo placeholder box**:
there is no photo upload and no image is fetched or embedded.
Staff `id-cards/` chooser with printable HTML sheet and PDF per
class, active students only, teacher-scope respected.

## Email dispatch (host-configured)

The notification outbox stays recorded-only until an operator runs:

```
python manage.py dispatch_outbox            # dry run (default): sends nothing
python manage.py dispatch_outbox --send     # dispatch via host email backend
python manage.py dispatch_outbox --send --limit 50
```

- Only `channel=email`, `status=pending` rows dispatch.
  Announcement rows, SMS/WhatsApp rows and `not_configured` rows
  are never touched (`not_configured` honestly records that no
  sender was wired when the row was queued; re-queue or flip the
  status in admin if a sender now exists).
- Sending uses Django's `get_connection()`/`EmailMessage` with the
  **host project's** email settings only (`EMAIL_BACKEND`,
  `DEFAULT_FROM_EMAIL`, and whatever credentials the host keeps in
  its own environment). EduAssess stores no email credentials.
- A row is marked `sent` with `sent_at` only when the backend
  reports success. On failure it stays `pending`, `retry_count`
  increments and a truncated `last_error` is recorded, so the next
  run retries it. Schedule the command from cron/systemd/the host
  platform; EduAssess ships no scheduler.

## Data-quality dashboard

Staff `data-quality/` (+ `data-quality.csv`), filterable by
term/session/class. Every check shows count, denominator and
percentage, and links to the surface where it is fixed:

- students missing scores, per subject (registration-aware
  expected set);
- pending (unapproved) comments by age: 0–7, 8–30, over 30 days;
- duplicate student names within a class, and duplicate student
  IDs (guard check — the field is unique);
- attendance gaps: students with no register records in classes
  where classmates have some, plus missing attendance summaries;
- orphan subject registrations (inactive or classless student);
- stale guardian links: expired and revoked, counted separately.

CSV export carries the same rows with formula-injection escaping.
Scoped teachers see only their assigned classes. The dashboard is
read-only: it never fixes or deletes anything itself.

## Backup

Additive `exam_slots` backup section (natural-key, idempotent
restore); older backups without it restore unchanged. Outbox
dispatch fields (`retry_count`, `last_error`, `sent_at`) are
operational state, not backup content.
