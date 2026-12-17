# Security Policy

## Supported versions

Only the latest release is supported. This project is pre-1.0; expect
breaking changes between minor versions.

## Reporting a vulnerability

Please do **not** open a public issue for a security problem. Use GitHub's
private vulnerability reporting on this repository (Security tab) if enabled,
or contact the maintainer privately through their GitHub profile.

Especially welcome: reports that student PII can reach an AI provider, that
unapproved AI text can be saved/printed, or that invented scores can pass
validation. Those are this project's core safety invariants.

## Handling keys and student data

- AI provider keys are read from the environment only. Never commit a key.
- Never include real student data in bug reports; reproduce with synthetic
  data.
