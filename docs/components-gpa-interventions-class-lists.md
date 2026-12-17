# CA components, GPA mode, interventions & class lists (v1.5.0)

v1.5.0 is an additive minor release: the frozen v1.0.0 surface and
the 1.1.0–1.4.0 additions are unchanged. Everything below is opt-in
by configuration — with no CA components configured and no subject
credit units set, behaviour is exactly as before. Still synthetic
data only, mock AI provider by default, no live school users or
pilot, and no real-provider evaluation yet (issue #4). Example
scales and thresholds shipped in the code are labelled examples,
not claims about any institution's or examination body's scale.

## CA components

A school can split continuous assessment into named components —
for example Quiz 1, Class test, Assignment — each with its own
maximum mark and a weight *within CA* (only the ratios matter;
weights need not sum to 100). Configure them on the school-settings
page (CA components section) or in the Django admin
(`AssessmentComponent`, migration `0013`).

The derived CA total is the weighted sum of component percentages,
scaled to the CA maximum, rounded to two decimals:

```
derived = ca_max * sum(weight_i * score_i / max_i) / sum(weight_i)
```

**Precedence:** when a student has any recorded component score
(`ComponentScore`, per student/subject/term/session) for a subject,
the derived CA wins over the manually entered CA mark, everywhere
results are computed (results, broadsheet, analytics, report cards,
transcripts, API). Derived subjects are labelled: `†` in
results/broadsheet/student pages, `"ca_source": "components"` per
subject and `"ca_derived_subjects"` in API results, and
`ca_derived_subjects` on broadsheet rows. With no component scores,
manual CA applies exactly as before.

**Missing components** are excluded and the remaining weights are
renormalised — a missing component is never treated as zero. A
recorded zero is a real score and counts in full. The score grid
shows each component as its own column plus the derived CA;
component marks save even before an exam mark exists (the subject
joins results once an exam mark is entered), and a blank manual CA
cell is filled with the derived total as the stored fallback.

CSV: add `component:<name>` columns (for example
`component:Quiz 1`). A blank cell means no recorded score. The
component must already be configured in school settings — the CSV
carries no maximum/weight — and an unknown component column is
flagged in the dry run and rejects the import before anything is
written. Exports add component columns only when the data carries
them, so the historical CSV shape is unchanged otherwise. The core
derivation is `eduassess.components.derive_ca_total`
(zero-dependency).

## Tertiary GPA mode

Subjects can carry credit units (`Subject.credit_units`, set in the
admin or via the CSV `credit_units` column; blank = no GPA
contribution). When units are present:

- a subject total maps through the school's grade-point scale
  (school-settings JSON; the shipped default is a labelled
  **example** 5.0 scale — set your institution's own);
- semester GPA = quality points / credit units over unit-bearing
  subjects (`gpa-summary/` page + CSV + `api/gpa-summary/`, with
  denominators and excluded subjects named);
- transcripts gain a semester-GPA line per term and a CGPA
  (total quality points / total units across terms — never the mean
  of semester GPAs), in HTML, PDF, CSV and the transcript API.

Subjects without units stay out of GPA denominators (and are named
as excluded); a student with no unit-bearing subjects shows no GPA,
never 0. With no units anywhere, GPA surfaces show the
not-configured state and everything else is unchanged. Core maths:
`eduassess.gpa` (`semester_gpa`, `cumulative_gpa`,
`class_gpa_summary`).

## Intervention / remedial list

`interventions/` (plus CSV and `api/interventions/`) flags students
for staff follow-up under school-configured thresholds
(school-settings JSON; shipped defaults are labelled examples, with
no core subjects named, so the below-pass rule is off until a school
names its core subjects):

- **below pass in a core subject** — a recorded total under the
  configured core pass mark in a configured core subject;
- **declining trend** — the latest term average is at least the
  configured points below the previous recorded term average;
- **attendance risk** — present + late under the configured
  percentage of recorded days (an explicit attendance summary wins
  over the daily register, the established precedence).

Every flag carries its reasons and denominators (core subjects
recorded, terms with averages, attendance days recorded). A rule
with no data never flags. **Staff only:** there is no guardian
route to this list, and teacher scope is respected. Core rules:
`eduassess.intervention.flag_interventions`.

## Printable class lists

`class-lists/` prints, with school branding applied:

- **register list** — numbered students with a blank mark column;
- **blank score sheet** — one blank column per configured CA
  component (or CA/exam/total when none are configured), plus exam
  and total;
- **seating list** — alphabetical, or random with a seed parameter:
  the same seed and class always produce the same plan, and the
  seed is printed on the list so it can be reproduced. Random order
  without a seed is refused rather than silently shuffled.

Each list is available as printable HTML (`class-lists/print/`) and
PDF (`class-lists/print.pdf`); only active students are listed and
teacher scope is respected. Core renderers:
`eduassess.class_lists`.

## Backup

Backups gain additive `assessment_components` and
`component_scores` sections; subject credit units and the
GPA-scale/intervention-rule settings ride additively inside the
existing `subjects`/`school_settings` sections. Older backups
without them restore unchanged and leave v1.5 data as it is.
