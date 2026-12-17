"""Behaviour / house points totals (v1.9).

Points are recorded by the school, positive or negative, under
categories the school chooses. :data:`BEHAVIOUR_CATEGORIES` is only
a tuple of example labels to start from -- it is school-configurable
and records may use any category text, so nothing here validates a
record's category against the examples.

Totals always carry their denominators: positive and negative sums
are reported separately alongside the net and the record count, so
a net of zero from no records is distinguishable from a net of zero
from records that cancel out. There is deliberately no function
that ranks students by negative points (or by net points) into a
league table; grouping is by student, class or house for the
school's own pastoral use.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

# Example category labels only -- schools configure their own list
# and may record any category text; see the module docstring.
BEHAVIOUR_CATEGORIES = (
    "helpfulness",
    "effort",
    "leadership",
    "disruption",
    "lateness",
    "uniform",
    "other",
)

MAX_POINTS = 100


def _clean_text(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


@dataclass(frozen=True)
class BehaviourRecordInfo:
    """One points record for one student.

    ``points`` is a non-zero integer (positive or negative);
    ``category`` is the school's own label, defaulting to
    ``"other"``. ``class_name``/``house`` name the student's group
    at the time of the record, for grouping totals.
    """

    student_id: str
    points: int
    category: str = "other"
    class_name: str = ""
    house: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "student_id", _clean_text(self.student_id))
        object.__setattr__(
            self, "category", _clean_text(self.category) or "other"
        )
        object.__setattr__(self, "class_name", _clean_text(self.class_name))
        object.__setattr__(self, "house", _clean_text(self.house))


@dataclass(frozen=True)
class PointsSummary:
    """Points totals with denominators.

    ``negative`` is the sum of the negative points (so it is zero or
    negative); ``net`` is ``positive + negative``.
    """

    positive: int
    negative: int
    net: int
    record_count: int


def validate_behaviour_points(points) -> list[str]:
    """Return validation errors for a points value ([] = ok).

    Points must be a non-zero integer (booleans and floats are
    rejected) with ``abs(points) <= 100``, a sanity bound against
    data-entry slips rather than a school policy.
    """
    if isinstance(points, bool) or not isinstance(points, int):
        return ["points must be a whole number"]
    errors: list[str] = []
    if points == 0:
        errors.append("points must not be zero")
    if abs(points) > MAX_POINTS:
        errors.append(f"points must be between -{MAX_POINTS} and {MAX_POINTS}")
    return errors


def _coerce_record(item) -> BehaviourRecordInfo:
    if isinstance(item, BehaviourRecordInfo):
        record = item
    elif isinstance(item, Mapping):
        try:
            record = BehaviourRecordInfo(
                student_id=item.get("student_id", ""),
                points=item["points"],
                category=item.get("category", "other"),
                class_name=item.get("class_name", ""),
                house=item.get("house", ""),
            )
        except KeyError as exc:
            raise ValueError("behaviour record dicts need points") from exc
    else:
        raise TypeError(
            "records must be BehaviourRecordInfo items or dicts of "
            "their fields"
        )
    errors = validate_behaviour_points(record.points)
    if errors:
        raise ValueError("; ".join(errors))
    return record


def summarise_points(records) -> PointsSummary:
    """Positive/negative/net totals and record count for ``records``.

    Items may be :class:`BehaviourRecordInfo` or dicts with its
    fields. An invalid points value raises ``ValueError`` rather
    than being skipped silently.
    """
    positive = 0
    negative = 0
    count = 0
    for item in records or ():
        record = _coerce_record(item)
        count += 1
        if record.points > 0:
            positive += record.points
        else:
            negative += record.points
    return PointsSummary(
        positive=positive,
        negative=negative,
        net=positive + negative,
        record_count=count,
    )


def points_by_student(records) -> dict[str, PointsSummary]:
    """Points totals keyed by student ID, in sorted ID order."""
    grouped: dict[str, list[BehaviourRecordInfo]] = {}
    for item in records or ():
        record = _coerce_record(item)
        grouped.setdefault(record.student_id, []).append(record)
    return {
        student_id: summarise_points(grouped[student_id])
        for student_id in sorted(grouped)
    }


def points_by_group(records, *, use_house: bool = False) -> dict[str, PointsSummary]:
    """Points totals keyed by class name, or by house if ``use_house``.

    Records with a blank group are totalled under ``"(no class)"``
    (or ``"(no house)"``) rather than dropped, so group totals
    always add up to the overall totals. Keys are sorted.
    """
    blank_label = "(no house)" if use_house else "(no class)"
    grouped: dict[str, list[BehaviourRecordInfo]] = {}
    for item in records or ():
        record = _coerce_record(item)
        group = record.house if use_house else record.class_name
        grouped.setdefault(group or blank_label, []).append(record)
    return {
        group: summarise_points(grouped[group]) for group in sorted(grouped)
    }
