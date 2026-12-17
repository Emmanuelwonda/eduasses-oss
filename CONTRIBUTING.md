# Contributing to EduAssess OSS

Thanks for helping. This project is small and new (v1.0.0 is a
code/API stability release; it has no live school users yet), so
clear, tested changes are worth more than large ones. By
participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).

## Ground rules

- **Synthetic data only.** No real student data or PII — names, IDs,
  photos, guardian links, school records — in issues, tests,
  fixtures, examples, screenshots, or pull requests. Reproduce bugs
  with invented students, like the ones in
  [examples/synthetic_students.csv](examples/synthetic_students.csv).
- **No API keys** in code, tests, issues or commits. Keys come from
  the environment (`EDUASSESS_AI_API_KEY`); never paste one into a
  chat, issue, or config file.
- **Safety invariants are not optional.** Changes must keep: no PII
  in the provider payload, structured-output validation,
  invented-score rejection, and the teacher approve/edit gate before
  save/print. Add a test if you touch any of these.
- **No unsourced grading claims.** Grade-band presets for any
  examination body need a citation to that body's published scale
  (issue #3), or they stay labelled as examples. The same applies to
  affective/psychomotor traits.
- **Honest status.** Do not add claims of users, adoption,
  real-provider results, or sent notifications that have not
  happened. Mock/synthetic results stay labelled mock/synthetic;
  the notification outbox is recorded-only until a real sending
  integration exists.

## Development setup

Requires Python 3.10+. The core has zero runtime dependencies;
Django is only needed for the `eduassess_django` layer and its
tests.

```bash
git clone https://github.com/Emmanuelwonda/eduasses-oss.git
cd eduasses-oss
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[django]"       # editable install + Django extra
```

(For core-only work, `pip install -e .` is enough. The package is
not on PyPI yet, so install from the clone.)

## Running tests and checks

```bash
python3 -m unittest discover -s tests -v   # full test suite
python3 -m eduassess eval                  # synthetic/mock eval harness
python3 -m eduassess demo                  # synthetic demo, mock provider
```

The eval harness runs 24 synthetic cases against the mock provider;
passing it measures the safety checks, not real-model quality (see
[FAQ.md](FAQ.md)). If you change AI prompts or safeguards, include
the eval result in your PR description.

To try the Django layer end to end, run the demo project — see
[examples/README.md](examples/README.md). It seeds synthetic data
only and must never hold real student data.

Zero runtime dependencies for the core is a feature; discuss before
adding one. New features should keep working with synthetic data and
the mock provider — no test may require a real API key or network
access.

## Pull requests

- One logical change per PR, with tests for new behaviour.
- Update `CHANGELOG.md` under Unreleased.
- Update the relevant docs in `docs/` (start from
  [docs/index.md](docs/index.md)); if you add a doc page, link it
  from the index.
- Describe how you verified the change (commands run and results).
- Keep the public API stable: v1.0.0 promises in
  [docs/api-stability.md](docs/api-stability.md) apply — flag any
  breaking change explicitly in the PR so it can be versioned
  deliberately.

## Where help is most wanted

The tracked work items are GitHub issues #1–#5: Django
hardening/feedback (#1), PDF follow-up (#2), sourced grading
presets (#3), real-provider evaluation (#4), and localisation /
translations (#5). Trying the demo and reporting what confused you
is also genuinely useful — pilot-style feedback is what this
project lacks most. See [ROADMAP.md](ROADMAP.md) for the post-1.0
picture.
