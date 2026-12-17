"""Zero-dependency PDF report-card rendering.

A minimal, deterministic PDF 1.4 writer (standard Helvetica Type 1 fonts,
uncompressed content streams, no timestamps or document IDs, so identical
input produces identical bytes). It exists so schools can print/save a
report card without installing a PDF library.

Teacher gate: identical to the HTML report card. The comment must arrive
via a :class:`~eduassess.ai.CommentWorkflow`; rendering calls
``require_approved_text()``, which raises ``RuntimeError`` unless a teacher
has approved the text. A plain string comment is rejected outright --
unapproved text must never be printed.

CA/exam columns: ``StudentResult`` carries only the weighted total and
grade, so raw CA/exam marks are shown only when the caller also passes the
original ``SubjectScore`` sequence via ``scores=``. Without it those cells
show ``-``; marks are never invented.

Text encoding: Helvetica with WinAnsiEncoding; strings are encoded as
latin-1 with ``?`` replacement for characters outside that range (for
example the naira sign or emoji), rather than failing.
"""
from __future__ import annotations

import textwrap
from collections.abc import Sequence

from .ai import CommentWorkflow
from .gradebook import StudentResult
from .domains import DOMAINS, ReportCardExtras
from .models import SubjectScore

_PAGE_W, _PAGE_H = 595, 842  # A4 in points
_LEFT, _RIGHT = 48, 547
_TOP, _BOTTOM = 794, 56
_COL_X = {"subject": 48, "ca": 330, "exam": 395, "total": 460, "grade": 520}
_SUBJECT_MAX_CHARS = 44
_COMMENT_WRAP = 88


def _clean(text: object) -> str:
    """Single-line, control-character-free text."""
    return "".join(ch if ch >= " " else " " for ch in str(text)).strip()


def _escape(text: str) -> str:
    """Escape a PDF literal string: backslash and parentheses."""
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _fmt(value: float) -> str:
    if float(value) == int(value):
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _truncate(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 3].rstrip() + "..."


def _text_op(x: int, y: int, text: str, size: int = 11, bold: bool = False) -> str:
    font = "F2" if bold else "F1"
    return f"BT /{font} {size} Tf 1 0 0 1 {x} {y} Tm ({_escape(_clean(text))}) Tj ET"


def _rule_op(y: int) -> str:
    return f"0.5 w {_LEFT} {y} m {_RIGHT} {y} l S"


class _Layout:
    """Flow text/rows down A4 pages, starting a new page when full."""

    def __init__(self) -> None:
        self.pages: list[list[str]] = [[]]
        self.y = _TOP
        self.in_table = False

    @property
    def ops(self) -> list[str]:
        return self.pages[-1]

    def new_page(self) -> None:
        self.pages.append([])
        self.y = _TOP
        if self.in_table:
            self.table_header()

    def ensure(self, needed: int) -> None:
        if self.y - needed < _BOTTOM:
            self.new_page()

    def line(self, text: str, size: int = 11, bold: bool = False,
             x: int = _LEFT, dy: int = 16) -> None:
        self.ensure(dy)
        self.ops.append(_text_op(x, self.y, text, size, bold))
        self.y -= dy

    def rule(self, dy: int = 10) -> None:
        self.ensure(dy)
        self.ops.append(_rule_op(self.y))
        self.y -= dy

    def gap(self, dy: int) -> None:
        self.y -= dy

    def table_header(self) -> None:
        for key, label in (("subject", "Subject"), ("ca", "CA"),
                           ("exam", "Exam"), ("total", "Total"),
                           ("grade", "Grade")):
            self.ops.append(_text_op(_COL_X[key], self.y, label, 11, bold=True))
        self.y -= 6
        self.ops.append(_rule_op(self.y))
        self.y -= 16

    def table_row(self, cells: dict[str, str]) -> None:
        self.ensure(18)
        for key, value in cells.items():
            self.ops.append(_text_op(_COL_X[key], self.y, value, 11))
        self.y -= 18


def _assemble(pages: list[list[str]]) -> bytes:
    """Serialise page content streams into a complete PDF document."""
    for index, ops in enumerate(pages, start=1):
        ops.append(_text_op(280, 36, f"Page {index}", 9))

    page_nums = [5 + 2 * i for i in range(len(pages))]
    kids = " ".join(f"{n} 0 R" for n in page_nums)
    objects: list[bytes] = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>".encode("latin-1"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
        b"/Encoding /WinAnsiEncoding >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold "
        b"/Encoding /WinAnsiEncoding >>",
    ]
    for i, ops in enumerate(pages):
        content_num = page_nums[i] + 1
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {_PAGE_W} {_PAGE_H}] "
            f"/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> "
            f"/Contents {content_num} 0 R >>".encode("latin-1")
        )
        stream = "\n".join(ops).encode("latin-1", "replace")
        objects.append(
            b"<< /Length " + str(len(stream)).encode("latin-1") + b" >>\nstream\n"
            + stream + b"\nendstream"
        )

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode("latin-1") + body + b"\nendobj\n"

    xref_at = len(out)
    out += f"xref\n0 {len(objects) + 1}\n".encode("latin-1")
    out += b"0000000000 65535 f \n"
    for offset in offsets:
        out += f"{offset:010d} 00000 n \n".encode("latin-1")
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref_at}\n%%EOF\n"
    ).encode("latin-1")
    return bytes(out)


