# Changelog

All notable changes to this project will be documented here.
Format follows Keep a Changelog; versions follow Semantic Versioning.

## [Unreleased]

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
