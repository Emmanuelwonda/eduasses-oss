# Changelog

All notable changes to this project will be documented here.
Format follows Keep a Changelog; versions follow Semantic Versioning.

## [Unreleased]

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

## [0.1.0] - unreleased
First public release candidate. Not yet published.
