"""CSV import/export.

Import format (one row per student-subject)::

    student_id,name,class_name,subject,ca_score,exam_score,ca_max,exam_max,term,session

``ca_max``/``exam_max`` may be omitted, defaulting to 40/60. ``term`` and
``session`` are optional too: old files without them still import, with
empty term/session.

Added in 1.5.0 (all optional; old files import unchanged): a
``credit_units`` column (the subject's tertiary credit units) and CA
component columns named ``component:<name>`` -- for example
``component:Quiz 1``. A blank component cell means no recorded score
for that component (missing, never zero; see
:mod:`eduassess.components` for the excluded-and-renormalised
derivation). Component marks are carried on
``SubjectScore.component_scores``; deriving the CA total needs the
school's component configuration (maximums/weights), which the CSV
does not carry, so ``ca_score`` in the file stays the manual CA mark
until the Django layer applies component precedence. Exports add
these columns only when the data actually carries them, so the
historical export shape is unchanged for ordinary scores. The same ``student_id`` in a different term/session
imports as a separate :class:`~eduassess.models.Student` entry, so one
file can carry several terms. Rows for the same
``(student_id, term, session)`` must agree on name and class; a conflict
raises ``ValueError`` naming the CSV line.

Exports escape string cells that would be read as spreadsheet formulas
(see :func:`eduassess.security.escape_csv_cell`); ordinary values are
exported unchanged and round-trip exactly, while a trigger-leading
value (``=...``, ``@...``) gains a protective leading quote.
"""
from __future__ import annotations

import csv
import io

from .gradebook import StudentResult
from .models import Student, SubjectScore
from .security import escape_csv_cell

IMPORT_FIELDS = ["student_id", "name", "class_name", "subject",
                 "ca_score", "exam_score", "ca_max", "exam_max",
                 "term", "session"]

#: Prefix of a CA component column, e.g. ``component:Quiz 1`` (1.5.0).
COMPONENT_COLUMN_PREFIX = "component:"


def _parse_students_csv(text: str):
    """Parse CSV collecting every row error instead of stopping early.

    Returns ``(students, errors, row_count)`` where errors are
    ``{"line": int, "message": str}`` dicts (line 1 is the header).
    Rows with errors are skipped; valid rows still parse, so a dry
    run can report all problems in one pass.
    """
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        return [], [{"line": 1, "message": "CSV has no header row"}], 0
    missing = {"student_id", "name", "subject", "ca_score", "exam_score"} - set(reader.fieldnames)
    if missing:
        return [], [{
            "line": 1,
            "message": f"CSV missing required columns: {sorted(missing)}",
        }], 0
    students: dict[tuple[str, str, str], Student] = {}
    errors: list[dict] = []
    row_count = 0
    for line, row in enumerate(reader, start=2):
        if row is None or all(
            not (value or "").strip() for value in row.values() if value
        ):
            continue  # blank lines are ignored, not errors
        row_count += 1
        try:
            component_scores = []
            for column in reader.fieldnames or []:
                if not column.startswith(COMPONENT_COLUMN_PREFIX):
                    continue
                component_name = column[
                    len(COMPONENT_COLUMN_PREFIX):
                ].strip()
                if not component_name:
                    raise ValueError(
                        f"component column {column!r} has no name"
                    )
                raw = (row.get(column) or "").strip()
                if raw:
                    component_scores.append(
                        (component_name, float(raw))
                    )
            credit_raw = (row.get("credit_units") or "").strip()
            score = SubjectScore(
                subject=(row["subject"] or "").strip(),
                ca_score=float(row["ca_score"]),
                exam_score=float(row["exam_score"]),
                ca_max=float(row.get("ca_max") or 40),
                exam_max=float(row.get("exam_max") or 60),
                component_scores=tuple(component_scores),
                credit_units=float(credit_raw) if credit_raw else None,
            )
        except (TypeError, ValueError) as exc:
            errors.append({"line": line, "message": str(exc)})
            continue
        sid = (row["student_id"] or "").strip()
        name = (row["name"] or "").strip()
        class_name = (row.get("class_name") or "").strip()
        term = (row.get("term") or "").strip()
        session = (row.get("session") or "").strip()
        key = (sid, term, session)
        student = students.get(key)
        if student is None:
            try:
                student = Student(sid, name, class_name, term=term, session=session)
            except ValueError as exc:
                errors.append({"line": line, "message": str(exc)})
                continue
            students[key] = student
        elif student.name != name or student.class_name != class_name:
            errors.append({
                "line": line,
                "message": (
                    f"conflicting name/class for student_id {sid!r} "
                    f"(term {term!r}, session {session!r}): "
                    f"{student.name!r}/{student.class_name!r} vs "
                    f"{name!r}/{class_name!r}"
                ),
            })
            continue
        if any(existing.subject == score.subject for existing in student.scores):
            errors.append({
                "line": line,
                "message": (
                    f"duplicate subject {score.subject!r} for student_id "
                    f"{sid!r} (term {term!r}, session {session!r})"
                ),
            })
            continue
        student.scores.append(score)
    return list(students.values()), errors, row_count


