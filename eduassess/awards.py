"""Deterministic award selection over plain data (framework-free core).

Pure functions only: nothing is read from or written to storage, no
student data is bundled, and every award carries a ``criteria`` string
stating the rule and the denominator it was computed from, so a
certificate (see :mod:`eduassess.certificates`) never claims more than
the numbers support.

Tie rule (shared by the ranked awards): students are ordered by value
descending, then ``student_id`` ascending, and given competition
("1224") ranks -- tied students share a rank. ``n`` is a cutoff on
*positions in that order*, and everyone tied with the student at the
cutoff position is included, so an award list may be longer than
``n``. Values are rounded to two decimals before ranking (matching
the gradebook), and ties are judged on the rounded value.

Inputs are plain data. Each function documents the dataclass, dict
and tuple shapes it accepts; anything else raises ``TypeError`` /
``ValueError`` rather than being guessed at.
"""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

AWARD_OVERALL_TOP = "overall_top"
AWARD_SUBJECT_BEST = "subject_best"
AWARD_MOST_IMPROVED = "most_improved"
AWARD_PERFECT_ATTENDANCE = "perfect_attendance"
AWARD_KINDS = (
    AWARD_OVERALL_TOP,
    AWARD_SUBJECT_BEST,
    AWARD_MOST_IMPROVED,
    AWARD_PERFECT_ATTENDANCE,
)

ATTENDANCE_STATUSES = ("present", "late", "absent", "excused")
_STATUS_ALIASES = {
    "present": "present", "p": "present",
    "late": "late", "l": "late",
    "absent": "absent", "a": "absent",
    "excused": "excused", "e": "excused",
}


@dataclass(frozen=True)
class Award:
    """One student's award.

    ``value`` is the number the award was decided on (average, subject
    score, improvement in points, or 100.0 for perfect attendance).
    ``rank`` is the competition rank (1 is best; tied students share
    it). ``criteria`` states the rule and denominator in plain text.
    ``subject`` is set for subject awards, ``note`` carries flags such
    as late arrivals on a perfect-attendance award.
    """

    kind: str
    student_id: str
    label: str
    value: float
    rank: int
    criteria: str
    subject: str = ""
    note: str = ""

    def __post_init__(self) -> None:
        if self.kind not in AWARD_KINDS:
            raise ValueError(f"kind must be one of {AWARD_KINDS}")
        if not isinstance(self.student_id, str) or not self.student_id.strip():
            raise ValueError("student_id must be a non-empty string")
        if not isinstance(self.label, str) or not self.label.strip():
            raise ValueError("label must be a non-empty string")
        _number(self.value, "value")
        if isinstance(self.rank, bool) or not isinstance(self.rank, int) \
                or self.rank < 1:
            raise ValueError("rank must be a positive whole number")
        if not isinstance(self.criteria, str) or not self.criteria.strip():
            raise ValueError("criteria must be a non-empty string")
        object.__setattr__(self, "student_id", self.student_id.strip())
        object.__setattr__(self, "label", self.label.strip())
        object.__setattr__(self, "value", round(float(self.value), 2))
        object.__setattr__(self, "criteria", self.criteria.strip())
        object.__setattr__(self, "subject", str(self.subject).strip())
        object.__setattr__(self, "note", str(self.note).strip())

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "student_id": self.student_id,
            "label": self.label,
            "value": self.value,
            "rank": self.rank,
            "criteria": self.criteria,
            "subject": self.subject,
            "note": self.note,
        }


@dataclass(frozen=True)
class StudentAverage:
    """A student's average for one term (input to ranked awards)."""

    student_id: str
    average: float
    name: str = ""


@dataclass(frozen=True)
class SubjectAwardEntry:
    """One student's score in one subject (input to subject_best)."""

    student_id: str
    subject: str
    score: float
    name: str = ""


@dataclass(frozen=True)
class AttendanceRecord:
    """Recorded attendance counts for one student (one term).

    ``total`` is the number of recorded school days; when omitted it
    is ``present + late + absent + excused``. It may not be less than
    that sum. A total *greater* than the sum means some days are
    unmarked, which blocks a perfect-attendance award (unmarked days
    are not evidence of presence).
    """

    student_id: str
    present: int = 0
    late: int = 0
    absent: int = 0
    excused: int = 0
    total: int | None = None
    name: str = ""


def _number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite, got {value!r}")
    return number


def _score(value: object, label: str) -> float:
    number = _number(value, label)
    if not 0.0 <= number <= 100.0:
        raise ValueError(f"{label} must be within 0..100, got {value!r}")
    return round(number, 2)


