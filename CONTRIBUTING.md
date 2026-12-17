# Contributing to EduAssess OSS

Thanks for helping. This project is small and new; clear, tested changes are
worth more than large ones.

## Ground rules

- **No real student data** in issues, tests, fixtures or examples. Synthetic
  data only.
- **No API keys** in code, tests, issues or commits. Keys come from the
  environment (`EDUASSESS_AI_API_KEY`).
- **Safety invariants are not optional.** Changes must keep: no PII in the
  provider payload, structured-output validation, invented-score rejection,
  and the teacher approve/edit gate before save/print. Add a test if you
  touch any of these.
- **No unsourced grading claims.** Grade-band presets for any examination
  body need a citation to that body's published scale, or they stay labelled
  as examples.

## Development

```bash
python3 -m unittest discover -s tests -v
python3 -m eduassess eval
python3 -m eduassess demo
```

Zero runtime dependencies is a feature; discuss before adding one.

## Pull requests

- One logical change per PR, with tests.
- Update `CHANGELOG.md` under Unreleased.
- Describe how you verified the change (commands and results).