def validate_students_csv(text: str) -> dict:
    """Dry-run validation: report row errors without importing anything.

    Returns ``{"valid": bool, "rows": int, "students": int,
    "scores": int, "errors": [{"line", "message"}, ...]}``. Counts
    describe the rows that parsed cleanly; nothing is persisted --
    this function has no side effects at all.
    """
    students, errors, row_count = _parse_students_csv(text)
    return {
        "valid": not errors,
        "rows": row_count,
        "students": len(students),
        "scores": sum(len(s.scores) for s in students),
        "errors": errors,
    }


def import_students_csv(text: str) -> list[Student]:
    """Import, raising ``ValueError`` naming the first bad CSV line."""
    students, errors, _rows = _parse_students_csv(text)
    if errors:
        first = errors[0]
        raise ValueError(f"CSV line {first['line']}: {first['message']}")
    return students


def export_students_csv(students: list[Student]) -> str:
    # 1.5.0 columns appear only when the data carries them, so the
    # historical header/rows are unchanged for ordinary scores.
    component_names = []
    has_credit_units = False
    for student in students:
        for s in student.scores:
            for name, _score in getattr(s, "component_scores", ()):
                if name not in component_names:
                    component_names.append(name)
            if getattr(s, "credit_units", None) is not None:
                has_credit_units = True
    fields = list(IMPORT_FIELDS)
    if has_credit_units:
        fields.append("credit_units")
    fields.extend(
        f"{COMPONENT_COLUMN_PREFIX}{name}" for name in component_names
    )
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=fields)
    writer.writeheader()
    for student in students:
        for s in student.scores:
            row = {
                "student_id": escape_csv_cell(student.student_id),
                "name": escape_csv_cell(student.name),
                "class_name": escape_csv_cell(student.class_name),
                "subject": escape_csv_cell(s.subject),
                "ca_score": s.ca_score, "exam_score": s.exam_score,
                "ca_max": s.ca_max, "exam_max": s.exam_max,
                "term": escape_csv_cell(student.term),
                "session": escape_csv_cell(student.session),
            }
            if has_credit_units:
                units = getattr(s, "credit_units", None)
                row["credit_units"] = units if units is not None else ""
            recorded = dict(getattr(s, "component_scores", ()))
            for name in component_names:
                row[f"{COMPONENT_COLUMN_PREFIX}{name}"] = recorded.get(
                    name, ""
                )
            writer.writerow(row)
    return out.getvalue()


def export_results_csv(results: list[StudentResult]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["student_id", "name", "class_name", "subject", "total",
                     "grade", "average", "position", "term", "session"])
    for r in results:
        for s in r.subjects:
            writer.writerow([escape_csv_cell(r.student_id),
                             escape_csv_cell(r.name),
                             escape_csv_cell(r.class_name),
                             escape_csv_cell(s.subject),
                             s.total, escape_csv_cell(s.grade),
                             r.average, r.position,
                             escape_csv_cell(getattr(r, "term", "")),
                             escape_csv_cell(getattr(r, "session", ""))])
    return out.getvalue()