def _student_id(value: object, label: str = "student_id") -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _cutoff(n: object) -> int:
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ValueError("n must be a positive whole number")
    return n


def _fmt(value: float) -> str:
    return f"{value:.2f}"


def _ranked_cutoff(rows: list[tuple[str, float]], n: int):
    """Yield (student_id, value, rank) for the top-``n`` with ties.

    ``rows`` are (student_id, value); ordering is value descending,
    then student_id ascending. Everyone tied at the cutoff value is
    included; ranks are competition ranks.
    """
    ordered = sorted(rows, key=lambda row: (-row[1], row[0]))
    if not ordered:
        return []
    cutoff_value = ordered[min(n, len(ordered)) - 1][1]
    included = [row for row in ordered if row[1] >= cutoff_value]
    result = []
    for index, (student_id, value) in enumerate(included):
        if index and value == included[index - 1][1]:
            rank = result[-1][2]
        else:
            rank = index + 1
        result.append((student_id, value, rank))
    return result


def _coerce_averages(items, label: str) -> dict[str, float]:
    """Normalise average inputs to {student_id: average}.

    Accepts a mapping ``student_id -> average`` (``None`` values mean
    "no average recorded" and are dropped), or an iterable of
    :class:`StudentAverage`, dicts with ``student_id``/``average``
    keys, ``(student_id, average)`` tuples, or objects with
    ``student_id`` and ``average`` attributes (e.g. ``StudentResult``).
    A ``None`` average in any shape means missing and is dropped.
    Duplicate student_ids raise ``ValueError``.
    """
    if items is None:
        raise TypeError(f"{label} must be a mapping or iterable, not None")
    pairs: list[tuple[object, object]] = []
    if isinstance(items, Mapping):
        pairs = list(items.items())
    elif isinstance(items, Iterable) and not isinstance(items, (str, bytes)):
        for item in items:
            if isinstance(item, StudentAverage):
                pairs.append((item.student_id, item.average))
            elif isinstance(item, Mapping):
                if "student_id" not in item or "average" not in item:
                    raise ValueError(
                        f"{label} dicts need student_id and average keys"
                    )
                pairs.append((item["student_id"], item["average"]))
            elif isinstance(item, (tuple, list)) and len(item) == 2:
                pairs.append((item[0], item[1]))
            elif hasattr(item, "student_id") and hasattr(item, "average"):
                pairs.append((item.student_id, item.average))
            else:
                raise TypeError(
                    f"{label} items must be StudentAverage, dicts, "
                    "(student_id, average) tuples or objects with "
                    f"student_id/average, got {type(item).__name__}"
                )
    else:
        raise TypeError(f"{label} must be a mapping or iterable")
    averages: dict[str, float] = {}
    for raw_id, raw_average in pairs:
        student_id = _student_id(raw_id)
        if student_id in averages:
            raise ValueError(f"duplicate student_id in {label}: {student_id}")
        if raw_average is None:
            continue
        averages[student_id] = _score(raw_average, f"average for {student_id}")
    return averages


def overall_top(students_with_average, n: int = 3) -> list[Award]:
    """Top ``n`` students by average, ties at the cutoff included.

    ``students_with_average`` accepts the shapes documented in
    :func:`_coerce_averages` (mapping, ``StudentAverage`` list, dicts,
    tuples, or ``StudentResult`` objects). Order is average
    descending, then ``student_id``; tied students share a rank.
    Empty input returns ``[]``.
    """
    n = _cutoff(n)
    averages = _coerce_averages(students_with_average, "students_with_average")
    total = len(averages)
    awards = []
    for student_id, value, rank in _ranked_cutoff(list(averages.items()), n):
        awards.append(Award(
            kind=AWARD_OVERALL_TOP,
            student_id=student_id,
            label=f"Overall Top {n}",
            value=value,
            rank=rank,
            criteria=(
                f"Ranked {rank} of {total} student(s) by term average "
                f"({_fmt(value)}); top {n} awarded, ties at the cutoff "
                "included."
            ),
        ))
    return awards


