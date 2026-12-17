"""Exam timetable clash detection and printable timetables.

Added in 1.6.0. Pure, zero-dependency core: slots are plain values
supplied by the caller (a school, a Django view, a CSV import -- this
module invents no exams, venues or invigilators), clashes are computed
pairwise, and the HTML/PDF renderers print exactly the slots given.

Clash rules:

* Only slots on the same exam date can clash.
* Time ranges must genuinely overlap: a slot ending at 10:00 and
  another starting at 10:00 touch but do **not** clash.
* A ``class`` clash is the same class (compared case-insensitively,
  ignoring surrounding whitespace) sitting two overlapping exams.
* A ``venue`` / ``invigilator`` clash is the same non-empty venue /
  invigilator (same comparison) double-booked at overlapping times.
  Empty venue/invigilator values never clash -- "not assigned yet"
  is not a shared resource.
* One pair of slots can yield several clashes (e.g. same class *and*
  same venue); each kind is reported separately.

Output order is deterministic: pairs are visited in input order and,
within a pair, kinds are reported as class, venue, invigilator.

Branding is read defensively with ``getattr`` (or mapping keys), so a
:class:`~eduassess.branding.SchoolBranding`, a plain dict, or any
object with ``name`` / ``motto`` / ``primary_colour`` attributes all
work. The colour is only interpolated into CSS after it matches
``#RRGGBB``; anything else falls back to the default colour rather
than breaking out of the stylesheet. The PDF renderer reuses the
zero-dependency text writer in :mod:`eduassess.pdf_report` and, like
the other PDF renderers, never fetches a logo.
"""
from __future__ import annotations

import datetime
import html
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "ExamSlotInfo",
    "TimetableClash",
    "detect_clashes",
    "slot_end_time",
    "render_timetable_html",
    "render_timetable_pdf",
]

CLASH_KINDS = ("class", "venue", "invigilator")

_DEFAULT_COLOUR = "#1a5276"
_HEX_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")
_TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})(?::(\d{2}))?$")


