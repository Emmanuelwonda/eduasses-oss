"""Gradebook computations: weighting, bands, ranking, summaries."""
from __future__ import annotations

from dataclasses import dataclass

from .models import GradingConfig, Student, SubjectScore


def weighted_total(score: SubjectScore, config: GradingConfig) -> float:
    """Return the weighted total out of 100 for one subject.

    Raw CA/exam marks are first normalised to percentages of their own
    maximums, then combined using the configured weights.
    """
    ca_pct = score.ca_score / score.ca_max * 100.0
    exam_pct = score.exam_score / score.exam_max * 100.0
    total = ca_pct * config.ca_weight / 100.0 + exam_pct * config.exam_weight / 100.0
    return round(total, 2)


def grade_for(total: float, config: GradingConfig) -> str:
    if not 0 <= total <= 100:
        raise ValueError("total must be within 0..100")
    for band in config.bands:
        if band.contains(total):
            return band.label
    raise ValueError(f"no grade band covers total {total}; check band configuration")


@dataclass(frozen=True)
class SubjectResult:
    subject: str
    total: float
    grade: str


@dataclass(frozen=True)
class StudentResult:
    student_id: str
    name: str
    class_name: str
    subjects: tuple[SubjectResult, ...]
    average: float
    position: int | None = None
    term: str = ""
    session: str = ""


def student_result(student: Student, config: GradingConfig) -> StudentResult:
    subjects = tuple(
        SubjectResult(s.subject, weighted_total(s, config), grade_for(weighted_total(s, config), config))
        for s in student.scores
    )
    average = round(sum(s.total for s in subjects) / len(subjects), 2) if subjects else 0.0
    return StudentResult(student.student_id, student.name, student.class_name, subjects, average,
                         term=student.term, session=student.session)


def rank_students(students: list[Student], config: GradingConfig) -> list[StudentResult]:
    """Rank by average, highest first, using competition ("1224") ranking."""
    results = sorted(
        (student_result(s, config) for s in students),
        key=lambda r: (-r.average, r.name.lower()),
    )
    ranked: list[StudentResult] = []
    for index, result in enumerate(results):
        if index and result.average == results[index - 1].average:
            position = ranked[-1].position
        else:
            position = index + 1
        ranked.append(
            StudentResult(
                result.student_id, result.name, result.class_name,
                result.subjects, result.average, position,
                term=result.term, session=result.session,
            )
        )
    return ranked


def class_summary(results: list[StudentResult]) -> dict:
    if not results:
        return {"students": 0, "class_average": 0.0, "highest_average": 0.0, "lowest_average": 0.0}
    averages = [r.average for r in results]
    return {
        "students": len(results),
        "class_average": round(sum(averages) / len(averages), 2),
        "highest_average": max(averages),
        "lowest_average": min(averages),
    }
