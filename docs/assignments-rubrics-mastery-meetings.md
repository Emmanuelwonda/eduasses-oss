# Assignments, rubrics, mastery & meetings (v1.8.0)

Additive minor release. Still synthetic data only in tests/demos,
mock AI by default, no live school users or pilot yet, and no
real-provider AI evaluation yet (issue #4).

## Assignments / homework

Staff create assignments at `assignments/` (class, subject, title,
instructions, due date/time, max marks, term/session, published
flag, optional rubric, optional CA component, optional learning
objectives). On `assignments/<pk>/` staff can:

- **Issue submission codes** for the whole class or one student.
  Students have no accounts: a one-student `EAA-XXXX-XXXX` code
  opens exactly that submission at `assignment-submit/<code>/`.
  Only the code's SHA-256 hash is stored; the raw code is shown
  once and never audited. Reissuing before submission replaces the
  hash (the old code dies); a submitted/graded row is never reset.
  The public page is rate-limited
  (`EDUASSESS_RATE_LIMIT_ASSIGNMENT`, default `30/60`) before the
  code is resolved, and unknown codes / unpublished assignments
  are the same generic 404.
- **Record paper submissions** with the actual submitted time.
- **Grade** by score, or by rubric (below), with feedback.
- **Apply a grade to a CA component** — explicit, audited staff
  action (`assignments/<pk>/submissions/<id>/apply-component/`),
  scaled to the component maximum, once only, never automatic.

Lateness is computed server-side at submission (`submitted > due`;
exactly on time is not late) and stored, so later due-date edits do
not rewrite history. Guardians see published assignments for their
own child's class — with that child's submission status, grade and
feedback — at `portal/students/<pk>/assignments/`; signed guardian
links list the same class assignments (no submission data) at
`guardian/<token>/assignments/`. Another child is a plain 404.

Codes are bearer credentials: whoever holds a code can submit as
that student. Identity checking is the school's responsibility, as
with quiz codes.

## Rubrics

Core `eduassess.rubrics`: criteria × levels (label, points,
descriptor) with per-criterion weights. Grading selects one level
per criterion; each criterion is normalised by its own maximum, so
the weighted total is
`100 * sum(weight * points / max_points) / sum(weight)` percent,
then scaled to the assignment's max marks. Validation reports
duplicate criteria/levels, non-positive weights, fewer than two
levels and unknown selections — nothing is silently repaired.

Staff build rubrics at `rubrics/`, one criterion per line:

```
Content | 2 | Excellent:4:Full and accurate; Good:3:Mostly complete; Weak:1:Gaps
Presentation | 1 | Clear:2:Neat; Messy:0:Hard to read
```

`rubrics/<pk>/print/` is a printable criteria × levels sheet.
Grading by rubric stores the per-criterion selections on the
submission, so the grade can always be explained.

## Learning objectives & mastery

Staff define objectives per subject at `objectives/` (code, title,
description) and link evidence: bank questions, assignments and
recorded scores (subject must match the objective). Mastery is
computed **only** from linked evidence:

- graded assignment submissions (grade / max marks),
- linked recorded scores ((CA + exam) / (CA max + exam max)),
- marked quiz attempts at linked questions (MCQ full marks or
  zero; short/essay the teacher's mark; unmarked answers are not
  evidence).

Every result carries denominators — evidence count, weighted marks
earned/possible — and below the minimum-evidence rule
(`EDUASSESS_MASTERY_MIN_EVIDENCE`, default 3) the result is
**insufficient evidence** with no percentage. A percentage is never
invented from one data point. Status bands (beginning < 50%,
developing 50–74%, secure ≥ 75%) are school-configurable examples,
not national standards.

Surfaces: class heatmap `objectives/mastery/?class_id=&subject_id=`,
student view `objectives/student/<pk>/`, and the guardian portal
`portal/students/<pk>/mastery/` (own child only). No objective
content ships with the package.

## Parent-teacher meeting slots

Staff create events at `meetings/` (whole school or one class,
published flag) and add slots (start/end, teacher label, location)
on `meetings/<pk>/`, which is also the printable roster. Guardians
book from `portal/students/<pk>/meetings/` for their own child.

Clash-proof by construction: conditional unique constraints allow
at most one active booking per slot and per event+child, and the
booking checks run under `select_for_update`, so two guardians
racing for one slot cannot both succeed — the loser gets a plain
refusal. Either side can cancel (staff roster or guardian portal);
cancellation is audited, keeps the row, and frees the slot for
rebooking. No external calendar is involved and nothing is emailed.

## Backup

Additive sections `rubrics`, `learning_objectives`, `assignments`,
`assignment_submissions`, `meeting_events`, `meeting_slots` and
`meeting_bookings`; objective links ride inside
questions/scores/assignments records. Older backups restore
unchanged. Submission access-code hashes are excluded — restored
submissions have no working code until staff reissue one. Meeting
guardians restore by username, re-linked only to existing guardian
profiles.
