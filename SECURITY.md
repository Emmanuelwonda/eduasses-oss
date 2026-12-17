# Security Policy

## Supported versions

From v1.0.0 the public API follows semantic versioning (see
docs/api-stability.md). Only the latest release line receives
security fixes:

| Version | Supported |
| --- | --- |
| Latest 1.7.x | Yes |
| 1.6.x and earlier | No — upgrade to the latest 1.7.x |

## Reporting a vulnerability

Please do **not** open a public issue for a security problem. Use
GitHub's private vulnerability reporting on this repository (Security
tab) if enabled, or contact the maintainer privately through their
GitHub profile.

A useful report includes: the affected version, a minimal
reproduction using **synthetic** data, and the impact you believe it
has. Never include real student data, real API keys, guardian links
or other credentials in a report — reproduce with made-up values and
rotate any credential that may have leaked.

Especially welcome: reports that student PII can reach an AI
provider, that unapproved AI text can be saved/printed, or that
invented scores can pass validation. Those are this project's core
safety invariants (below). There is no guaranteed response-time SLA
for this volunteer-maintained project; please allow the maintainer
reasonable time to fix an issue before disclosing it publicly.

## Core safety invariants

These are enforced in code and covered by tests; a way around any of
them is a security bug:

- **No direct identifiers to AI providers.** The provider payload
  contains only subject names/totals/grades, average and position —
  never a student's name, ID or class name.
- **Teacher gate.** AI-drafted comment text cannot be saved, printed
  or shown to guardians until a named teacher approves it; invented
  numbers or unknown subjects reject a suggestion outright.
- **Guardian links are scoped bearer tokens.** Signed, expiring,
  revocable, stored only as a SHA-256 hash, shown once, and every
  failure mode returns the identical generic 404.
- **API keys are hashed and scoped**, shown once, revocable, and
  cannot mint guardian links or impersonate their creator.
- **Backups exclude secrets.** JSON backups never contain API keys,
  guardian-link token hashes or notification recipients.
- **Uploads and archives are bounded.** Upload size caps
  (`EDUASSESS_MAX_UPLOAD_BYTES`), ZIP entry validation (no traversal,
  absolute paths, symlinks or duplicates; count/size/ratio caps),
  XLSX formulas never executed, and CSV exports escape
  spreadsheet-formula injection.
- **Keys come from the environment only** (for example
  `EDUASSESS_AI_API_KEY`), never from code, settings files committed
  to a repository, or the database.

## Deployment hardening checklist

For anyone hosting the Django layer with real student data:

- [ ] Serve everything over **HTTPS** (guardian links are bearer
      tokens), with Django's secure-cookie/HSTS settings enabled,
      `DEBUG = False`, and a fresh `DJANGO_SECRET_KEY` from your
      platform's secret store. Rotating the secret key invalidates
      sessions and outstanding guardian links.
- [ ] Keep the security-headers middleware enabled
      (`eduassess_django.middleware.SecurityHeadersMiddleware`) in
      addition to Django's own `SecurityMiddleware`.
- [ ] Configure **rate limits** (`EDUASSESS_RATE_LIMIT_*` settings)
      and/or proxy throttling for the `guardian/` path, sign-in and
      API endpoints. The core limiter is per-process; multi-worker
      deployments should also throttle at the proxy.
- [ ] Set `EDUASSESS_MAX_UPLOAD_BYTES` to the smallest value your
      imports need; do not raise archive/bulk caps without a reason.
- [ ] Put AI provider keys in the environment/secret store only,
      confirm the provider's data-retention terms, and consider
      separation of duties (`EDUASSESS_REQUIRE_APPROVER_GROUP` /
      `EDUASSESS_SEPARATION_OF_DUTIES`) so comment generation and
      approval are different people.
- [ ] Least-privilege staff accounts: only staff who need it can
      import results, issue guardian links, manage API keys or export
      backups. Review the audit log periodically.
- [ ] Attach `eduassess.security.RedactingFilter` to log handlers,
      restrict who can read logs, and keep the health endpoint
      authenticated and off the public internet where possible.
- [ ] Encrypt backups, limit who can download them, expire old
      backups/exports/logs on your retention policy (the
      `purge_expired` command dry-runs by default), and test a
      restore before you need one. See
      [docs/privacy-and-retention.md](docs/privacy-and-retention.md).
- [ ] Keep Python, Django and EduAssess updated; only the latest
      1.6.x line receives security fixes.

## Handling keys and student data

- AI provider keys are read from the environment only. Never commit
  a key, paste one into chat/issues, or put one in a spreadsheet.
- Never include real student data in bug reports, tests or example
  files; reproduce with synthetic data.
- The core package has zero runtime dependencies and the Django
  layer depends only on Django; treat any new runtime dependency as
  a security-relevant change requiring explicit justification.
