"""Intervention / remedial list rules.

Added in 1.5.0. Pure, zero-dependency.

Three staff-facing rules flag a student for follow-up, each with a
stated reason and denominator:

* **below pass in a core subject** -- a recorded total under the
  configured pass mark in one of the configured core subjects;
* **declining trend** -- the latest recorded term average is at
  least the configured number of points below the previous recorded
  term average (needs at least two terms with averages);
* **attendance risk** -- days present (present + late, matching the
  register counting rules) under the configured percentage of
  recorded days.

A rule with no data never flags: no core-subject marks, fewer than
two term averages, or no recorded attendance days all mean "not
assessed by this rule", never an invented zero. Thresholds are
school-configured; :data:`EXAMPLE_INTERVENTION_RULES` ships example
defaults, labelled as examples, so the page can be tried before a
school sets its own.

This is a staff-only surface in the Django layer: flagged lists are
never exposed to guardians.
"""
from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass

REASON_CORE_BELOW_PASS = "core_below_pass"
REASON_DECLINING_TREND = "declining_trend"
REASON_ATTENDANCE_RISK = "attendance_risk"
INTERVENTION_REASON_CODES = (
    REASON_CORE_BELOW_PASS,
    REASON_DECLINING_TREND,
    REASON_ATTENDANCE_RISK,
)


def _number(value, field, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number")
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{field} must be within {low}..{high}")
    return float(value)


@dataclass(frozen=True)
class InterventionRules:
    """School-configured intervention thresholds.

    ``core_subjects`` names the subjects the below-pass rule watches
    (empty = that rule is off). The numeric defaults are *examples*:
    a core pass mark of 40, a decline of 10 average points between
    consecutive recorded terms, and attendance under 75% of recorded
    days. Schools set their own.
    """

    core_subjects: tuple[str, ...] = ()
    core_pass_mark: float = 40.0
    decline_points: float = 10.0
    attendance_min_percent: float = 75.0

    def __post_init__(self) -> None:
        subjects = []
        for subject in self.core_subjects or ():
            name = str(subject or "").strip()
            if not name:
                raise ValueError("core_subjects must be non-empty names")
            if name not in subjects:
                subjects.append(name)
        object.__setattr__(self, "core_subjects", tuple(subjects))
        object.__setattr__(
            self, "core_pass_mark",
            _number(self.core_pass_mark, "core_pass_mark", 0, 100),
        )
        object.__setattr__(
            self, "decline_points",
            _number(self.decline_points, "decline_points", 0, 100),
        )
        object.__setattr__(
            self, "attendance_min_percent",
            _number(
                self.attendance_min_percent,
                "attendance_min_percent", 0, 100,
            ),
        )

    def to_dict(self) -> dict:
        return {
            "core_subjects": list(self.core_subjects),
            "core_pass_mark": self.core_pass_mark,
            "decline_points": self.decline_points,
            "attendance_min_percent": self.attendance_min_percent,
        }


# Example defaults only -- labelled examples, not a standard. A
# school configures its own core subjects and thresholds.
EXAMPLE_INTERVENTION_RULES = InterventionRules()


def intervention_rules_from_dict(values) -> InterventionRules:
    """Build rules from a settings dict; unknown keys raise."""
    if not values:
        return EXAMPLE_INTERVENTION_RULES
    if not isinstance(values, dict):
        raise ValueError("intervention rules must be an object")
    allowed = {
        "core_subjects", "core_pass_mark", "decline_points",
        "attendance_min_percent",
    }
    unknown = sorted(set(values) - allowed)
    if unknown:
        raise ValueError(
            f"unknown intervention rule key(s): {unknown} "
            f"(allowed: {sorted(allowed)})"
        )
    kwargs = {}
    if "core_subjects" in values:
        subjects = values["core_subjects"]
        if not isinstance(subjects, (list, tuple)):
            raise ValueError("core_subjects must be a list of names")
        kwargs["core_subjects"] = tuple(subjects)
    for key in ("core_pass_mark", "decline_points",
                "attendance_min_percent"):
        if key in values:
            kwargs[key] = values[key]
    return InterventionRules(**kwargs)


@dataclass(frozen=True)
class TermAverage:
    """One recorded term average, in chronological order supplied."""

    session: str
    term: str
    average: float

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "average", _number(self.average, "average", 0, 100)
        )

    @property
    def label(self) -> str:
        return " ".join(p for p in (self.session, self.term) if p) or self.term


