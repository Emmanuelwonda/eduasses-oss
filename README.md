# EduAssess OSS

An open-source AI assessment and gradebook toolkit for West African schools —
and any school that wants configurable grading with **teacher-approved** AI
report comments.

> **Honest status:** this is a new project (v0.2.0). It is built
> and tested with synthetic data only. It has **no live school users yet**,
> and the AI comment feature has not been run against a real provider in
> production. The mock provider is the default for demos and tests.
> A CI workflow file is present in the repository source
> (`.github/workflows/ci.yml`); it may not be active on GitHub yet, so
> do not treat a missing CI badge as a passing one.

## Why

Teachers lose hours computing CA + exam totals, ranking classes and writing
report-card comments by hand. Existing tools either hard-code one country's
grading scale or bolt on AI that invents marks and sends student data to a
provider. EduAssess takes the opposite approach:

- **Schools configure everything** — CA/exam weighting and grade bands are
  yours to set. Example bands in the code are labelled as examples; this
  package makes no claim about WAEC, NECO, JAMB or any other body's scale.
- **AI drafts, teachers decide** — a comment is `pending` until a teacher
  approves or edits it. Unapproved text cannot be saved or printed.
- **No student PII leaves the building** — the provider payload contains
  only subject totals, grades and the average. No names, IDs or class.
  This is enforced by tests, not just promised here.
- **No invented scores** — numbers in an AI comment are validated against
  the student's real scores; a mismatch rejects the whole suggestion.
- **Honest not-configured state** — with no API key set, AI features report
  `not_configured`. No fake comment is ever substituted.

## What's in v0.2

- **Django app layer** (`eduassess_django`, optional `django` extra):
  models, admin, and staff views for CSV import, results, the AI
  comment approve flow, and report PDFs. See
  [docs/django.md](docs/django.md).
- **PDF report cards** (`eduassess.pdf_report.render_report_card_pdf`)
  alongside the print-ready HTML renderer, with the same
  teacher-approval gate.
- **Expanded evaluation dataset**: the harness now runs on 20
  synthetic cases (still synthetic data, mock provider by default).
- **Documentation**: [quickstart](docs/quickstart.md),
  [AI safety](docs/ai-safety.md), and [Django integration](docs/django.md).

The core remains zero-dependency; Django is only needed for the app layer.

## Install

Requires Python 3.10+. Zero runtime dependencies for the core.

```bash
git clone <repository-url>
cd eduassess-oss
python3 -m eduassess demo   # synthetic data, mock AI provider
python3 -m eduassess eval   # evaluation harness
python3 -m unittest discover -s tests -v
```

Or install as a package: `pip install .`
With the Django layer: `pip install ".[django]"`

## Quickstart

```python
from eduassess import GradingConfig, Student, SubjectScore, rank_students
from eduassess.ai import CommentWorkflow, MockProvider

config = GradingConfig(ca_weight=40, exam_weight=60)  # bands: EXAMPLE_BANDS
students = [
    Student("S1", "Ada", "JSS 2", [SubjectScore("Mathematics", 34, 48)]),
    Student("S2", "Bola", "JSS 2", [SubjectScore("Mathematics", 20, 30)]),
]
ranked = rank_students(students, config)
print(ranked[0].name, ranked[0].average, ranked[0].position)

workflow = CommentWorkflow(ranked[0])
workflow.suggest(MockProvider())          # status: pending
workflow.approve("Mrs Teacher")           # only now may it be printed
print(workflow.approved_text)
```

CSV import/export is in `eduassess.csv_io`; report cards in
`eduassess.report` (HTML) and `eduassess.pdf_report` (PDF). See
`examples/` for a synthetic CSV and [docs/quickstart.md](docs/quickstart.md)
for the full tour, including the CSV format and PDF example.

## AI provider configuration

Any OpenAI-compatible chat-completions endpoint works. The key is read from
the environment only — never put it in code or config files:

```bash
export EDUASSESS_AI_API_KEY="..."        # your key, in your shell/secret store
export EDUASSESS_AI_MODEL="..."          # model name your provider offers
export EDUASSESS_AI_BASE_URL="https://api.openai.com/v1"   # optional
```

What is and is not sent to a provider, the teacher gate, invented-score
rejection, and the audit trail are documented in
[docs/ai-safety.md](docs/ai-safety.md).

## Evaluation

`python3 -m eduassess eval` runs the harness on an expanded set of
synthetic students (20 cases as of v0.2, 20/20 checks passing on the mock provider; no real student data)
with the mock provider. Rubric: structured-output validity, score
accuracy, tone, no invented facts, no gendered language, no PII in
payload, and bias invariance (same scores under a different name/ID/class
must produce an identical payload).

These numbers describe the mock provider and the safety checks — they are
not a claim about any real model's quality. Run the harness against your
own provider before trusting it with real comments, and see
[docs/ai-safety.md](docs/ai-safety.md) for the harness's limits.

## Documentation

- [Quickstart](docs/quickstart.md) — install, demo/eval, CSV format,
  Python API, PDF report cards, configuration.
- [AI safety](docs/ai-safety.md) — teacher gate, PII redaction,
  invented-score rejection, audit trail, eval limits, data handling.
- [Django integration](docs/django.md) — installing `eduassess_django`,
  URLs, admin, views, permissions, settings.

## Roadmap

- [x] Django reusable app layer (models, admin, views) over this core
- [x] PDF report cards
- [x] Expanded synthetic evaluation dataset
- [ ] Real-provider evaluation run with published results
- [ ] Pilot feedback from teachers/schools trying it on synthetic or
      their own data, and fixes from that feedback
- [ ] Verified, sourced grading presets (only with citations)
- [ ] PyPI release
- [ ] Localisation (i18n) of comment templates

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security reports:
[SECURITY.md](SECURITY.md). Licence: [Apache-2.0](LICENSE).
