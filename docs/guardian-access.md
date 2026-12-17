# Guardian access, dashboard, API keys, notification outbox (v0.6)

> v1.4.0 adds staff-linked guardian **portal accounts**,
> result-release scheduling and announcements alongside the signed
> links below — see
> [guardian-portal-releases-announcements.md](guardian-portal-releases-announcements.md).
> The signed-link behaviour on this page is unchanged.

## Staff dashboard

`dashboard/` (staff only) shows class and student counts, pending
comment approvals, AI usage against the monthly cap, recent audit
entries, and subject pass-rate / grade-distribution charts. Charts
are accessible inline SVG (`role="img"`, labelled) with the same
numbers in data tables alongside; there are no external JS/CSS
assets. Filter by `?term=&session=` like the other pages.

## Guardian report links

Staff issue a link per student + term/session from the student's
**Guardian links** page (or `POST api/students/<pk>/guardian-links/`,
staff session only). Properties:

- **Signed and expiring** — the token is generated with 256-bit
  entropy, wrapped with Django signing (tamper-evident), and valid
  for 1–365 days (default 30). Only its SHA-256 hash is stored, so
  a database leak does not leak usable links. The full link is
  shown **once**, at issue time.
- **Revocable** — staff can revoke any link at any time; revocation
  is immediate and idempotent.
- **Scoped** — the link shows only that one student's
  teacher-approved report for that term/session (HTML and PDF).
  Pending or rejected comments are never shown; if no comment is
  approved yet, the link returns the generic 404 below.
- **No enumeration** — the token is the only identifier in the URL.
  Unknown, malformed, expired, revoked, and not-yet-approved all
  return the identical `404 "Report not found."`, so responses do
  not reveal whether a student or report exists.
- **Audited** — issue, access, and revoke are written to the audit
  log; access count and last-accessed time are recorded.
- Responses send `Cache-Control: no-store`, `X-Robots-Tag: noindex`
  and `Referrer-Policy: no-referrer`.

Treat a guardian link like a password for that report: send it only
to the guardian's own contact, prefer short expiries, and revoke
and re-issue if it is forwarded. Hosts should also rate-limit the
`guardian/` path at their proxy — the app returns cheap generic
404s, but throttling is a deployment concern.

## API keys

Staff create keys on the **API keys** page. A key (`eak_...`) is
shown once, stored only as a hash with a short prefix for
identification, and can be revoked at any time. Scopes:

- `read` — results, broadsheet, analytics, transcript, promotions,
  AI usage.
- `generate` — everything in `read`, plus
  `POST api/students/<pk>/generate-comment/`.

Send as `Authorization: Bearer eak_...` or `X-Api-Key: eak_...`.
Staff session auth keeps working (and keeps CSRF protection on
POSTs). Key-authenticated actions audit as `api-key:<name>`; a key
never impersonates its creator, and keys cannot mint guardian
links. See [api.md](api.md) for pagination/search parameters.

## Notification outbox (recorded-only)

The **Outbox** page queues "report is ready" notifications
(email/SMS/WhatsApp) rendered from real student/term data. The
message contains no scores or grades.

Nothing is ever sent by this app. A row is `not_configured` unless
the host sets `EDUASSESS_NOTIFICATION_EMAIL_CONFIGURED` /
`_SMS_CONFIGURED` / `_WHATSAPP_CONFIGURED` (truthy), in which case
it is `pending` for the host school's own sender to pick up.
Inspect the queue with:

```bash
python manage.py list_notification_outbox --limit 50
```

## Settings summary

| Setting | Default | Meaning |
| --- | --- | --- |
| `EDUASSESS_SCHOOL_NAME` | `""` | Name used in reports/notifications |
| `EDUASSESS_NOTIFICATION_EMAIL_CONFIGURED` | `False` | Host has an email sender |
| `EDUASSESS_NOTIFICATION_SMS_CONFIGURED` | `False` | Host has an SMS sender |
| `EDUASSESS_NOTIFICATION_WHATSAPP_CONFIGURED` | `False` | Host has a WhatsApp sender |