def _clean_required(value: object, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a non-empty string")
    return value.strip()


def _clean_optional(value: object, label: str) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    return value.strip()


def _parse_exam_date(value: object) -> datetime.date:
    """Normalise a ``date``/``datetime``/ISO string to a ``date``."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError(
        "exam_date must be a datetime.date or an ISO date string "
        f"(YYYY-MM-DD), got {value!r}"
    )


def _parse_start_time(value: object) -> tuple[str, int]:
    """Return ``("HH:MM", minutes_since_midnight)`` or raise.

    Accepts ``"HH:MM"`` (a single-digit hour is normalised) and,
    defensively, ``"HH:MM:SS"`` / ``datetime.time`` values as produced
    by ``str()`` on time fields; seconds, when present, are dropped
    only after being range-checked, so ``"09:00:00"`` means 09:00.
    """
    if isinstance(value, datetime.time):
        hour, minute = value.hour, value.minute
    elif isinstance(value, str):
        match = _TIME_RE.match(value.strip())
        if match is None:
            raise ValueError(
                f'start_time must be "HH:MM" (24-hour), got {value!r}'
            )
        hour, minute = int(match.group(1)), int(match.group(2))
        seconds = int(match.group(3)) if match.group(3) else 0
        if seconds > 59:
            raise ValueError(
                f'start_time must be "HH:MM" (24-hour), got {value!r}'
            )
    else:
        raise ValueError(
            f'start_time must be "HH:MM" (24-hour), got {value!r}'
        )
    if hour > 23 or minute > 59:
        raise ValueError(
            f'start_time must be "HH:MM" (24-hour), got {value!r}'
        )
    return f"{hour:02d}:{minute:02d}", hour * 60 + minute


def _format_minutes(total_minutes: int) -> str:
    """``"HH:MM"`` for minutes since midnight; hours may exceed 23.

    An exam running past midnight keeps counting up (``"24:30"``)
    instead of wrapping to ``"00:30"``, so the printed end time can
    never be mistaken for an early-morning start on the same date.
    """
    hours, minutes = divmod(total_minutes, 60)
    return f"{hours:02d}:{minutes:02d}"


@dataclass(frozen=True)
class ExamSlotInfo:
    """One scheduled exam sitting.

    Required fields come first so ``id`` can default to ``None``;
    pass ``id`` (any hashable, e.g. a database primary key) when the
    caller wants clashes to name the records involved. ``exam_date``
    accepts a ``datetime.date`` or an ISO ``YYYY-MM-DD`` string and is
    normalised to a ``date``; ``start_time`` is ``"HH:MM"`` 24-hour
    and is normalised to zero-padded form. Invalid values raise
    ``ValueError`` on construction.
    """

    class_name: str
    subject: str
    exam_date: datetime.date | str
    start_time: str
    duration_minutes: int
    id: Any = None
    venue: str = ""
    invigilator: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "class_name", _clean_required(self.class_name, "class_name")
        )
        object.__setattr__(
            self, "subject", _clean_required(self.subject, "subject")
        )
        object.__setattr__(self, "exam_date", _parse_exam_date(self.exam_date))
        start_text, _ = _parse_start_time(self.start_time)
        object.__setattr__(self, "start_time", start_text)
        if (
            isinstance(self.duration_minutes, bool)
            or not isinstance(self.duration_minutes, int)
            or self.duration_minutes <= 0
        ):
            raise ValueError("duration_minutes must be a positive integer")
        try:
            hash(self.id)
        except TypeError:
            raise ValueError("id must be hashable") from None
        object.__setattr__(self, "venue", _clean_optional(self.venue, "venue"))
        object.__setattr__(
            self, "invigilator",
            _clean_optional(self.invigilator, "invigilator"),
        )

    @property
    def start_minutes(self) -> int:
        """Minutes since midnight at which the exam starts."""
        _, minutes = _parse_start_time(self.start_time)
        return minutes

    @property
    def end_minutes(self) -> int:
        """Minutes since midnight at which the exam ends (may be
        >= 1440 for an exam running past midnight)."""
        return self.start_minutes + self.duration_minutes


@dataclass(frozen=True)
class TimetableClash:
    """One clash between two slots.

    ``kind`` is ``"class"``, ``"venue"`` or ``"invigilator"``;
    ``first_id`` / ``second_id`` are the ``id`` values of the two
    slots in input order (``None`` when the caller gave no ids);
    ``message`` is a human-readable explanation naming both subjects
    and their times.
    """

    kind: str
    first_id: Any
    second_id: Any
    message: str

    def __post_init__(self) -> None:
        if self.kind not in CLASH_KINDS:
            raise ValueError(f"kind must be one of {CLASH_KINDS}")


def slot_end_time(slot: ExamSlotInfo) -> str:
    """End time of ``slot`` as ``"HH:MM"``.

    Hours are not capped at 23 and never wrap: a 23:30 exam lasting
    60 minutes ends at ``"24:30"``. See :func:`_format_minutes`.
    """
    return _format_minutes(slot.end_minutes)


def _same_resource(first: str, second: str) -> bool:
    """Case/whitespace-insensitive equality for a non-empty resource."""
    return bool(first) and first.casefold() == second.casefold()


def _describe(slot: ExamSlotInfo) -> str:
    return (
        f"{slot.subject} ({slot.start_time}-{slot_end_time(slot)})"
    )


def detect_clashes(slots: Iterable[ExamSlotInfo]) -> list[TimetableClash]:
    """Return every class/venue/invigilator clash among ``slots``.

    Pairwise over slots sharing an exam date whose time ranges
    overlap (touching end-to-start is not an overlap). A pair can
    produce up to three clashes, one per kind, always in class,
    venue, invigilator order; pairs follow input order, so the
    result is deterministic for a given input sequence.
    """
    slot_list = list(slots)
    clashes: list[TimetableClash] = []
    for index, first in enumerate(slot_list):
        for second in slot_list[index + 1:]:
            if first.exam_date != second.exam_date:
                continue
            if not (
                first.start_minutes < second.end_minutes
                and second.start_minutes < first.end_minutes
            ):
                continue
            date_text = first.exam_date.isoformat()
            pair = f"{_describe(first)} and {_describe(second)}"
            if _same_resource(first.class_name, second.class_name):
                clashes.append(TimetableClash(
                    kind="class",
                    first_id=first.id,
                    second_id=second.id,
                    message=(
                        f"Class clash: {first.class_name} has {pair} "
                        f"overlapping on {date_text}."
                    ),
                ))
            if _same_resource(first.venue, second.venue):
                clashes.append(TimetableClash(
                    kind="venue",
                    first_id=first.id,
                    second_id=second.id,
                    message=(
                        f"Venue clash: {first.venue} is double-booked "
                        f"for {pair} on {date_text}."
                    ),
                ))
            if _same_resource(first.invigilator, second.invigilator):
                clashes.append(TimetableClash(
                    kind="invigilator",
                    first_id=first.id,
                    second_id=second.id,
                    message=(
                        f"Invigilator clash: {first.invigilator} is "
                        f"assigned to {pair} on {date_text}."
                    ),
                ))
    return clashes


def _branding_fields(branding: Any) -> tuple[str, str, str]:
    """``(name, motto, colour)`` read defensively from ``branding``.

    Accepts ``None``, a mapping, or any object with ``name`` /
    ``motto`` / ``primary_colour`` attributes (a
    :class:`~eduassess.branding.SchoolBranding` included). Missing or
    non-string fields read as empty; a colour that is not ``#RRGGBB``
    falls back to the default instead of reaching the CSS.
    """
    if branding is None:
        return "", "", _DEFAULT_COLOUR

    def read(*keys: str) -> str:
        for key in keys:
            value = (
                branding.get(key) if isinstance(branding, Mapping)
                else getattr(branding, key, None)
            )
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    colour = read("primary_colour", "primary_color", "colour", "color")
    if not _HEX_COLOUR.match(colour):
        colour = _DEFAULT_COLOUR
    return read("name"), read("motto"), colour.lower()


def _sorted_slots(slots: Iterable[ExamSlotInfo]) -> list[ExamSlotInfo]:
    return sorted(
        slots,
        key=lambda s: (
            s.exam_date, s.start_minutes, s.subject.casefold(),
            s.class_name.casefold(),
        ),
    )


def _duration_text(minutes: int) -> str:
    return f"{minutes} min"


def render_timetable_html(
    slots: Iterable[ExamSlotInfo],
    class_name: str = "",
    branding: Any = None,
) -> str:
    """Printable exam timetable as a standalone HTML document.

    Slots are sorted by date then start time. ``class_name`` (when
    given) subtitles the timetable -- the caller is expected to pass
    that class's slots. ``branding`` supplies the school name, motto
    and primary colour (see :func:`_branding_fields`); without it the
    heading is a plain "Exam Timetable". Every interpolated value is
    HTML-escaped, and an empty slot list renders an explicit empty
    state instead of a bare table.
    """
    ordered = _sorted_slots(slots)
    school_name, motto, colour = _branding_fields(branding)
    class_text = class_name.strip() if isinstance(class_name, str) else ""
    title = "Exam Timetable" + (f" - {class_text}" if class_text else "")

    header_parts = []
    if school_name:
        header_parts.append(
            f'<h1 style="color:{colour}">{html.escape(school_name)}</h1>'
        )
        if motto:
            header_parts.append(
                f'<p class="school-motto"><em>{html.escape(motto)}</em></p>'
            )
        header_parts.append("<h2>Exam Timetable</h2>")
    else:
        header_parts.append("<h1>Exam Timetable</h1>")
    if class_text:
        header_parts.append(
            f'<p class="timetable-class">{html.escape(class_text)}</p>'
        )

    if ordered:
        rows = "".join(
            "<tr>"
            f"<td>{slot.exam_date.isoformat()}</td>"
            f"<td>{html.escape(slot.subject)}</td>"
            f"<td>{slot.start_time}</td>"
            f"<td>{slot_end_time(slot)}</td>"
            f"<td>{_duration_text(slot.duration_minutes)}</td>"
            f"<td>{html.escape(slot.venue)}</td>"
            f"<td>{html.escape(slot.invigilator)}</td>"
            "</tr>"
            for slot in ordered
        )
        body = (
            "<table><thead><tr>"
            '<th scope="col">Date</th><th scope="col">Subject</th>'
            '<th scope="col">Start</th><th scope="col">End</th>'
            '<th scope="col">Duration</th><th scope="col">Venue</th>'
            '<th scope="col">Invigilator</th>'
            f"</tr></thead><tbody>{rows}</tbody></table>"
        )
    else:
        body = '<p class="empty-state">No exams scheduled.</p>'

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>body{{font-family:sans-serif;margin:2rem}}
h1{{margin:.2rem 0}}h2{{margin:.2rem 0;color:{colour}}}
.school-motto{{margin:.2rem 0}}.timetable-class{{font-weight:bold}}
table{{border-collapse:collapse;width:100%}}
td,th{{border:1px solid #999;padding:.4rem .8rem;text-align:left}}
th{{background:{colour};color:#ffffff}}
thead{{display:table-header-group}}
tr{{page-break-inside:avoid}}
@media print{{body{{margin:1rem}}}}
@page{{size:A4;margin:12mm}}</style></head>
<body>{''.join(header_parts)}
{body}
</body></html>"""


def render_timetable_pdf(
    slots: Iterable[ExamSlotInfo],
    class_name: str = "",
    branding: Any = None,
) -> bytes:
    """Exam timetable as PDF bytes (starts with ``b"%PDF"``).

    Same ordering and branding rules as
    :func:`render_timetable_html`, rendered through the shared
    zero-dependency PDF text writer (Helvetica, latin-1 with ``?``
    replacement, deterministic bytes, no logo fetched).
    """
    from .pdf_report import render_text_pdf

    ordered = _sorted_slots(slots)
    school_name, motto, _colour = _branding_fields(branding)
    class_text = class_name.strip() if isinstance(class_name, str) else ""

    lines: list[tuple[str, int, bool]] = []
    if school_name:
        lines.append((school_name, 18, True))
        if motto:
            lines.append((motto, 11, False))
    lines.append(("Exam Timetable", 15, True))
    if class_text:
        lines.append((class_text, 12, True))
    lines.append(("", 11, False))
    if not ordered:
        lines.append(("No exams scheduled.", 11, False))
        return render_text_pdf(lines)
    lines.append((
        "Date | Subject | Start | End | Duration | Venue | Invigilator",
        11, True,
    ))
    for slot in ordered:
        lines.append((
            f"{slot.exam_date.isoformat()} | {slot.subject} | "
            f"{slot.start_time} | {slot_end_time(slot)} | "
            f"{_duration_text(slot.duration_minutes)} | "
            f"{slot.venue or '-'} | {slot.invigilator or '-'}",
            11, False,
        ))
    return render_text_pdf(lines)
