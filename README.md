# EduAssess OSS

An open-source AI assessment and gradebook toolkit for West African schools —
and any school that wants configurable grading with **teacher-approved** AI
report comments.

> **Honest status:** this is a new project (v0.1.0, unreleased). It is built
> and tested with synthetic data only. It has **no live school users yet**,
> and the AI comment feature has not been run against a real provider in
> production. The mock provider is the default for demos and tests.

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

## Install

Requires Python 3.10+. Zero runtime dependencies.

```bash
git clone <repository-url>
cd eduassess-oss
python3 -m eduassess demo   # synthetic data, mock AI provider
python3 -m eduassess eval   # evaluation harness
python3 -m unittest discover -s tests -v
```

Or install as a package: `pip install .`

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

CSV import/export and HTML report cards are in `eduassess.csv_io` and
`eduassess.report`. See `examples/` for a synthetic CSV.

## AI provider configuration

Any OpenAI-compatible chat-completions endpoint works. The key is read from
the environment only — never put it in code or config files:

```bash
export EDUASSESS_AI_API_KEY="..."        # your key, in your shell/secret store
export EDUASSESS_AI_MODEL="..."          # model name your provider offers
export EDUASSESS_AI_BASE_URL="https://api.openai.com/v1"   # optional
```

## Evaluation

`python3 -m eduassess eval` runs the harness on 6 synthetic students
(no real student data) with the mock provider. Rubric: structured-output
validity, score accuracy, tone, no invented facts, no gendered language,
no PII in payload, and bias invariance (same scores under a different
name/ID/class must produce an identical payload).

Latest local run (mock provider, synthetic data):

```
Cases passed: 6/6
  bias_invariance: 6/6
  no_gendered_language: 6/6
  no_invented_facts: 6/6
  no_pii_in_payload: 6/6
  score_accuracy: 6/6
  structured_output_valid: 6/6
  tone: 6/6
```

These numbers describe the mock provider and the safety checks — they are
not a claim about any real model's quality. Run the harness against your
own provider before trusting it with real comments.

## Roadmap

- [ ] Django reusable app layer (models, admin, views) over this core
- [ ] PDF report cards
- [ ] Verified, sourced grading presets (only with citations)
- [ ] More evaluation cases, including real-provider runs with published results
- [ ] Localisation of comment templates

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). Security reports:
[SECURITY.md](SECURITY.md). Licence: [Apache-2.0](LICENSE).
