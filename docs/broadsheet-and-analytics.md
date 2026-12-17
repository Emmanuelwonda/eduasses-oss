# Broadsheet, analytics, progress, and bulk report cards

New in v0.3. Everything here is computed from real entered scores by the
framework-free core (`eduassess.broadsheet`, `eduassess.bulk`); the Django
layer and CLI are thin wrappers over the same functions.

## Term and session

`Student` (core) and the Django `Score`/`CommentApproval` models carry
optional `term` and `session` labels (e.g. term `"Term 1"`, session
`"2026/2027"`). They are plain labels your school chooses — the package
does not impose a calendar. CSV import accepts optional `term,session`
columns; older CSV files without them still import. The same
`student_id` in different terms/sessions is treated as separate result
sets, which is what makes progress tracking possible.

## Class broadsheet

A broadsheet is the students × subjects matrix schools pin up or file:

```python
from eduassess import broadsheet, export_broadsheet_csv, render_broadsheet_html

sheet = broadsheet(ranked_results)
# {"subjects": [...], "rows": [{student_id, name, class_name, term,
#   session, scores: {subject: total}, grades: {...}, total, average,
#   position}, ...]}  rows in position order
csv_text = export_broadsheet_csv(ranked_results)   # blank cell = subject not taken
html = render_broadsheet_html(ranked_results, title="JSS 2 Broadsheet")
```

A subject a student did not take is an absent key / blank cell — never
a zero, so averages and positions are not silently dragged down.

CLI:

```bash
python3 -m eduassess broadsheet --input scores.csv --term "Term 1"
```

## Subject analytics

```python
from eduassess import subject_analytics

stats = subject_analytics(ranked_results, pass_mark=40.0)
# {subject: {count, mean, median, minimum, maximum,
#            pass_rate,          # percent at/above pass_mark
#            distribution}}      # {grade band label: count}, all bands
```

`pass_mark` is yours to set; the default 40 is a parameter default, not
a claim about any examination body's pass mark. Empty input returns
`{}`. A total falling in a gap of a custom band configuration counts
toward `count` but toward no band.

CLI: `python3 -m eduassess analytics --input scores.csv --term "Term 1"`
prints the same structure as JSON.

## Student progress across terms

```python
from eduassess import student_progress

progress = student_progress([("Term 1", result_t1), ("Term 2", result_t2)])
# {"terms": [{term, average, position}, ...], "deltas": [...],
#  "overall_delta": float | None,
#  "trend": "improving" | "declining" | "steady" | "insufficient_data"}
```

The trend label comes only from the student's real averages (overall
change beyond ±1.0 points); fewer than two terms is
`insufficient_data`. No prediction is made.

## Bulk report cards (ZIP)

```python
from eduassess import BulkEntry, build_bulk_report_zip

zip_bytes, manifest = build_bulk_report_zip(
    [BulkEntry(result, workflow, scores=raw_scores), ...],
    school_name="Example School", term="Term 1",
)
```

Only students whose comment is **teacher-approved** get a PDF in the
ZIP. Everyone else — pending, rejected, or no comment — is listed in
`manifest.json` inside the ZIP with the reason, never silently
included or dropped. Filenames are sanitised student IDs.

CLI, with teacher-supplied approved comments as JSON
(`{student_id: {"approved_text": "...", "teacher": "..."}}`):

```bash
python3 -m eduassess bulk-reports --input scores.csv \
    --comments-json approved.json --output report-cards.zip \
    --school "Example School" --term "Term 1"
```

In Django, the broadsheet page has a bulk-download button (POST, staff
only) that does the same using each student's latest approved comment.
