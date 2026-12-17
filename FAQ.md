# Frequently asked questions

Short, honest answers about what EduAssess OSS is and is not today.
v1.0.0 is a **code/API stability** release: it means the public
surface is meant to stop breaking, not that the project has users or
production validation. See [docs/api-stability.md](docs/api-stability.md)
and the [v1.0.0 release notes](docs/release-notes-1.0.0.md).

## Is the AI real, or a mock?

Both paths exist, and the **mock provider is the default**. Demos and
tests use a deterministic mock that is always labelled `mock`; its
output is not from a real model and proves nothing about real-model
quality.

A real provider is opt-in through environment variables only
(`EDUASSESS_AI_API_KEY`, `EDUASSESS_AI_MODEL`, and optionally
`EDUASSESS_AI_BASE_URL` for any OpenAI-compatible chat-completions
endpoint). With no key/model set, AI features report
`not_configured` — no fake comment is ever substituted. Setup details:
[docs/ai-provider-setup.md](docs/ai-provider-setup.md).

Whichever provider is used:

- **Teacher approval always.** A generated comment stays `pending`
  until a teacher approves or edits it. Unapproved text cannot be
  saved to a report or printed.
- **PII-free payload.** The provider receives only subject totals,
  grades, and the average — no student name, ID, or class. This is
  enforced by tests.
- **Invented scores are rejected.** Numbers in a generated comment
  are validated against the student's real scores; a mismatch
  rejects the whole suggestion.

More detail: [docs/ai-safety.md](docs/ai-safety.md).

## Has it been evaluated against a real AI provider?

Not yet. The evaluation harness (`python3 -m eduassess eval`) runs 24
synthetic cases — including adversarial prompt-injection, unicode,
and extreme-score cases — against the **mock** provider. Passing
24/24 measures the safety checks (structured output, score accuracy,
no PII in payload, no invented facts, bias invariance, no injection
echo), not any real model's quality. A real-provider evaluation run
with published results is tracked in issue #4 and remains post-1.0
work.

## Does any school use this? Is there a pilot?

No. There are **no live school users and no pilot yet**. The project
is built and tested with synthetic data only. Pilot feedback from a
teacher or school is one of the main post-1.0 goals; if you try it
(on synthetic data first), feedback via GitHub issues is welcome.

## Is the data in the repo real student data?

No. Everything in the repository — examples, fixtures, demo seed,
evaluation cases — is synthetic and labelled as such. Please keep it
that way: never put real student data or PII in issues, tests, or
pull requests. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Are the grading bands WAEC/NECO/JAMB (or any national) standards?

No. The grade bands, CA/exam weightings, and affective/psychomotor
traits shipped in the code are **configurable examples**, labelled as
examples. This package makes no claim about WAEC, NECO, JAMB, or any
other examination body's scale, and schools are expected to configure
their own. Verified, sourced presets — added only with citations to
the body's published scale — are tracked in issue #3.

## Do notifications actually get sent?

No. The notification outbox is **recorded-only** (this includes
v1.4.0 announcement notifications): report-ready
email/SMS/WhatsApp records are rendered from real data and stored,
but nothing is sent, because no sending provider integration ships
with the project. Unconfigured channels report `not_configured`
honestly. Wiring a real provider is post-1.0 work for the host
school/maintainer; list recorded rows with
`python manage.py list_notification_outbox`.

## Does it ship exam questions, or send result SMS?

No to both. The v1.7.0 question bank holds only the school's own
questions (typed in or imported from its own CSV) — no question
content ships with the package and nothing is presented as WAEC,
NECO, JAMB or any other board's material. Result SMS is
**generation only**: `sms-results/` produces message text and a
CSV (phone column blank) for the school's own SMS provider, with
GSM/Unicode segment counts shown up front; EduAssess sends
nothing and holds no provider credentials or phone numbers.
Details: [docs/question-bank-quizzes-sms.md](docs/question-bank-quizzes-sms.md).

## Do assignments, mastery and meetings need student accounts?

No. From v1.8.0 students submit homework text with a one-student
code issued by staff (only a hash is stored), or staff record a
paper submission; lateness is computed by the server and grading
can use a weighted rubric. Learning-objective mastery is computed
only from evidence a teacher linked (questions, assignments,
scores) and shows its denominators — below the minimum-evidence
rule it says "insufficient evidence" instead of inventing a
percentage. Parent-teacher meeting slots are booked by guardians
in the portal, one per child per event, clash-proof; there is no
external calendar and nothing is emailed. Details:
[docs/assignments-rubrics-mastery-meetings.md](docs/assignments-rubrics-mastery-meetings.md).

