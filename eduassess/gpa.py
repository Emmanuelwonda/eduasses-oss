"""Tertiary GPA mode: credit units, grade points, semester GPA, CGPA.

Added in 1.5.0. Pure, zero-dependency.

A subject may carry credit units. When units are present, a subject
total (0..100, from the ordinary gradebook) maps through a
school-configured grade-point scale to grade points; quality points
are ``points * credit_units``. Semester GPA is
``sum(quality points) / sum(credit units)`` over the subjects that
have units, and CGPA is the same ratio over *all* recorded subjects
across semesters -- never the mean of semester GPAs, which would
weight a light semester the same as a heavy one.

Subjects without credit units are excluded from GPA denominators
(they still count toward averages/positions exactly as before).
With no units anywhere, every function here returns a no-data result
(``gpa``/``cgpa`` is ``None``, never 0) and callers show nothing --
behaviour is unchanged from pre-1.5.0.

``EXAMPLE_GRADE_POINT_SCALE`` is an *example* 5.0 scale shipped so
the feature can be tried; it is not a claim about any institution's
or national body's scale. Schools must configure their own.

Rounding: GPA/CGPA are rounded to two decimals for display
(round-half-to-even, as elsewhere in the gradebook); quality points
and unit totals are kept unrounded so a CGPA computed from them is
exact. A GPA computed from already-rounded semester GPAs would drift,
so :func:`cumulative_gpa` takes course-level inputs.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class GradePointBand:
    """One grade-point band, e.g. ``GradePointBand("A", 70, 100, 5)``."""

    label: str
    minimum: float
    maximum: float
    points: float

    def __post_init__(self) -> None:
        label = str(self.label or "").strip()
        if not label:
            raise ValueError("grade-point band label must not be empty")
        object.__setattr__(self, "label", label)
        for field in ("minimum", "maximum", "points"):
            value = getattr(self, field)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"grade-point band {field} must be a number")
            if not math.isfinite(value):
                raise ValueError(f"grade-point band {field} must be finite")
            object.__setattr__(self, field, float(value))
        if not 0 <= self.minimum <= 100 or not 0 <= self.maximum <= 100:
            raise ValueError("grade-point band bounds must be within 0..100")
        if self.minimum > self.maximum:
            raise ValueError("grade-point band minimum exceeds maximum")
        if self.points < 0:
            raise ValueError("grade points must not be negative")

    def contains(self, total: float) -> bool:
        return self.minimum <= total <= self.maximum

    def to_dict(self) -> dict:
        return {
            "label": self.label,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "points": self.points,
        }


# Example only -- an example 5.0 scale. Schools must verify and
# configure their own; this package makes no claim that it matches
# any institution's or examination body's scale.
EXAMPLE_GRADE_POINT_SCALE: tuple[GradePointBand, ...] = (
    GradePointBand("A", 70, 100, 5.0),
    GradePointBand("B", 60, 69.99, 4.0),
    GradePointBand("C", 50, 59.99, 3.0),
    GradePointBand("D", 45, 49.99, 2.0),
    GradePointBand("E", 40, 44.99, 1.0),
    GradePointBand("F", 0, 39.99, 0.0),
)


def validate_grade_point_scale(
    scale: Iterable[GradePointBand],
) -> tuple[GradePointBand, ...]:
    """Validate a grade-point scale; return it as a tuple.

    Labels must be unique and bands must not overlap. Gaps are
    allowed at validation time but :func:`grade_points_for` raises
    for a total no band covers -- misconfiguration is loud, never a
    silently invented point value.
    """
    bands = tuple(scale)
    if not bands:
        raise ValueError("at least one grade-point band is required")
    labels = set()
    for band in bands:
        if not isinstance(band, GradePointBand):
            raise ValueError(
                "scale entries must be GradePointBand values, got "
                f"{type(band).__name__}"
            )
        if band.label in labels:
            raise ValueError(f"duplicate grade-point label {band.label!r}")
        labels.add(band.label)
    ordered = sorted(bands, key=lambda b: b.minimum)
    for prev, nxt in zip(ordered, ordered[1:]):
        if nxt.minimum <= prev.maximum:
            raise ValueError(
                f"grade-point bands {prev.label!r} and {nxt.label!r} overlap"
            )
    return bands


def grade_point_scale_from_dicts(rows) -> tuple[GradePointBand, ...]:
    """Build a scale from ``[{label, minimum, maximum, points}, ...]``."""
    bands = []
    for row in rows or []:
        if not isinstance(row, Mapping):
            raise ValueError(
                "each grade-point band must be an object like "
                '{"label": "A", "minimum": 70, "maximum": 100, '
                '"points": 5}'
            )
        bands.append(
            GradePointBand(
                label=row.get("label", ""),
                minimum=row.get("minimum", row.get("min")),
                maximum=row.get("maximum", row.get("max")),
                points=row.get("points"),
            )
        )
    return validate_grade_point_scale(bands)


def grade_points_for(
    total: float,
    scale: Iterable[GradePointBand] = EXAMPLE_GRADE_POINT_SCALE,
) -> float:
    """Grade points for a subject total under ``scale``."""
    if isinstance(total, bool) or not isinstance(total, (int, float)):
        raise ValueError("total must be a number")
    if not math.isfinite(total) or not 0 <= total <= 100:
        raise ValueError("total must be within 0..100")
    for band in validate_grade_point_scale(scale):
        if band.contains(total):
            return band.points
    raise ValueError(
        f"no grade-point band covers total {total}; check scale "
        "configuration"
    )


@dataclass(frozen=True)
class CourseResult:
    """One subject's total with its credit units (``None`` = no units)."""

    subject: str
    total: float
    credit_units: float | None = None

    def __post_init__(self) -> None:
        if not str(self.subject or "").strip():
            raise ValueError("subject must not be empty")
        if isinstance(self.total, bool) or not isinstance(
            self.total, (int, float)
        ):
            raise ValueError("total must be a number")
        if not math.isfinite(self.total) or not 0 <= self.total <= 100:
            raise ValueError("total must be within 0..100")
        object.__setattr__(self, "total", float(self.total))
        if self.credit_units is not None:
            units = self.credit_units
            if isinstance(units, bool) or not isinstance(units, (int, float)):
                raise ValueError("credit_units must be a number or None")
            if not math.isfinite(units) or units <= 0:
                raise ValueError("credit_units must be positive")
            object.__setattr__(self, "credit_units", float(units))


