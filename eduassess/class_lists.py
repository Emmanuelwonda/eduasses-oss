"""Printable class lists: register list, blank score sheet, seating.

Added in 1.5.0. Pure, zero-dependency; HTML and PDF (via the
zero-dependency PDF writer) renderers with school branding applied
the same way as transcripts and certificates.

Kinds:

* ``register`` -- numbered list with a blank attendance-mark column
  per student (for a paper register);
* ``score_sheet`` -- blank score grid: one row per student, blank
  columns for the configured CA components (or a single CA column
  when none are configured) plus exam and total;
* ``seating`` -- seat numbers in alphabetical order, or shuffled
  deterministically with ``order="random"`` and a ``seed``: the same
  seed and class always produce the same seating plan, so a printed
  plan can be reproduced exactly. The seed used is printed on the
  list.

Ordering is alphabetical by name (then student ID) unless random
seating is requested; the shuffle starts from the alphabetical list,
so the result does not depend on the caller's input order.
"""
from __future__ import annotations

import html
import random
from collections.abc import Iterable
from dataclasses import dataclass

from .branding import (
    SchoolBranding, branding_style_html, coerce_branding,
    school_header_html,
)

CLASS_LIST_KINDS = ("register", "score_sheet", "seating")
CLASS_LIST_ORDERS = ("alphabetical", "random")

_KIND_TITLES = {
    "register": "Class register list",
    "score_sheet": "Blank score sheet",
    "seating": "Seating list",
}


@dataclass(frozen=True)
class ClassListStudent:
    student_id: str
    name: str

    def __post_init__(self) -> None:
        if not str(self.student_id or "").strip():
            raise ValueError("student_id is required")
        if not str(self.name or "").strip():
            raise ValueError("name is required")


def order_class_list(
    students: Iterable[ClassListStudent],
    order: str = "alphabetical",
    seed: int | str | None = None,
) -> list[ClassListStudent]:
    """Order students alphabetically, or shuffled by ``seed``.

    Random order requires an explicit seed (an int or string) so a
    seating plan is always reproducible; there is no unseeded shuffle
    that a teacher could not recreate.
    """
    if order not in CLASS_LIST_ORDERS:
        raise ValueError(
            f"order must be one of {CLASS_LIST_ORDERS}, got {order!r}"
        )
    ordered = sorted(
        students, key=lambda s: (s.name.casefold(), s.student_id)
    )
    if order == "random":
        if seed is None or (isinstance(seed, str) and not seed.strip()):
            raise ValueError(
                "random order needs a seed so the list is reproducible"
            )
        random.Random(seed).shuffle(ordered)
    return ordered


def _prepare(kind, students, order, seed, score_columns):
    if kind not in CLASS_LIST_KINDS:
        raise ValueError(
            f"kind must be one of {CLASS_LIST_KINDS}, got {kind!r}"
        )
    if order == "random" and kind != "seating":
        raise ValueError("random order is only for the seating list")
    columns = []
    if kind == "register":
        columns = ["Mark"]
    elif kind == "score_sheet":
        columns = [str(c).strip() for c in (score_columns or ())]
        if any(not c for c in columns):
            raise ValueError("score column names must not be empty")
        if not columns:
            columns = ["CA", "Exam", "Total"]
    return order_class_list(students, order=order, seed=seed), columns


def _subtitle(class_name, term, session, subject, kind, order, seed):
    parts = [p for p in (class_name, subject) if p]
    period = " ".join(p for p in (session, term) if p)
    if period:
        parts.append(period)
    if kind == "seating":
        parts.append(
            f"random order, seed {seed}" if order == "random"
            else "alphabetical order"
        )
    return " · ".join(parts)


