# Changelog

All notable changes to this project will be documented here.
Format follows Keep a Changelog; versions follow Semantic Versioning.

## [Unreleased]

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