def _coerce_subject_entries(scores) -> dict[str, list[tuple[str, float]]]:
    """Normalise subject-score inputs to {subject: [(id, score)]}.

    Accepts a mapping ``subject -> iterable`` of
    ``(student_id, score)`` tuples / dicts with ``student_id`` and
    ``score`` (or ``total``) / :class:`SubjectAwardEntry`, or a flat
    iterable of :class:`SubjectAwardEntry`, dicts with ``student_id``,
    ``subject`` and ``score``/``total``, or ``(student_id, subject,
    score)`` tuples.
    """
    grouped: dict[str, list[tuple[str, float]]] = {}

    def add(subject: object, raw_id: object, raw_score: object) -> None:
        if not isinstance(subject, str) or not subject.strip():
            raise ValueError("subject must be a non-empty string")
        subject = subject.strip()
        student_id = _student_id(raw_id)
        rows = grouped.setdefault(subject, [])
        if any(existing == student_id for existing, _ in rows):
            raise ValueError(
                f"duplicate score for {student_id} in {subject}"
            )
        rows.append((student_id, _score(raw_score, f"score for {student_id}")))

    if scores is None:
        raise TypeError("scores must be a mapping or iterable, not None")
    if isinstance(scores, Mapping):
        for subject, entries in scores.items():
            if not isinstance(subject, str) or not subject.strip():
                raise ValueError("subject must be a non-empty string")
            grouped.setdefault(subject.strip(), [])
            if entries is None:
                continue
            for entry in entries:
                if isinstance(entry, SubjectAwardEntry):
                    add(subject, entry.student_id, entry.score)
                elif isinstance(entry, Mapping):
                    add(subject, entry.get("student_id"),
                        entry.get("score", entry.get("total")))
                elif isinstance(entry, (tuple, list)) and len(entry) == 2:
                    add(subject, entry[0], entry[1])
                else:
                    raise TypeError(
                        "per-subject entries must be SubjectAwardEntry, "
                        "dicts or (student_id, score) tuples"
                    )
    elif isinstance(scores, Iterable) and not isinstance(scores, (str, bytes)):
        for entry in scores:
            if isinstance(entry, SubjectAwardEntry):
                add(entry.subject, entry.student_id, entry.score)
            elif isinstance(entry, Mapping):
                add(entry.get("subject"), entry.get("student_id"),
                    entry.get("score", entry.get("total")))
            elif isinstance(entry, (tuple, list)) and len(entry) == 3:
                add(entry[1], entry[0], entry[2])
            else:
                raise TypeError(
                    "scores items must be SubjectAwardEntry, dicts or "
                    "(student_id, subject, score) tuples"
                )
    else:
        raise TypeError("scores must be a mapping or iterable")
    return grouped


def subject_best(scores) -> dict[str, list[Award]]:
    """Best score in each subject; every student tied at the top wins.

    ``scores`` accepts the shapes documented in
    :func:`_coerce_subject_entries`. Returns a dict keyed by subject
    (subjects sorted alphabetically); each list is ordered by
    ``student_id`` and every winner has rank 1. A subject with no
    scores maps to ``[]``; empty input returns ``{}``.
    """
    grouped = _coerce_subject_entries(scores)
    result: dict[str, list[Award]] = {}
    for subject in sorted(grouped):
        rows = grouped[subject]
        if not rows:
            result[subject] = []
            continue
        best = max(score for _, score in rows)
        result[subject] = [
            Award(
                kind=AWARD_SUBJECT_BEST,
                student_id=student_id,
                label=f"Best in {subject}",
                value=best,
                rank=1,
                criteria=(
                    f"Highest {subject} score ({_fmt(best)}) among "
                    f"{len(rows)} recorded score(s); ties included."
                ),
                subject=subject,
            )
            for student_id, score in sorted(rows)
            if score == best
        ]
    return result


def most_improved(previous, current, n: int = 3) -> list[Award]:
    """Top ``n`` by average improvement, ties at the cutoff included.

    ``previous`` and ``current`` each accept the average shapes in
    :func:`_coerce_averages`. A student missing either term (absent
    from one side, or a ``None`` average) is excluded, as is any
    student whose average did not strictly increase. ``value`` is
    the improvement in points (current - previous, rounded to two
    decimals); ordering is improvement descending, then
    ``student_id``. Empty/eligible-free input returns ``[]``.
    """
    n = _cutoff(n)
    before = _coerce_averages(previous, "previous")
    after = _coerce_averages(current, "current")
    eligible = {
        student_id: round(after[student_id] - before[student_id], 2)
        for student_id in before.keys() & after.keys()
    }
    eligible = {sid: delta for sid, delta in eligible.items() if delta > 0}
    total = len(before.keys() & after.keys())
    awards = []
    for student_id, delta, rank in _ranked_cutoff(list(eligible.items()), n):
        awards.append(Award(
            kind=AWARD_MOST_IMPROVED,
            student_id=student_id,
            label="Most Improved",
            value=delta,
            rank=rank,
            criteria=(
                f"Average rose from {_fmt(before[student_id])} to "
                f"{_fmt(after[student_id])} (+{_fmt(delta)} points), "
                f"ranked {rank} by improvement among {total} student(s) "
                "with averages in both terms; only positive improvement "
                "awarded, ties at the cutoff included."
            ),
        ))
    return awards


