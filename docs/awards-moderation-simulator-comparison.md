# Awards, moderation, simulator & class comparison (v1.3.0)

Additive minor release: the frozen v1.0.0 surface and the 1.1.0/1.2.0
additions are unchanged. Still synthetic data only, mock AI provider
by default, no live school users or pilot, and no real-provider
evaluation yet (issue #4).

## Merit awards & certificates

Core (`eduassess.awards`, zero dependencies) computes awards from
real data only; students with no scores never enter a denominator
as 0. Ties are always included: order is value descending then
student ID, ranks are competition ("1224") ranks, and `n` is a
cutoff position — everyone tied at the cutoff value is included,
so a list may exceed `n`. Values are rounded to 2 decimal places
before ranking.

- **Overall top N** (`overall_top`) — by term average.
- **Subject best** (`subject_best`) — best total per subject, ties
  included.
- **Most improved** (`most_improved`) — average gain versus the
  previous term; only strictly positive improvement counts, and
  students missing either term are excluded. The criteria text
  states the denominator (students with both terms).
- **Perfect attendance** (`perfect_attendance`) — from the daily
  register: absent == 0 and excused == 0 (an excused day is still
  a day not in school), at least one marked day, and no unmarked
  days. Late counts as attended and does not break perfect
  attendance, but is flagged in the award note and criteria.

Every `Award` carries a `criteria` string stating the rule and
denominator, so a certificate never claims more than the data
supports.

Django: the staff `awards/` page lists awards per class/term/
session with criteria and denominators per section. Previous-term
inference works for `Term N` (N > 1, same session); Term 1 or
custom labels take explicit `previous_term`/`previous_session`
parameters. Certificates are available as HTML
(`awards/certificate/`) and PDF (`awards/certificate.pdf`) per
award, and as a bulk ZIP (`awards/certificates.zip`, POST) with a
manifest. Certificates use school branding and print a derived
verification code (never stored); no signatory name or date is
invented. Certificate endpoints recompute the awards from the
data and return 404 for anything the data does not produce, so a
forged award cannot be rendered. Teacher scope is respected.
There is no public certificate-verification endpoint; staff verify
by recomputing from records, the same honesty model as report
verification codes.

## Score moderation workflow

`ModerationRecord` (migration `0011`) records a proposed mark
change with the original CA/exam marks and maximums preserved.
The reason is mandatory; an existing score is required; duplicate
pending proposals for the same score are refused.

- **Propose** — staff, teacher-scope respected
  (`moderation/` page, `POST api/moderations/` staff-session).
- **Approve / reject** — approver gate mirrors comment decisions
  (approver group + separation of duties): when separation is on,
  the proposer cannot decide their own proposal. Approving writes
  the proposed marks to the score; the originals stay on the
  record.
- **Reverse** — an approved moderation can be reversed, restoring
  the original marks. Stale proposals (score changed since
  proposal) and superseded reversals are refused rather than
  clobbering newer marks.

Every transition is audited
(`moderation_proposed/approved/rejected/reversed`) and
approve/reverse invalidate the broadsheet cache. Moderated
subjects are marked additively: `*` in the results, broadsheet
and student-detail pages, `"moderated": true` per subject plus
`"moderated_subjects"` in API results, and `moderated_subjects`
on broadsheet rows — present only when moderated, so frozen API
shapes are unchanged for unmoderated data. Core-rendered
report-card HTML/PDF do not show the marker yet. Backup gains an
additive `moderation_records` section (staff labels only; restore
never re-applies marks, and older backups still restore). Because
restored records carry labels rather than user accounts,
separation of duties cannot identify a restored proposer.

## Grade boundary simulator

Core (`eduassess.simulator`) is pure: it writes nothing.
`simulate_grade_boundaries` previews grade distribution, pass
count/rate and mean under proposed bands versus current bands;
`simulate_weights` does the same for proposed CA/exam weights
(each 0–100, summing to 100). Pass means total >= `pass_mark`
when given, otherwise "not the lowest band". Bands must number
at least two, have unique labels, and not overlap.

Django: the staff `simulator/` page and `api/simulator/` preview
proposed bands (JSON or `label,min,max` lines) and/or weights,
showing denominators (subject scores / students) and the count
of students whose grade would change. The simulator writes
nothing — applying a change is only via the existing
school-settings flow, which the page links to. Weights via the
core simulator require uniform CA/exam maximums; mixed maximums
fall back to local maths and are labelled as such.

## Class/arm comparison analytics

The staff `class-comparison/` page (and `class-comparison.csv`)
compares classes in the same term/session: class average, pass
rate, a per-subject average heat table (value and `n=` in every
cell; shading is decorative only), and register attendance rate.
Denominators are stated everywhere. Classes with fewer than 10
students are flagged `small_cohort` and labelled, because small
cohorts swing wildly. Teacher-scoped staff see only their
assigned classes, on the page and in the CSV.
