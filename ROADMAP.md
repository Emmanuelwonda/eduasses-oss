# Roadmap

EduAssess OSS **v1.0.0 is a code/API stability release**: the public
surface described in [docs/api-stability.md](docs/api-stability.md)
is meant to stop breaking between releases. It is not a claim of
production readiness — the project is built and tested with
synthetic data only, has **no live school users and no pilot yet**,
and the AI comment feature has not been evaluated against a real
provider. Those gaps are the post-1.0 work below, tracked openly
rather than hidden behind the version number. See the
[v1.0.0 release notes](docs/release-notes-1.0.0.md) and
[FAQ.md](FAQ.md).

## Done (v0.1–v1.0.0)

- Gradebook core: configurable CA/exam weighting, grade bands
  (examples, not national standards), ranking, term/session,
  broadsheet, analytics, transcripts.
- Teacher-approved AI report comments: PII-free provider payload,
  invented-score rejection, structured output, audit trail,
  provider hardening (retries, timeouts, error codes, prompt
  versioning, usage/cost accounting, monthly caps). Mock provider
  is the default; a real provider is opt-in via `EDUASSESS_AI_*`
  environment variables.
- Synthetic evaluation harness (24 cases, adversarial cases,
  markdown reports) — mock provider only so far, and labelled as
  such.
- Django reusable app: dashboard, score grid, CSV/XLSX import with
  dry-run (Excel formulas never executed), PDF/HTML/bulk report
  cards, guardian report links, scoped API keys, JSON API,
  backup/restore, audit viewer, school settings/branding/layout,
  notification outbox (recorded-only, never sent).
- Security hardening: headers middleware, rate limiting, upload
  limits, CSV formula-injection escaping, log redaction, retention
  purge command, hardened production settings example.
- Packaging: sdist/wheel verified locally, releasing guide,
  Docker/deployment docs, documentation index and FAQ.

## Post-1.0: validation gaps (highest priority)

- [ ] **Real-provider evaluation run** with published results
      (issue #4): run the eval harness against a real
      OpenAI-compatible provider on synthetic data, publish the
      markdown report, fix what it finds. No real student data.
      Until this is done, no claim is made about real-model comment
      quality.
- [ ] **Pilot feedback** from at least one teacher/school trying
      it on synthetic or their own data, with fixes from that
      feedback. There are no live users yet; this is the single
      biggest unknown.
- [ ] **CI active on GitHub**: the workflow file exists in the
      source tree (`.github/workflows/ci.yml`) but may not be
      active on the public repo. Maintainer to add/verify it and
      confirm green runs; until then, a missing badge is not a
      passing one.
- [ ] **PyPI decision**: first publish (maintainer account,
      trusted publishing preferred), or an explicit decision to
      stay GitHub-only. The package is not on PyPI today.

## Post-1.0: features and polish

- [ ] Translations beyond English (issue #5): comment templates
      and UI strings; non-English AI output is currently untested
      scaffold only.
- [ ] Verified, sourced grading presets — only with citations to
      the examination body's published scale (issue #3); example
      bands and traits remain examples until then.
- [ ] Notification **sending** via a real provider integration.
      Today the outbox is recorded-only by design and nothing is
      sent; sending must stay opt-in, host-configured, and honest
      about unconfigured channels.
- [ ] Docker image built and run in CI (currently verified
      statically only; build it on your host).
- [ ] Per-API-key rate limits/expiry; shared-cache guidance tested
      under multiple workers.
- [ ] PDF text beyond latin-1 (currently replaced with `?`; see
      [FAQ.md](FAQ.md)) — issue #2.

## Explicit non-goals

- No hard-coded national grading claims.
- No AI comment that bypasses teacher approval.
- No student PII in provider payloads.
- No hosted SaaS in this repo; it is a reusable toolkit.
- No invented users, adoption numbers, or evaluation results —
  status claims in docs must match what has actually happened.

See the GitHub issues for tracked work items (#1 Django
hardening/feedback, #2 PDF follow-up, #3 sourced presets,
#4 real-provider evaluation, #5 localisation).
