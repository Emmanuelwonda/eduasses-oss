# AI safety: how report comments are guarded

EduAssess drafts report-card comments with an AI provider, but the
design rule is **AI drafts, teachers decide**. The safeguards below are
enforced in code (`eduassess/ai.py`) and covered by tests, not just
promised in documentation.

> **Honest status:** this is a new project with no live school users
> yet. The AI feature has been exercised with a deterministic mock
> provider on synthetic data. It has not been run against a real
> provider in production, and no claim is made about any real model's
> comment quality. Run the evaluation harness against your own
> provider before trusting it with real comments.

## Teacher-in-the-loop gate

A suggestion moves through explicit states:

```
not_configured -> pending -> approved
                          -> rejected
```

- `CommentWorkflow.suggest(provider)` stores the suggestion as
  `pending`. Pending text is not printable.
- `approve(teacher)` approves as-is; `approve(teacher, edited_text=...)`
  records a teacher edit. The approving teacher must be identified —
  an empty name is rejected.
- `reject(teacher)` discards the suggestion.
- `require_approved_text()` raises unless the status is `approved`.
  The HTML and PDF report renderers call it, so unapproved AI text
  cannot reach a printed report card through them.
- With no provider configured, the status is honestly
  `not_configured`. No fake or placeholder comment is substituted.

## PII redaction: what is and is not sent

The provider payload is built by one function,
`build_provider_payload()`, and contains only:

- per-subject `subject`, weighted `total`, and `grade`;
- the student's `average` and class `position`;
- a fixed instruction telling the model to use only the given scores
  and return JSON.

It never contains the student's name, student ID, or class name. Tests
assert this, and the evaluation harness checks it per case
(`no_pii_in_payload`) plus bias invariance: the same scores under a
different name/ID/class must produce an identical payload.

Be aware of the limits of this redaction:

- Scores themselves are still data about a student, even without a
  name attached. Treat the provider as a data processor and check
  your school's policy and the provider's terms before enabling a
  real provider.
- In a very small class, a distinctive score pattern plus position
  could in principle be re-identifiable by someone who already knows
  the class. The payload removes direct identifiers; it cannot
  remove all inference risk.
- Subject names are sent as configured. Do not put student names or
  other personal details in subject names.

## Invented-score rejection

Every number appearing in the drafted comment is extracted and checked
against the student's real values: subject totals, the average, and
the position (with a small tolerance for rounding). A number that
matches none of them rejects the whole suggestion with
`InvalidAIOutput` — the comment is not silently edited or partially
accepted. Strengths may only name subjects the student actually has;
an unknown subject also rejects the suggestion.

This catches invented marks. It does not catch every possible
invention in prose (for example a claim about behaviour with no
numbers in it), which is one reason the teacher gate exists: the
teacher reads and owns the final text.

## Structured output validation

The provider must return a JSON object of the form:

```json
{"comment": "...", "strengths": ["Mathematics"], "next_steps": ["..."]}
```

Validation rejects: non-JSON output, a non-object payload, an empty or
non-string comment, a comment over 600 characters, and non-list or
non-string `strengths` / `next_steps`. Rejection is an error the host
application surfaces — there is no fallback text.

## Audit trail

Each workflow keeps an audit list of `AuditRecord` entries
(action, actor, text, UTC timestamp) for `suggested`, `approved`,
`edited_and_approved`, and `rejected`. This preserves what the AI
suggested versus what the teacher actually approved, including edits.
Persisting these records is the host application's job (the Django
layer stores them); the core keeps them in memory on the workflow
object. Treat stored audit records as student-related data with the
same care as the results themselves.

## Mock vs real provider

- `MockProvider` is deterministic and offline. It exists for demos,
  tests, and the evaluation harness. Its comments are template text
  built from the scores — fine for checking the plumbing, not a
  substitute for a teacher's words on a real report card.
- `OpenAICompatibleProvider` talks to any OpenAI-compatible
  chat-completions endpoint. The API key and model come from the
  environment (`EDUASSESS_AI_API_KEY`, `EDUASSESS_AI_MODEL`, optional
  `EDUASSESS_AI_BASE_URL`) — never from code or the database. If they
  are unset it raises `AINotConfigured` rather than guessing.
- Switching providers does not change the safeguards: payload
  redaction, validation, invented-score rejection, and the teacher
  gate all apply identically.

## Evaluation harness: checks and limits

`python3 -m eduassess eval` runs synthetic students (no real student
data) through a provider and checks, per case: structured-output
validity, score accuracy (via the invented-score validator), tone (a
small banned-word list), invented-fact markers (attendance, behaviour,
punctuality, discipline), gendered language, PII in the payload, and
bias invariance.

Limits, stated plainly:

- The dataset is synthetic and small (expanded in v0.2, still
  synthetic). It cannot represent the variety of real classes.
- The tone/invented-fact/gender checks are word lists. They catch
  crude failures, not subtle bias or poor judgement.
- Default runs use the mock provider, so a pass says the checks work
  — it says nothing about a real model's output. Evaluate your chosen
  provider yourself, and re-run after changing model or provider.
- The harness checks the draft. The final safeguard is the teacher
  who approves, edits, or rejects it.

## Data-handling guidance for schools

- Keep student records in your own system; EduAssess core stores
  nothing and bundles no student data.
- Decide deliberately before enabling a real AI provider: check your
  school's data policy, any applicable data-protection law, and the
  provider's retention/processing terms. The mock provider and the
  gradebook work fully offline.
- Keep the API key in the environment or a secret store, never in
  code, spreadsheets, or shared documents. Rotate it if it leaks.
- Restrict who can import results, request suggestions, and approve
  comments (the Django layer requires logged-in staff users).
- Review audit records periodically; they show where AI text was
  approved unchanged versus edited.
- Do not paste real student names or IDs into subject names, class
  names used as subjects, or any free-text field that could reach a
  provider payload.

## What this project does NOT claim

- It does not claim any grading band matches WAEC, NECO, JAMB, or any
  other body's scale. Bands and CA/exam weighting are configured by
  each school; shipped bands are labelled examples.
- It does not claim AI comments are accurate, unbiased, or suitable
  without teacher review. The teacher approves and owns the text.
- It does not claim compliance with any specific data-protection
  regime. The redaction and gate are technical safeguards, not legal
  advice or certification.
- It does not claim production readiness or existing adoption: no
  live school users yet, synthetic-data testing, mock-provider
  evaluation by default.