def render_class_list_html(
    kind: str,
    students: Iterable[ClassListStudent],
    class_name: str = "",
    term: str = "",
    session: str = "",
    subject: str = "",
    order: str = "alphabetical",
    seed: int | str | None = None,
    score_columns: Iterable[str] | None = None,
    school_name: str = "School",
    branding: SchoolBranding | dict | None = None,
) -> str:
    """Printable HTML class list with branding applied."""
    branding = coerce_branding(branding)
    ordered, columns = _prepare(kind, students, order, seed, score_columns)
    title = _KIND_TITLES[kind]
    subtitle = _subtitle(
        class_name, term, session, subject, kind, order, seed
    )
    number_heading = "Seat" if kind == "seating" else "No."
    header_cells = "".join(
        f"<th>{html.escape(c)}</th>" for c in columns
    )
    rows = []
    for index, student in enumerate(ordered, start=1):
        blank_cells = "".join("<td></td>" for _ in columns)
        rows.append(
            f"<tr><td>{index}</td>"
            f"<td>{html.escape(student.name)}</td>"
            f"<td>{html.escape(student.student_id)}</td>"
            f"{blank_cells}</tr>"
        )
    if not rows:
        colspan = 3 + len(columns)
        rows.append(
            f'<tr><td colspan="{colspan}">No students in this class.'
            "</td></tr>"
        )
    subtitle_html = (
        f"<p>{html.escape(subtitle)}</p>" if subtitle else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{html.escape(title)} - {html.escape(class_name or school_name)}</title>
<style>body{{font-family:sans-serif;margin:2rem}}table{{border-collapse:collapse;width:100%}}
td,th{{border:1px solid #999;padding:.4rem .8rem;text-align:left}}
@media print{{body{{margin:1rem}}}}{branding_style_html(branding)}</style></head>
<body>{school_header_html(branding, school_name)}
<h2>{html.escape(title)}</h2>
{subtitle_html}<p>{len(ordered)} student(s)</p>
<table><tr><th>{number_heading}</th><th>Name</th><th>ID</th>{header_cells}</tr>
{''.join(rows)}
</table>
</body></html>"""


def render_class_list_pdf(
    kind: str,
    students: Iterable[ClassListStudent],
    class_name: str = "",
    term: str = "",
    session: str = "",
    subject: str = "",
    order: str = "alphabetical",
    seed: int | str | None = None,
    score_columns: Iterable[str] | None = None,
    school_name: str = "School",
    branding: SchoolBranding | dict | None = None,
) -> bytes:
    """PDF class list via the zero-dependency PDF writer.

    Branding prints the school name/motto/address header lines (the
    logo URL is ignored -- no image is fetched), as transcripts do.
    Blank columns are drawn as ruled blanks for handwriting.
    """
    from .pdf_report import render_text_pdf

    branding = coerce_branding(branding)
    ordered, columns = _prepare(kind, students, order, seed, score_columns)
    title = _KIND_TITLES[kind]
    subtitle = _subtitle(
        class_name, term, session, subject, kind, order, seed
    )
    header_name = (
        (branding.name if branding is not None else "") or school_name
    )
    lines: list[tuple[str, int, bool]] = [(header_name, 18, True)]
    if branding is not None:
        if branding.motto:
            lines.append((branding.motto, 11, False))
        if branding.address:
            lines.append((branding.address, 10, False))
    lines.append((title, 13, True))
    if subtitle:
        lines.append((subtitle, 11, False))
    lines.append((f"{len(ordered)} student(s)", 11, False))
    lines.append(("", 11, False))
    number_heading = "Seat" if kind == "seating" else "No."
    heading = f"{number_heading}  Name (ID)"
    if columns:
        heading += "  |  " + "  |  ".join(columns)
    lines.append((heading, 11, True))
    blanks = "  |  ".join("____" for _ in columns)
    for index, student in enumerate(ordered, start=1):
        line = f"{index}. {student.name} ({student.student_id})"
        if blanks:
            line += f"  |  {blanks}"
        lines.append((line, 11, False))
    if not ordered:
        lines.append(("No students in this class.", 11, False))
    return render_text_pdf(lines)
