"""School clinic visits: guardian-safe summaries (v1.9).

This module deliberately knows only what a guardian may be shown:
when the visit happened, a broad reason category, a summary written
for guardians, and an optional follow-up date. There are no staff
notes or diagnosis fields on :class:`ClinicVisitInfo`, and when
visits arrive as dicts (e.g. straight from a database row that also
holds internal columns) :func:`guardian_clinic_summary` copies only
the four guardian-safe fields and drops everything else --
``staff_notes``, ``diagnosis`` and any other key never reach the
output. Internal clinical detail stays in the school's own records,
outside this core.

Counts carry their denominators: the total visit count is reported
alongside the per-reason counts.
"""
from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass

# The only fields a guardian summary may ever contain.
_GUARDIAN_FIELDS = (
    "visited_on",
    "reason_category",
    "guardian_summary",
    "follow_up_on",
)


def _clean_text(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


def _coerce_date(value, label: str) -> datetime.date:
    """Accept a date, datetime or ISO string; else raise ValueError."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError(f"{label} must be a date or an ISO date string (YYYY-MM-DD)")


def _optional_date(value, label: str) -> datetime.date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _coerce_date(value, label)


@dataclass(frozen=True)
class ClinicVisitInfo:
    """One clinic visit, guardian-safe fields only.

    ``reason_category`` is a broad label the school chooses (e.g.
    "first aid", "feeling unwell"); ``guardian_summary`` is text
    written for guardians. There is deliberately no staff-notes or
    diagnosis field. Dates may be ``date`` objects or ISO strings
    and are normalised to ``date``.
    """

    visited_on: datetime.date
    reason_category: str = ""
    guardian_summary: str = ""
    follow_up_on: datetime.date | None = None

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "visited_on", _coerce_date(self.visited_on, "visited_on")
        )
        object.__setattr__(
            self, "reason_category", _clean_text(self.reason_category)
        )
        object.__setattr__(
            self, "guardian_summary", _clean_text(self.guardian_summary)
        )
        object.__setattr__(
            self, "follow_up_on",
            _optional_date(self.follow_up_on, "follow_up_on"),
        )


def _coerce_visit(item) -> ClinicVisitInfo:
    """ClinicVisitInfo, or a dict copied field-by-field.

    Only the guardian-safe fields are read from a dict; any other
    keys it carries (staff notes, diagnosis, internal flags) are
    dropped here and can never reach a guardian summary.
    """
    if isinstance(item, ClinicVisitInfo):
        return item
    if isinstance(item, Mapping):
        if "visited_on" not in item:
            raise ValueError("clinic visit dicts need visited_on")
        return ClinicVisitInfo(
            visited_on=item["visited_on"],
            reason_category=item.get("reason_category", ""),
            guardian_summary=item.get("guardian_summary", ""),
            follow_up_on=item.get("follow_up_on"),
        )
    raise TypeError(
        "visits must be ClinicVisitInfo items or dicts of their fields"
    )


def guardian_clinic_summary(visits) -> list[dict]:
    """Guardian-safe visit dicts, newest first.

    Each dict has exactly ``visited_on`` (ISO string),
    ``reason_category``, ``guardian_summary`` and ``follow_up_on``
    (ISO string or ``None``). Input may be
    :class:`ClinicVisitInfo` items or dicts; dicts may carry extra
    internal keys such as ``staff_notes`` or ``diagnosis`` -- they
    are dropped, never copied through.
    """
    coerced = [_coerce_visit(item) for item in visits or ()]
    # Stable sort: same-day visits keep their input order.
    coerced.sort(key=lambda visit: visit.visited_on, reverse=True)
    return [
        {
            "visited_on": visit.visited_on.isoformat(),
            "reason_category": visit.reason_category,
            "guardian_summary": visit.guardian_summary,
            "follow_up_on": (
                visit.follow_up_on.isoformat()
                if visit.follow_up_on is not None
                else None
            ),
        }
        for visit in coerced
    ]


def clinic_visit_counts(visits) -> dict:
    """Visit counts with denominators: total plus per-reason counts.

    Returns ``{"total": n, "by_reason": {category: count}}`` with
    categories in sorted order. A blank reason category counts
    under ``"(not recorded)"`` rather than being dropped, so the
    per-reason counts always add up to the total.
    """
    by_reason: dict[str, int] = {}
    total = 0
    for item in visits or ():
        visit = _coerce_visit(item)
        total += 1
        reason = visit.reason_category or "(not recorded)"
        by_reason[reason] = by_reason.get(reason, 0) + 1
    return {
        "total": total,
        "by_reason": {reason: by_reason[reason] for reason in sorted(by_reason)},
    }