def render_report_card_pdf(
    result: StudentResult,
    comment: CommentWorkflow | None = None,
    *,
    school_name: str = "School",
    term: str = "",
    workflow: CommentWorkflow | None = None,
    scores: Sequence[SubjectScore] | None = None,
    extras: ReportCardExtras | None = None,
) -> bytes:
    """Render one student's report card as PDF bytes.

    ``comment`` (alias ``workflow=``, as in the HTML renderer) is the
    teacher-approval workflow; rendering raises ``RuntimeError`` via
    ``require_approved_text()`` if the comment is not teacher-approved,
    and ``TypeError`` if a bare string is passed instead of a workflow.
    Pass ``scores`` (the student's original ``SubjectScore`` list) to fill
    the CA/exam columns; otherwise those cells show ``-``. Pass
    ``extras`` (attendance, domain ratings, remarks, promotion) to
    include those sections; absent sections are omitted cleanly.
    """
    if comment is not None and workflow is not None:
        raise ValueError("pass the comment workflow once, not as both "
                         "comment and workflow")
    gate = workflow if workflow is not None else comment
    comment_text: str | None = None
    if gate is not None:
        if isinstance(gate, str) or not isinstance(gate, CommentWorkflow):
            raise TypeError(
                "comment must be a CommentWorkflow so teacher approval can "
                "be verified; plain text cannot be printed"
            )
        # Same gate as the HTML report: raises unless teacher-approved.
        comment_text = gate.require_approved_text()

    raw = {s.subject: s for s in scores} if scores else {}

    doc = _Layout()
    doc.line(_truncate(_clean(school_name) or "School", 60), size=18, bold=True, dy=26)
    heading = "Report Card" + (f" - {_clean(term)}" if _clean(term) else "")
    doc.line(heading, size=13, bold=True, dy=22)
    doc.line(f"{_clean(result.name)} ({_clean(result.student_id)})",
             size=12, bold=True, dy=18)
    position = str(result.position) if result.position else "-"
    doc.line(f"Class: {_clean(result.class_name) or '-'}    "
             f"Average: {_fmt(result.average)}    Position: {position}", dy=14)
    doc.rule(dy=18)

    doc.in_table = True
    doc.table_header()
    if result.subjects:
        for subject in result.subjects:
            mark = raw.get(subject.subject)
            doc.table_row({
                "subject": _truncate(_clean(subject.subject), _SUBJECT_MAX_CHARS),
                "ca": f"{_fmt(mark.ca_score)}/{_fmt(mark.ca_max)}" if mark else "-",
                "exam": f"{_fmt(mark.exam_score)}/{_fmt(mark.exam_max)}" if mark else "-",
                "total": _fmt(subject.total),
                "grade": _clean(subject.grade),
            })
    else:
        doc.table_row({"subject": "(No subjects recorded)"})
    doc.in_table = False
    doc.rule(dy=18)

    doc.line(f"Average: {_fmt(result.average)}    Position: {position}",
             bold=True, dy=20)

    if comment_text is not None:
        doc.line("Teacher's comment", size=12, bold=True, dy=18)
        _wrapped_lines(doc, comment_text)
        doc.gap(6)

    if extras is not None and not extras.is_empty:
        _extras_pdf(doc, extras)

    return _assemble(doc.pages)


def _wrapped_lines(doc: _Layout, text: str) -> None:
    for paragraph in text.splitlines() or [""]:
        wrapped = textwrap.wrap(
            paragraph, width=_COMMENT_WRAP,
            break_long_words=True, break_on_hyphens=False,
        )
        if not wrapped:
            doc.gap(8)
        for wrapped_line in wrapped:
            doc.line(wrapped_line, dy=15)


def _extras_pdf(doc: _Layout, extras: ReportCardExtras) -> None:
    """Attendance/domains/remarks/promotion sections for the PDF."""
    if extras.attendance is not None:
        a = extras.attendance
        doc.line("Attendance", size=12, bold=True, dy=18)
        doc.line(
            f"Present: {a.days_present}    Absent: {a.days_absent}    "
            f"Total school days: {a.total_days}    "
            f"Attendance: {_fmt(a.percentage)}%",
            dy=18,
        )
    for domain in DOMAINS:
        ratings = extras.ratings_for(domain)
        if not ratings:
            continue
        doc.line(f"{domain.capitalize()} domain", size=12, bold=True, dy=18)
        for rating in ratings:
            doc.line(f"{rating.trait}: {rating.rating} / 5", dy=15)
        doc.gap(6)
    for remark in extras.remarks:
        doc.line(remark.label, size=12, bold=True, dy=18)
        _wrapped_lines(doc, remark.text)
        doc.line(f"- {remark.author}", dy=18)
    if extras.promotion is not None:
        doc.line(extras.promotion.label, size=12, bold=True, dy=18)
        for reason in extras.promotion.reasons:
            _wrapped_lines(doc, f"- {reason}")


def render_text_pdf(lines) -> bytes:
    """Render ``(text, size, bold)`` lines as a simple PDF document.

    Used by the transcript renderer; long lines are wrapped. Empty
    text produces a blank line. Deterministic, like the report card.
    """
    doc = _Layout()
    for text, size, bold in lines:
        text = _clean(text)
        if not text:
            doc.gap(8)
            continue
        width = max(40, int(5200 / max(size, 1)))
        for wrapped in textwrap.wrap(
            text, width=width, break_long_words=True,
            break_on_hyphens=False,
        ) or [text]:
            doc.line(wrapped, size=size, bold=bold, dy=size + 5)
    return _assemble(doc.pages)
