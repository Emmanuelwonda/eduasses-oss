# EduAssess OSS v1.0.0 — release notes

**Released:** 2026-12-17 · **Licence:** Apache-2.0 ·
**Repository:** https://github.com/Emmanuelwonda/eduasses-oss

v1.0.0 is a **code and API stability release**. It freezes the public
surface built across v0.1–v0.9 and commits to semantic versioning for
it. It is **not** a production-validation claim: the project still has
**no live school users or pilot**, and the AI evaluation has **not yet
been run against a real provider** (mock provider, synthetic data
only). Those remain tracked post-1.0 work (see "What remains" below
and [../ROADMAP.md](../ROADMAP.md)).

## What is stable from 1.0.0

See [api-stability.md](api-stability.md) for the full contract:

- The 56 names in `eduassess.__all__` (gradebook, broadsheet,
  analytics, transcripts, domains/promotion, branding/layout, bulk
  reports, XLSX I/O, security helpers, AI workflow/provider types).
- The `eduassess` CLI: `demo`, `eval`, `broadsheet`, `analytics`,
  `bulk-reports`, `validate-csv`, with documented flags and exit codes.
- The Django JSON API endpoint paths and response shapes (including
  the wrapped broadsheet/analytics shapes), `api/health/`, guardian
  link issue/revoke shapes, auth error bodies and pagination keys.
- `EDUASSESS_*` environment variable and Django setting names.
- Deprecation policy: replacement first, at least one minor release
  with a deprecation warning where practical, removal only in the
  next major version (security/bug-fix exemption noted in the
  changelog).

Experimental/internal, not covered: underscore names, undocumented
module paths, template internals, the recorded-only notification
outbox (it never sends), non-English AI output and the i18n scaffold,
and exact AI comment wording / `PROMPT_VERSION` value.

## What the toolkit does (v0.1–v0.9, frozen at 1.0)

- **Gradebook core (zero runtime dependencies):** configurable
  CA/exam weighting, school-configured grade bands (shipped bands are
  labelled examples, not national claims), ranking with ties,
  term/session, class broadsheet, subject analytics, student
  progress, cumulative transcripts, attendance, affective/psychomotor
  domains, remarks, school-configured promotion decisions.
- **Teacher-approved AI report comments:** PII-free provider payload
  (subject totals/grades/average only), structured-output validation,
  invented-score and unknown-subject rejection, approve/edit/reject
  gate before anything can be printed, audit trail, provider
  hardening (timeouts, bounded retries, error codes, prompt
  versioning, usage/cost accounting, monthly caps), honest
  `not_configured` state with no fake substitute. Default provider
  is a deterministic mock for demos/tests; a real OpenAI-compatible
  provider is configured by the host via `EDUASSESS_AI_*`
  environment variables only.
- **Evaluation harness:** 24 synthetic cases, 8 checks (including
  adversarial prompt-injection/unicode/extreme-score cases), markdown
  reports. Current result: **24/24 on the mock provider** — this
  measures the safety checks, not real-model quality.
- **Reports:** HTML and zero-dependency PDF report cards, bulk ZIP
  (teacher-approved comments only, skipped students listed with
  reasons), school branding and layout options, guardian signed /
  expiring / revocable report links (hash-only storage, generic 404,
  audited).
- **Data portability:** CSV and zero-dependency XLSX import/export
  with dry-run validation (formulas never executed), backup/restore
  JSON with secrets excluded, audit viewer/export.
- **Django app:** staff dashboard, score entry grid, JSON API with
  scoped hashed API keys and pagination/search, database-backed
  school settings, role separation, notification outbox
  (recorded-only), security headers middleware, rate limiting,
  upload/input hardening, retention purge command, Docker and
  deployment docs, accessibility/i18n scaffold.
- **Tests:** 452 automated tests passing at release (1 skipped
  without Django installed); real Django 5.2 smoke checks pass.

## Install

Not yet on PyPI (maintainer decision pending — see ROADMAP). Install
from the repository:

```bash
git clone https://github.com/Emmanuelwonda/eduasses-oss.git
cd eduasses-oss
python3 -m venv .venv && . .venv/bin/activate
pip install -e .            # core only, zero runtime dependencies
pip install -e ".[django]"  # + Django app layer
python3 -m eduassess demo   # synthetic demo, mock AI provider
python3 -m eduassess eval   # 24/24 mock/synthetic evaluation
```

## Known limitations

- No live users/pilot; synthetic data only so far.
- No real-provider AI evaluation run yet (issue #4).
- CI workflow file is in the source tree but may not be active on
  GitHub yet; do not treat a missing badge as passing.
- Not published to PyPI; no claim of adoption.
- PDF output is latin-1 only (e.g. ₦ may render as `?`).
- Notifications are recorded-only; nothing is sent by the app.
- Translations are scaffold-only (English); non-English AI output is
  untested.
- Docker image verified statically; build it on your host.
- Example grade bands/traits/promotion defaults are examples, not
  sourced national standards (issue #3).

## What remains (post-1.0)

- Real-provider evaluation run with published results (issue #4).
- Pilot feedback from a teacher/school (issue #1).
- CI active and green on GitHub; PyPI publish decision.
- Sourced, cited grading presets (issue #3); localisation (issue #5);
  PDF follow-ups (issue #2); notification sending via a host provider.

Feedback and contributions are welcome via GitHub issues — synthetic
data only, never real student data. See [../FAQ.md](../FAQ.md),
[../CONTRIBUTING.md](../CONTRIBUTING.md) and
[index.md](index.md).
