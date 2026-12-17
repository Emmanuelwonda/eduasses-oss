# Roadmap to v1.0

EduAssess OSS is pre-1.0 (v0.9.0). It is built and tested with
synthetic data only. This roadmap is honest about what is missing;
v1.0 should not be tagged until the "must" items below are done.

## Done (v0.1–v0.9)

- Gradebook core: configurable CA/exam weighting, grade bands,
  ranking, term/session, broadsheet, analytics, transcripts.
- Teacher-approved AI report comments: PII-free provider payload,
  invented-score rejection, structured output, audit trail,
  provider hardening (retries, timeouts, error codes, prompt
  versioning, usage/cost accounting, monthly caps).
- Synthetic evaluation harness (24 cases, 8 checks, adversarial
  cases, markdown reports) — mock provider only so far.
- Django reusable app: dashboard, score grid, CSV/XLSX import
  with dry-run, PDF/HTML/bulk report cards, guardian report
  links, scoped API keys, JSON API, backup/restore, audit
  viewer, school settings/branding/layout, notification outbox
  (recorded-only).
- Security hardening: headers middleware, rate limiting, upload
  limits, CSV formula-injection escaping, log redaction,
  retention purge command, hardened production settings example.
- Packaging: sdist/wheel verified locally, releasing guide,
  Docker/deployment docs.

## Must before v1.0

- [ ] **Real-provider evaluation run** with published results
      (issue #4): run the eval harness against a real
      OpenAI-compatible provider on synthetic data, publish the
      markdown report, fix what it finds. No real student data.
- [ ] **Pilot feedback** from at least one teacher/school trying
      it on synthetic or their own data, with fixes from that
      feedback. There are no live users yet.
- [ ] **CI active on GitHub**: the workflow file exists in the
      source tree but is not yet active on the public repo
      (maintainer to add/verify it and confirm green runs).
- [ ] **PyPI release** decision + first publish (maintainer
      account, trusted publishing preferred), or an explicit
      decision to stay GitHub-only for v1.0.
- [ ] Tag + GitHub release for v1.0.0 with release notes.

## Should before / shortly after v1.0

- [ ] Translations beyond English (issue #5): comment templates
      and UI strings; non-English AI output is currently
      untested scaffold only.
- [ ] Verified, sourced grading presets — only with citations
      (issue #3); example bands remain examples until then.
- [ ] Notification sending via a real provider integration
      (currently recorded-only outbox by design).
- [ ] Per-API-key rate limits/expiry; shared-cache guidance
      tested under multiple workers.
- [ ] Docker image built and run in CI (currently verified
      statically only).

## Explicit non-goals for v1.0

- No hard-coded national grading claims.
- No AI comment that bypasses teacher approval.
- No student PII in provider payloads.
- No hosted SaaS in this repo; it is a reusable toolkit.

See the GitHub issues for tracked work items (#1 Django
hardening/feedback, #2 PDF follow-up, #3 sourced presets,
#4 real-provider evaluation, #5 localisation).
