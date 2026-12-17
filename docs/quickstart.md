# Quickstart

EduAssess OSS is a gradebook core with teacher-approved AI report
comments. The core has **zero runtime dependencies** and needs
Python 3.10+. An optional Django app layer is available as an extra.

> **Honest status:** this is a new project. It is built and tested with
> synthetic data only, has no live school users yet, and the AI comment
> feature has not been run against a real provider in production. The
> mock provider is the default for demos and tests. See
> [AI safety](ai-safety.md) for what is and is not claimed.

## Install

Core only (zero dependencies):

```bash
git clone <repository-url>
cd eduassess-oss
pip install .
```

With the Django layer (installs Django 5.x as an extra):

```bash
pip install ".[django]"
```

You do not need to install anything to try the demo from a clone — the
core runs straight from the source tree.

## Demo and evaluation

```bash
python3 -m eduassess demo   # synthetic data, mock AI provider
python3 -m eduassess eval   # evaluation harness on synthetic cases
python3 -m eduassess eval --json
python3 -m unittest discover -s tests -v
```

The demo ranks synthetic students, drafts a mock AI comment, shows the
teacher-approval step, and renders a report card. The eval harness
checks structured-output validity, score accuracy, tone, invented
facts, gendered language, PII in the provider payload, and bias
invariance. Passing the harness with the mock provider describes the
safety checks — it is not a claim about any real model's quality.

## CSV format

Import is one row per student–subject, with a header row:

```csv
student_id,name,class_name,subject,ca_score,exam_score,ca_max,exam_max
SYN-001,Synthetic Student One,Demo Class,Mathematics,34,48,40,60
SYN-001,Synthetic Student One,Demo Class,English,30,44,40,60
```

- Required columns: `student_id`, `name`, `subject`, `ca_score`,
  `exam_score`.
- `class_name` is optional.
- `ca_max` / `exam_max` may be omitted and default to 40 / 60.
- Rows sharing a `student_id` are grouped into one student.
- Scores outside `0..ca_max` / `0..exam_max` are rejected with the CSV
  line number in the error.

A synthetic example ships in
[`examples/synthetic_students.csv`](../examples/synthetic_students.csv).

```python
from eduassess.csv_io import import_students_csv, export_results_csv
from eduassess import GradingConfig, rank_students

with open("examples/synthetic_students.csv", encoding="utf-8") as fh:
    students = import_students_csv(fh.read())

results = rank_students(students, GradingConfig())
print(export_results_csv(results))
```

## Python API

```python
from eduassess import GradingConfig, Student, SubjectScore, rank_students
from eduassess.ai import CommentWorkflow, MockProvider
from eduassess.gradebook import class_summary

# Schools configure weighting and bands. The defaults (40/60 and
# EXAMPLE_BANDS) are examples only -- verify your own scale.
config = GradingConfig(ca_weight=40, exam_weight=60)

students = [
    Student("S1", "Ada", "JSS 2", [
        SubjectScore("Mathematics", ca_score=34, exam_score=48),
        SubjectScore("English", ca_score=30, exam_score=44),
    ]),
    Student("S2", "Bola", "JSS 2", [
        SubjectScore("Mathematics", ca_score=20, exam_score=30),
        SubjectScore("English", ca_score=24, exam_score=33),
    ]),
]

ranked = rank_students(students, config)   # competition ("1224") ranking
top = ranked[0]
print(top.name, top.average, top.position)
for subject in top.subjects:
    print(subject.subject, subject.total, subject.grade)
print(class_summary(ranked))

# AI comment: pending until a teacher approves or edits it.
workflow = CommentWorkflow(top)
workflow.suggest(MockProvider())           # status: "pending"
print(workflow.suggestion.comment)
workflow.approve("Mrs Teacher")            # or approve(name, edited_text=...)
print(workflow.approved_text)              # only now may it be printed
```

Key names: `GradingConfig`, `GradeBand`, `EXAMPLE_BANDS`, `Student`,
`SubjectScore` (`eduassess.models`); `weighted_total`, `grade_for`,
`rank_students`, `class_summary` (`eduassess.gradebook`);
`CommentWorkflow`, `MockProvider`, `OpenAICompatibleProvider`
(`eduassess.ai`); `import_students_csv`, `export_students_csv`,
`export_results_csv` (`eduassess.csv_io`);
`render_report_card_html` (`eduassess.report`).

## Report cards: HTML and PDF

HTML (print-ready, PDF via the browser's print dialog):

```python
from eduassess.report import render_report_card_html

html = render_report_card_html(top, workflow, school_name="Demo School")
```

PDF (v0.2):

```python
from eduassess.pdf_report import render_report_card_pdf

pdf_bytes = render_report_card_pdf(top, workflow, school_name="Demo School")
with open("report-card.pdf", "wb") as fh:
    fh.write(pdf_bytes)
```

Both renderers enforce the teacher gate: if a workflow is passed and
its comment has not been approved, rendering raises instead of
printing unapproved AI text.

## AI provider configuration

Any OpenAI-compatible chat-completions endpoint works. Configuration
is read from the environment only — never put a key in code, config
files, or the database:

```bash
export EDUASSESS_AI_API_KEY="..."   # required for a real provider
export EDUASSESS_AI_MODEL="..."     # required: model name your provider offers
export EDUASSESS_AI_BASE_URL="https://api.openai.com/v1"  # optional, this is the default
```

```python
from eduassess.ai import CommentWorkflow, provider_from_env

workflow = CommentWorkflow(top)
workflow.suggest(provider_from_env())   # raises AINotConfigured if unset
```

With no key or model set, the provider raises `AINotConfigured` and a
workflow with no provider reports status `not_configured`. No fake
comment is ever substituted. The mock provider
(`eduassess.ai.MockProvider`) is deterministic and offline; it exists
for demos, tests, and the evaluation harness, not for real report
cards.

What is sent to a provider — subject totals, grades, average, and
position only, never names or IDs — is documented in
[AI safety](ai-safety.md). Using EduAssess inside a Django project is
covered in [Django integration](django.md).