@dataclass(frozen=True)
class CoursePoints:
    """A course with its grade points and quality points resolved."""

    subject: str
    total: float
    credit_units: float
    grade_points: float
    quality_points: float

    def to_dict(self) -> dict:
        return {
            "subject": self.subject,
            "total": self.total,
            "credit_units": self.credit_units,
            "grade_points": self.grade_points,
            "quality_points": round(self.quality_points, 4),
        }


@dataclass(frozen=True)
class GpaResult:
    """Semester GPA (or CGPA) with its denominator stated.

    ``gpa`` is ``None`` when no course carried credit units -- a
    no-data result, never 0. ``courses`` lists only the courses that
    entered the denominator; ``excluded_subjects`` names the recorded
    subjects left out for having no units, so nothing is silently
    dropped.
    """

    gpa: float | None
    total_credit_units: float
    quality_points: float
    courses: tuple[CoursePoints, ...] = ()
    excluded_subjects: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "gpa": self.gpa,
            "total_credit_units": self.total_credit_units,
            "quality_points": round(self.quality_points, 4),
            "courses": [c.to_dict() for c in self.courses],
            "excluded_subjects": list(self.excluded_subjects),
        }


def _gpa_from_courses(courses, scale) -> GpaResult:
    bands = validate_grade_point_scale(scale)
    points_rows = []
    excluded = []
    for course in courses:
        if course.credit_units is None:
            excluded.append(course.subject)
            continue
        points = grade_points_for(course.total, bands)
        points_rows.append(
            CoursePoints(
                subject=course.subject,
                total=course.total,
                credit_units=course.credit_units,
                grade_points=points,
                quality_points=points * course.credit_units,
            )
        )
    total_units = sum(c.credit_units for c in points_rows)
    quality = sum(c.quality_points for c in points_rows)
    gpa = round(quality / total_units, 2) if total_units else None
    return GpaResult(
        gpa=gpa,
        total_credit_units=total_units,
        quality_points=quality,
        courses=tuple(points_rows),
        excluded_subjects=tuple(excluded),
    )


def semester_gpa(
    courses: Iterable[CourseResult],
    scale: Iterable[GradePointBand] = EXAMPLE_GRADE_POINT_SCALE,
) -> GpaResult:
    """GPA for one semester/term's courses."""
    return _gpa_from_courses(list(courses), scale)


def cumulative_gpa(
    semesters: Iterable[Iterable[CourseResult]],
    scale: Iterable[GradePointBand] = EXAMPLE_GRADE_POINT_SCALE,
) -> GpaResult:
    """CGPA across semesters: total quality points / total units.

    Takes course-level inputs per semester (not semester GPAs) so a
    semester with more units correctly weighs more.
    """
    courses = [course for semester in semesters for course in semester]
    return _gpa_from_courses(courses, scale)


def class_gpa_summary(gpas: Iterable[float | None]) -> dict:
    """Summary over a class's GPAs; ``None`` (no units) is excluded.

    The denominator (``students_with_gpa``) is stated explicitly;
    with no GPA at all the figures are ``None``, never 0.
    """
    values = [g for g in gpas if g is not None]
    if not values:
        return {
            "students_with_gpa": 0,
            "mean_gpa": None,
            "highest_gpa": None,
            "lowest_gpa": None,
        }
    return {
        "students_with_gpa": len(values),
        "mean_gpa": round(sum(values) / len(values), 2),
        "highest_gpa": max(values),
        "lowest_gpa": min(values),
    }
