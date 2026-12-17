"""CSV import/export.

Import format (one row per student-subject)::

    student_id,name,class_name,subject,ca_score,exam_score,ca_max,exam_max

``ca_max``/``exam_max`` may be omitted, defaulting to 40/60.
"""
from __future__ import annotations

import csv
import io

from .gradebook import StudentResult
from .models import Student, SubjectScore

IMPORT_FIELDS = ["student_id", "name", "class_name", "subject",
                 "ca_score", "exam_score", "ca_max", "exam_max"]


def import_students_csv(text: str) -> list[Student]:
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames is None:
        raise ValueError("CSV has no header row")
    missing = {"student_id", "name", "subject", "ca_score", "exam_score"} - set(reader.fieldnames)
    if missing:
        raise ValueError(f"CSV missing required columns: {sorted(missing)}")
    students: dict[str, Student] = {}
    for line, row in enumerate(reader, start=2):
        try:
            score = SubjectScore(
                subject=row["subject"].strip(),
                ca_score=float(row["ca_score"]),
                exam_score=float(row["exam_score"]),
                ca_max=float(row.get("ca_max") or 40),
                exam_max=float(row.get("exam_max") or 60),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError(f"CSV line {line}: {exc}") from exc
        sid = row["student_id"].strip()
        student = students.get(sid)
        if student is None:
            student = Student(sid, row["name"].strip(), (row.get("class_name") or "").strip())
            students[sid] = student
        student.scores.append(score)
    return list(students.values())


def export_students_csv(students: list[Student]) -> str:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=IMPORT_FIELDS)
    writer.writeheader()
    for student in students:
        for s in student.scores:
            writer.writerow({
                "student_id": student.student_id, "name": student.name,
                "class_name": student.class_name, "subject": s.subject,
                "ca_score": s.ca_score, "exam_score": s.exam_score,
                "ca_max": s.ca_max, "exam_max": s.exam_max,
            })
    return out.getvalue()


def export_results_csv(results: list[StudentResult]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["student_id", "name", "class_name", "subject", "total", "grade", "average", "position"])
    for r in results:
        for s in r.subjects:
            writer.writerow([r.student_id, r.name, r.class_name, s.subject,
                             s.total, s.grade, r.average, r.position])
    return out.getvalue()