## Does EduAssess take fee payments online? Who sees clinic records?

No. From v1.9.0 the fees ledger is **recorded-only**: staff record
payments the school already received (cash, transfer, and so on,
with the school's own reference) against an invoice, and balances,
overpayment credit, printable invoices/receipts and a defaulter
list are computed from those records. There is no payment
gateway, nothing is charged, and no card or bank credentials are
held. The currency label is text the school configures; amounts
are never converted. The same release adds library loans and
reservations, behaviour points (house or class totals, with
deliberately no public leaderboard of negative points), and a
clinic log that only the designated health role group
(`EduAssess Health` by default) and superusers can open —
ordinary staff cannot, every access is audited, guardians see
only their own child's summary, and clinic visits are excluded
from backups unless the explicit `--include-clinic` flag is used.
Details: [docs/fees-library-behaviour-clinic.md](docs/fees-library-behaviour-clinic.md).

## How do guardian report links work?

Staff can issue a signed, expiring, revocable link per student and
term. Only a hash of the token is stored. The guardian sees only
that student's teacher-approved report (HTML + PDF); a bad, expired,
or revoked link — or a report with no approved comment yet — returns
the same generic 404, and access is audited. Links are rate-limited.
Details: [docs/guardian-access.md](docs/guardian-access.md).

## Do guardians get accounts? Can they sign up themselves?

From v1.4.0 there is a guardian portal, but **no self-signup**:
staff create/select the account and link it to the student(s), and
the host project provides login and passwords. A guardian sees only
their linked students' teacher-approved reports (subject to
result-release scheduling); other students look exactly like
nonexistent ones. Signed links keep working alongside portal
accounts. Details:
[docs/guardian-portal-releases-announcements.md](docs/guardian-portal-releases-announcements.md).

## What does the comment-quality page actually measure?

How teachers decided on drafted comments: approval/edit/reject
rates over *decided* comments and the median similarity between
draft and final text, split by AI vs template source, always with
denominators and a small-sample label under 10 decided. It does
**not** measure AI quality — heavy editing may mean strict
teachers or a house style — and mock-provider drafts count under
the AI row, so demo numbers say nothing about a real provider.

## Is it safe to import Excel files? Are formulas executed?

Formulas are **never executed**. The zero-dependency `.xlsx` reader
uses cached values only; a formula cell with no cached value is
rejected, and macros are ignored. Uploads also have size/type
limits, and CSV exports escape formula-injection. The same dry-run
validation applies to `.xlsx` and CSV imports.

## Why do some characters show as `?` in PDF report cards?

The zero-dependency PDF writer encodes text as latin-1; characters
outside that range are replaced with `?`. Names or subjects using
scripts beyond latin-1 will not render correctly in PDFs yet (HTML
reports are unaffected). This is a known limitation, not data loss —
the underlying records keep the original text.

## Is CI running? Is it on PyPI?

Honestly: a CI workflow file exists in the repository source
(`.github/workflows/ci.yml`), but it may not be active on GitHub
yet — do not treat a missing CI badge as a passing one. Confirming
green CI runs is post-1.0 work. The package is **not published to
PyPI**; install from a clone (`pip install .`, or
`pip install ".[django]"` for the Django layer). Publishing to PyPI
is a maintainer decision that has not been made yet.

## What licence is it under?

[Apache-2.0](LICENSE). You may use, modify, and redistribute it
under that licence's terms.

## How can I contribute or give feedback?

- Read [CONTRIBUTING.md](CONTRIBUTING.md) for dev setup, test
  commands, and the synthetic-data-only rule.
- Open or comment on GitHub issues. The tracked work items are
  #1 Django hardening/feedback, #2 PDF follow-up, #3 sourced grading
  presets, #4 real-provider evaluation, and #5 localisation /
  translations.
- Trying the [Django demo](examples/README.md) with synthetic data
  and reporting what confused you is genuinely useful — pilot-style
  feedback is exactly what the project lacks.
- Security problems: do **not** open a public issue; follow
  [SECURITY.md](SECURITY.md).
