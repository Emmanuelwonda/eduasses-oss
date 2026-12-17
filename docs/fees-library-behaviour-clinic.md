# Fees, library, behaviour & clinic (v1.9.0)

Additive minor release. With no invoices, books, behaviour records
or clinic visits created, behaviour is exactly as before. Still
synthetic data only in this repository, mock AI provider by
default, no live school users or pilot yet.

## Fees ledger (recorded-only — no payment gateway)

- Core `eduassess.fees` (pure, zero-dependency, `Decimal` money):
  `FeeLineInfo`, `FeePaymentInfo`, `InvoiceSummary`,
  `invoice_summary`, `defaulter_summary`, `format_money`,
  `to_decimal`, `validate_fee_amount`, printable
  `render_invoice_html` / `render_invoice_pdf` and
  `render_receipt_html` / `render_receipt_pdf`.
- Django `FeeInvoice` (one per student + term + session),
  `FeeLineItem` and `FeePayment` (migration `0017`). Staff pages:
  `fees/` (list + create, line items as `Description | amount`
  lines), `fees/<pk>/` (add line items, record payments),
  `fees/<pk>/invoice/` + `invoice.pdf`, per-payment
  `fees/<pk>/payments/<id>/receipt/` + `receipt.pdf`, and
  `fees/defaulters/` (balances with denominators: defaulters out
  of invoices, total balance, total overpaid).
- **Recorded-only.** A payment row is a staff record of money the
  school received outside EduAssess (method is a free label such
  as cash or transfer, plus the school's own reference). There is
  no payment gateway, no card/bank credentials are held, and
  nothing is charged or transferred by the app.
- Balances are always recomputed from line items and payments:
  `unpaid`, `part_paid`, `paid`, `overpaid` (overpayment is shown
  as a credit, never silently capped) or `no_charge`.
- The currency label is school-configured text
  (`SchoolSettings.currency_label`, else the
  `EDUASSESS_CURRENCY_LABEL` Django setting, else blank) and is
  snapshotted onto each invoice. EduAssess never converts
  currencies or invents exchange rates.
- Fees are a whole-school sensitive surface: when teacher-scope
  enforcement is on, scope-limited teachers are refused, like
  backup/audit. Guardians see only their own child's invoices,
  payments and balances at `portal/students/<pk>/fees/`; another
  child is a plain 404. Invoice creation and payment recording
  are audited.

## Library

- Core `eduassess.library`: `LoanInfo`, `ReservationInfo`,
  `loan_status`, `is_overdue`, `overdue_days`,
  `validate_loan_dates`, `next_reservation`,
  `reservation_queue` (first-come-first-served).
- Django `LibraryBook`, `BookCopy` (unique copy code, status
  available/on loan/lost/damaged/withdrawn), `LibraryLoan` and
  `LibraryReservation` (migration `0017`). Staff pages:
  `library/` (books and copies), `library/loans/` (issue, return,
  overdue list) and `library/reservations/` (queue, cancel).
- One active loan per copy is enforced by a conditional unique
  constraint, so a copy cannot be issued twice. Returning a copy
  promotes the first waiting reservation for that book to
  `ready` with a pickup window; issuing to that student fulfils
  their reservation. No fines are computed or charged — overdue
  is a list for staff follow-up, with days overdue shown.
- Guardians see only their own child's loans and reservations at
  `portal/students/<pk>/library/`. Teacher scope is respected on
  staff loan/reservation lists when enforcement is on.

## Behaviour points

- Core `eduassess.behaviour`: `BehaviourRecordInfo`,
  `PointsSummary`, `summarise_points`, `points_by_student`,
  `points_by_group`, `validate_behaviour_points`, and example
  `BEHAVIOUR_CATEGORIES` (examples only — schools use their own
  category labels; nothing here is a national standard).
- Django `BehaviourRecord` (migration `0017`) plus an optional
  `Student.house` label. Staff record positive or negative
  incidents at `behaviour/` (category, points, date, a
  guardian-visible summary, and optional detail notes).
- Totals are shown by house when any student has a house label,
  otherwise by class. There is deliberately **no public
  leaderboard of negative points** and no ranking of students by
  negatives — totals exist for house/class encouragement and
  staff follow-up, not shaming.
- Guardians see only their own child's summary and records at
  `portal/students/<pk>/behaviour/`. Detail notes marked
  staff-only (the default) never reach the portal; unmarking a
  record's detail notes shares that note with the child's
  guardian only.

## Clinic / health log (privacy-strict)

- Core `eduassess.clinic`: `ClinicVisitInfo` (deliberately no
  staff-notes or diagnosis fields), `guardian_clinic_summary`
  (drops any staff-notes/diagnosis keys it is handed) and
  `clinic_visit_counts`.
- Django `ClinicVisit` (migration `0017`): visit date, reason
  category label, guardian summary, staff notes, follow-up date.
  There is **no diagnosis field and the system makes no medical
  claims** — every word is free text written by school staff.
- Staff access is restricted to the designated health role group
  (`EDUASSESS_HEALTH_GROUP`, default `EduAssess Health`) plus
  superusers. Ordinary staff access is **not** enough: other
  staff get 403 on `clinic/` and in the Django admin. Put only
  the school's designated health staff in that group.
- Every staff clinic page view and visit recording is audited
  (`clinic_accessed` / `clinic_visit_recorded`); audit details
  never contain staff-notes text. Guardian portal views are
  audited too (`clinic_guardian_viewed`).
- Guardians see only their own child's guardian summary at
  `portal/students/<pk>/clinic/` — never staff notes.
- **Backups exclude clinic visits by default.** They are included
  only with the explicit opt-in: `export_backup(include_clinic=
  True)` in code, or `manage.py export_backup --include-clinic`.
  The backup download page never includes them. Treat any backup
  made with the flag as health data: store and share it
  accordingly. Restoring a backup that contains clinic visits
  imports them; older backups without the section restore
  unchanged.

## Backup sections added

`fee_invoices` (line items and payments nested, money as
strings), `library_books`, `book_copies`, `library_loans`,
`library_reservations` and `behaviour_records` are additive
backup sections; older backups restore unchanged and restore is
idempotent. `clinic_visits` appears only under the explicit
opt-in above.
