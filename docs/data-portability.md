# Data portability: Excel, backup/restore, audit, settings

v0.7 adds teacher-workflow and portability features. Everything here
works with synthetic/demo data exactly as with real school data; the
project still has no live school users, and AI features still default
to the mock provider.

## Score entry grid

Staff page `score-grid/`: pick class + subject + term/session and
enter CA/exam scores for every student in the class in one plain
HTML table (keyboard friendly, no JavaScript required).

- Blank cells are skipped — blank never becomes zero.
- Each cell is validated (numeric, within the configured CA/exam
  maxima). Valid rows save even when other rows have errors
  (partial save); the error summary names the student and field.
- Every save batch writes an audit entry (actor, class, subject,
  term/session, rows saved).

## Excel (.xlsx) import/export — zero dependency

`eduassess.xlsx_io` reads and writes `.xlsx` using only the Python
standard library (`zipfile` + XML). No openpyxl, no macros.

- **Export:** `results.xlsx` and `broadsheet.xlsx` staff downloads;
  core `write_xlsx(rows, sheet_name=...)` /
  `export_students_xlsx(students)`. Output is deterministic
  (same input → same bytes).
- **Import:** the import page accepts `.xlsx` as well as `.csv`,
  with the same validation and dry-run error reporting (spreadsheet
  row numbers). Core: `import_students_xlsx(data)` /
  `validate_students_xlsx(data)`. Shared strings and inline strings
  are both read; a named sheet can be selected.
- **Formulas are never executed.** A formula cell contributes only
  its cached value stored by the spreadsheet app; a formula with no
  cached value is rejected with an error naming the cell. Macros
  are ignored entirely (they are not read, let alone run).
- Malformed files (not a zip, missing parts, DOCTYPE/entity
  payloads, oversized archives) are rejected with `ValueError`.

The import columns are the same as CSV:
`student_id,name,class_name,subject,ca_score,exam_score,ca_max,exam_max,term,session`
(`ca_max`/`exam_max`/`term`/`session` optional).

## Backup and restore (JSON)

Staff page `backup/` plus management commands:

```bash
python manage.py export_backup > eduassess-backup.json
python manage.py import_backup eduassess-backup.json            # dry run
python manage.py import_backup eduassess-backup.json --apply    # write
```

- The payload is versioned (`schema_version: 1`) and carries an
  explicit `excluded` list. **Secrets are excluded entirely:**
  API keys, guardian-link token hashes and notification recipients
  are never exported, so a backup file cannot leak credentials.
  Guardian links and API keys must be re-issued after a restore.
- Restore is an idempotent upsert by natural keys. Always dry-run
  first: the report lists what would be created/updated plus
  conflicts and errors, and writes nothing until `--apply`
  (or the confirm step in the staff UI).
- Treat backup files as sensitive anyway: they contain student
  names and scores. Store and transfer them accordingly.

## Audit log viewer and export

Staff page `audit/`: filter by action, actor and date range;
`audit.csv` downloads the filtered log. The audit trail covers
imports, score-grid saves, comment decisions, guardian-link issue/
revoke/access, API-key use, backup/restore and settings changes.

## Health endpoint

`GET api/health/` (staff session or API key) returns the app
version, `db_ok`, whether an AI provider is configured
(`ai_configured: true/false` — never the key or its value), and
basic counts (classes, students, pending approvals). It is meant
for the host school's own monitoring, not public exposure.

## School settings (database-backed)

Staff page `school-settings/` stores weighting, grade bands,
domain traits and promotion rules in the database (migration
`0006`), with validation: weights must sum to 100, bands must be
sorted, non-overlapping and within 0–100, traits must be non-empty
strings, promotion numbers must be in range. When no settings row
exists, the app falls back to the existing Django settings /
defaults, so upgrading changes nothing until a school saves its
own settings. Example bands/traits remain examples — this package
makes no claim about any examination body's scale. Note: the
settings page prefills the effective values, so saving it without
edits stores the example bands/traits explicitly as your school's
settings — review them before saving.
