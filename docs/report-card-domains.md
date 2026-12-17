# Report-card domains, attendance, remarks, promotion, transcripts

New in v0.4. West African report cards carry more than subject
scores: attendance, affective and psychomotor domain ratings,
class-teacher and principal remarks, and a promotion decision.
EduAssess models all of these in the framework-free core
(`eduassess.domains`, `eduassess.transcript`) and in the Django layer
(migration `0003_report_domains`).

## Honesty rules

- **Attendance is recorded, never invented.** Present/absent/total
  counts are validated (`present + absent <= total`); the percentage
  is computed from those counts.
- **Trait lists are school-configured.** The core ships example
  affective traits (Punctuality, Neatness, Politeness, Honesty,
  Cooperation, Attentiveness) and psychomotor traits (Handwriting,
  Drawing and painting, Sports and games, Crafts, Musical skills,
  Handling of tools). These are labelled examples — this package
  makes no claim that they match any national curriculum or
  examination body's list. Configure your own (see below).
- **Ratings are whole numbers 1–5.** Anything else is rejected.
- **Remarks are always attributed.** A remark without an author
  cannot be created or printed.
- **Promotion decides from real numbers, or says "review".** Every
  rule contributes a reason citing the student's actual average and
  subject totals. Missing data (no subjects, or a configured core
  subject with no score) produces a `review` decision for a human,
  never a guess.
- **Absent sections are omitted.** A report card with no attendance
  recorded simply has no attendance section — no blanks, no zeros.

## Core API

```python
from eduassess.domains import (
    AttendanceSummary, DomainConfig, DomainRating, PromotionRules,
    Remark, ReportCardExtras, evaluate_promotion,
)

extras = ReportCardExtras(
    attendance=AttendanceSummary(days_present=57, days_absent=3),  # 95.0%
    domain_ratings=(
        DomainRating("affective", "Punctuality", 5, rated_by="Mrs T"),
        DomainRating("psychomotor", "Handwriting", 4, rated_by="Mrs T"),
    ),
    remarks=(
        Remark("class_teacher", "Focused and kind.", "Mrs T"),
        Remark("principal", "Keep it up.", "Dr P"),
    ),
    promotion=evaluate_promotion(
        result,
        PromotionRules(
            min_average=40,          # example values — set your own
            max_failed_subjects=2,
            pass_mark=40,
            core_subjects=("Mathematics", "English"),
            core_pass_mark=40,
        ),
    ),
)

html = render_report_card_html(result, workflow, extras=extras)
pdf = render_report_card_pdf(result, workflow, extras=extras)
# Bulk ZIP entries carry extras too:
BulkEntry(result, workflow, extras=extras)
```

Custom trait lists:

```python
config = DomainConfig(
    affective_traits=("Respect", "Punctuality"),
    psychomotor_traits=("Football", "Handwriting"),
)
extras = ReportCardExtras(domain_ratings=(...), domain_config=config)
```

A rating for a trait that is not in the configured list, or a
duplicate trait, raises `ValueError`.

## Promotion rules

`evaluate_promotion(result, rules)` checks, in order:

1. **Minimum average** — term average vs `min_average`.
2. **Failed subjects** — subjects below `pass_mark`, at most
   `max_failed_subjects` allowed.
3. **Core subjects** — each configured core subject must be recorded
   and at or above `core_pass_mark`.

Decision is `promoted`, `not_promoted`, or `review` (missing data),
always with human-readable reasons, e.g. *"Average 62.5 meets the
minimum average of 40.0. Failed 1 subject(s) below the pass mark of
40.0 (Chemistry); at most 2 allowed. Core subject Mathematics: 71.0
meets the core pass mark of 40.0."*

The defaults are examples only. There is no universal promotion
rule; each school sets its own.

## Cumulative transcript

```python
from eduassess.transcript import (
    build_transcript, export_transcript_csv,
    render_transcript_html, render_transcript_pdf,
)

transcript = build_transcript([term1_result, term2_result, term3_result])
transcript.cumulative_average  # weighted by subjects taken per term
```

All results must belong to one student; duplicate term/session pairs
are rejected. A term with no recorded scores is shown as such and
contributes nothing to the cumulative average.

## CSV dry run

Validate a scores CSV and see **every** row error (with line numbers)
without importing anything:

```bash
python3 -m eduassess validate-csv --input scores.csv
python3 -m eduassess validate-csv --input scores.csv --json
# exit code 0 = valid, 1 = row errors found, 2 = file unreadable
```

Or in Python: `eduassess.csv_io.validate_students_csv(text)` returns
`{"valid", "rows", "students", "scores", "errors": [{"line",
"message"}, ...]}`. Duplicate subject rows for the same
student/term/session are reported as errors. The Django import page
has the same dry-run option (tick "Dry run only").

## Django layer

Migration `0003_report_domains` adds `Attendance`, `DomainRating`,
`Remark`, `PromotionDecision`, and `CommentApproval.generated_by`.

- **Entry page:** `students/<pk>/report-data/` — attendance, domain
  ratings, remarks, compute promotion, finalize promotion (all
  POST + CSRF, staff-only). Linked from the student page.
- **Transcript:** `students/<pk>/transcript/` plus `.pdf` and
  `.csv` downloads.
- **Report cards** (HTML/PDF/bulk ZIP) automatically include
  attendance, domains, remarks, and a *finalized* promotion
  decision. Draft/review decisions never print.
- **API:** `api/transcript/<pk>/` and
  `api/promotions/?term=&session=&class_id=` (staff session cookie,
  403 JSON otherwise — see [api.md](api.md)).
- **Admin:** all four new models are registered.

### Settings

```python
# Trait lists (defaults are the labelled core examples)
EDUASSESS_DOMAIN_TRAITS = {
    "affective": ["Punctuality", "Neatness", "Respect"],
    "psychomotor": ["Handwriting", "Sports and games"],
}

# Promotion rules (defaults are examples only)
EDUASSESS_PROMOTION_RULES = {
    "min_average": 40,
    "max_failed_subjects": 2,
    "pass_mark": 40,
    "core_subjects": ["Mathematics", "English"],
    "core_pass_mark": 40,
}

# Role groups and separation of duties
EDUASSESS_TEACHER_GROUP = "EduAssess Teachers"     # default
EDUASSESS_APPROVER_GROUP = "EduAssess Approvers"   # default
EDUASSESS_REQUIRE_APPROVER_GROUP = False  # True: only approvers approve/finalize
EDUASSESS_SEPARATION_OF_DUTIES = False    # True: generator cannot approve own comment
```

`services.ensure_role_groups()` creates the two auth groups.
Superusers count as both teacher and approver; staff count as
teachers. With `EDUASSESS_REQUIRE_APPROVER_GROUP` off (default), any
staff member may approve comments and finalize promotions, as in
earlier versions. With separation of duties on, the staff member who
generated a comment suggestion cannot approve/edit/reject it —
another approver must decide. A `review` promotion can only be
finalized by an approver recording an explicit promoted/not-promoted
override, which is stored in the decision reasons with their name.