@dataclass(frozen=True)
class InterventionStudent:
    """Inputs for one student; every field may be empty (no data).

    ``subject_totals`` is ``((subject, total), ...)`` for the period
    under review; ``term_averages`` is chronological, latest last;
    attendance is days present (present + late) over recorded days.
    """

    student_id: str
    name: str
    class_name: str = ""
    subject_totals: tuple[tuple[str, float], ...] = ()
    term_averages: tuple[TermAverage, ...] = ()
    attendance_present: int | None = None
    attendance_total: int | None = None

    def __post_init__(self) -> None:
        if not str(self.student_id or "").strip():
            raise ValueError("student_id is required")
        for subject, total in self.subject_totals:
            if not str(subject or "").strip():
                raise ValueError("subject names must not be empty")
            _number(total, f"total for {subject}", 0, 100)
        present, total = self.attendance_present, self.attendance_total
        if (present is None) != (total is None):
            raise ValueError(
                "attendance_present and attendance_total come together"
            )
        if total is not None:
            for value, field in ((present, "attendance_present"),
                                 (total, "attendance_total")):
                if isinstance(value, bool) or not isinstance(value, int):
                    raise ValueError(f"{field} must be a whole number")
            if total < 0 or not 0 <= present <= total:
                raise ValueError(
                    "attendance must satisfy 0 <= present <= total"
                )


@dataclass(frozen=True)
class InterventionReason:
    """One flag reason, with the numbers behind it."""

    code: str
    message: str
    detail: dict

    def to_dict(self) -> dict:
        return {
            "code": self.code,
            "message": self.message,
            "detail": dict(self.detail),
        }


@dataclass(frozen=True)
class InterventionFlag:
    """A flagged student and every reason that flagged them."""

    student_id: str
    name: str
    class_name: str
    reasons: tuple[InterventionReason, ...]
    denominators: dict

    def to_dict(self) -> dict:
        return {
            "student_id": self.student_id,
            "name": self.name,
            "class_name": self.class_name,
            "reasons": [r.to_dict() for r in self.reasons],
            "denominators": dict(self.denominators),
        }


def _fmt(value: float) -> str:
    return f"{value:g}"


def flag_interventions(
    students: Iterable[InterventionStudent],
    rules: InterventionRules = EXAMPLE_INTERVENTION_RULES,
) -> list[InterventionFlag]:
    """Flag students under ``rules``; unflagged students are omitted.

    Order follows the input order. Denominators record what each
    rule actually assessed for the student: core subjects recorded,
    terms with averages, and recorded attendance days.
    """
    if not isinstance(rules, InterventionRules):
        raise ValueError("rules must be an InterventionRules value")
    core_keys = {name.casefold() for name in rules.core_subjects}
    flags = []
    for student in students:
        reasons: list[InterventionReason] = []
        core_recorded = [
            (subject, total)
            for subject, total in student.subject_totals
            if subject.casefold() in core_keys
        ]
        below = [
            (subject, total) for subject, total in core_recorded
            if total < rules.core_pass_mark
        ]
        for subject, total in below:
            reasons.append(InterventionReason(
                code=REASON_CORE_BELOW_PASS,
                message=(
                    f"{subject} {_fmt(total)} is below the core pass "
                    f"mark {_fmt(rules.core_pass_mark)} "
                    f"({len(core_recorded)} core subject(s) recorded)"
                ),
                detail={
                    "subject": subject,
                    "total": total,
                    "core_pass_mark": rules.core_pass_mark,
                    "core_subjects_recorded": len(core_recorded),
                },
            ))
        averages = student.term_averages
        if len(averages) >= 2:
            previous, latest = averages[-2], averages[-1]
            drop = round(previous.average - latest.average, 2)
            if drop >= rules.decline_points and drop > 0:
                reasons.append(InterventionReason(
                    code=REASON_DECLINING_TREND,
                    message=(
                        f"Average fell {_fmt(drop)} points, from "
                        f"{_fmt(previous.average)} ({previous.label}) "
                        f"to {_fmt(latest.average)} ({latest.label}), "
                        f"over {len(averages)} recorded term(s)"
                    ),
                    detail={
                        "previous_average": previous.average,
                        "previous_period": previous.label,
                        "latest_average": latest.average,
                        "latest_period": latest.label,
                        "drop_points": drop,
                        "decline_points": rules.decline_points,
                        "terms_recorded": len(averages),
                    },
                ))
        if student.attendance_total:
            percent = round(
                student.attendance_present
                / student.attendance_total * 100, 2
            )
            if percent < rules.attendance_min_percent:
                reasons.append(InterventionReason(
                    code=REASON_ATTENDANCE_RISK,
                    message=(
                        f"Attendance {_fmt(percent)}% "
                        f"({student.attendance_present} of "
                        f"{student.attendance_total} recorded days) is "
                        f"below {_fmt(rules.attendance_min_percent)}%"
                    ),
                    detail={
                        "days_present": student.attendance_present,
                        "days_recorded": student.attendance_total,
                        "percent": percent,
                        "attendance_min_percent":
                            rules.attendance_min_percent,
                    },
                ))
        if reasons:
            flags.append(InterventionFlag(
                student_id=student.student_id,
                name=student.name,
                class_name=student.class_name,
                reasons=tuple(reasons),
                denominators={
                    "core_subjects_recorded": len(core_recorded),
                    "terms_with_averages": len(averages),
                    "attendance_days_recorded":
                        student.attendance_total or 0,
                },
            ))
    return flags