def _count(value: object, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be a non-negative whole number")
    return value


def _coerce_attendance(records) -> list[AttendanceRecord]:
    """Normalise attendance inputs to AttendanceRecord list.

    Each record is an :class:`AttendanceRecord` or a dict with
    ``student_id`` plus either counts (``present``/``days_present``,
    ``late``, ``absent``/``days_absent``, ``excused``, optional
    ``total``/``total_days``) or daily ``statuses`` (also
    ``daily_statuses``): an iterable of ``present``/``late``/
    ``absent``/``excused`` (case-insensitive; ``P``/``L``/``A``/``E``
    also accepted). Counts and statuses together raise.
    """
    if records is None or isinstance(records, (str, bytes, Mapping)) \
            or not isinstance(records, Iterable):
        raise TypeError("records must be an iterable of attendance records")
    coerced: list[AttendanceRecord] = []
    seen: set[str] = set()
    for record in records:
        if isinstance(record, AttendanceRecord):
            item = record
            student_id = _student_id(item.student_id)
            counts = {
                "present": _count(item.present, "present"),
                "late": _count(item.late, "late"),
                "absent": _count(item.absent, "absent"),
                "excused": _count(item.excused, "excused"),
            }
            total = None if item.total is None else _count(item.total, "total")
        elif isinstance(record, Mapping):
            student_id = _student_id(record.get("student_id"))
            statuses = record.get("statuses", record.get("daily_statuses"))
            count_keys = ("present", "days_present", "late", "absent",
                          "days_absent", "excused")
            if statuses is not None and any(k in record for k in count_keys):
                raise ValueError(
                    f"record for {student_id} has both counts and statuses"
                )
            if statuses is not None:
                counts = dict.fromkeys(ATTENDANCE_STATUSES, 0)
                if isinstance(statuses, (str, bytes)) \
                        or not isinstance(statuses, Iterable):
                    raise TypeError("statuses must be an iterable of statuses")
                for status in statuses:
                    key = str(status).strip().lower()
                    if key not in _STATUS_ALIASES:
                        raise ValueError(
                            f"unknown attendance status {status!r}; "
                            f"expected one of {ATTENDANCE_STATUSES}"
                        )
                    counts[_STATUS_ALIASES[key]] += 1
                total = None
            else:
                counts = {
                    "present": _count(
                        record.get("present", record.get("days_present", 0)),
                        "present"),
                    "late": _count(record.get("late", 0), "late"),
                    "absent": _count(
                        record.get("absent", record.get("days_absent", 0)),
                        "absent"),
                    "excused": _count(record.get("excused", 0), "excused"),
                }
                raw_total = record.get("total", record.get("total_days"))
                total = None if raw_total is None else _count(raw_total, "total")
        else:
            raise TypeError(
                "records must be AttendanceRecord objects or dicts, "
                f"got {type(record).__name__}"
            )
        if student_id in seen:
            raise ValueError(f"duplicate attendance record for {student_id}")
        seen.add(student_id)
        accounted = sum(counts.values())
        if total is not None and total < accounted:
            raise ValueError(
                f"total for {student_id} is less than the recorded days"
            )
        coerced.append(AttendanceRecord(
            student_id=student_id, total=total, **counts,
        ))
    return coerced


def perfect_attendance(records) -> list[Award]:
    """Students present on every recorded school day.

    Perfect means: ``absent == 0``, ``excused == 0`` (an excused day
    is still a day not in school), every recorded day accounted for
    (no unmarked days), and ``total > 0``. **Late arrivals count as
    attended and do not break perfect attendance**, but they are
    flagged in the award's ``note`` and ``criteria`` so the record is
    never overstated. ``value`` is 100.0 (percent of recorded days
    attended) and every winner has rank 1; order is ``student_id``.
    Empty input returns ``[]``.
    """
    awards = []
    for record in sorted(_coerce_attendance(records),
                         key=lambda r: r.student_id):
        accounted = (record.present + record.late
                     + record.absent + record.excused)
        total = record.total if record.total is not None else accounted
        if total <= 0 or accounted != total:
            continue
        if record.absent or record.excused:
            continue
        note = (
            f"Includes {record.late} late arrival(s); late counts as "
            "attended."
            if record.late else ""
        )
        awards.append(Award(
            kind=AWARD_PERFECT_ATTENDANCE,
            student_id=record.student_id,
            label="Perfect Attendance",
            value=100.0,
            rank=1,
            criteria=(
                f"Attended all {total} of {total} recorded school "
                f"day(s) (present {record.present}, late {record.late}, "
                "absent 0, excused 0); late counts as attended but is "
                "flagged."
            ),
            note=note,
        ))
    return awards
