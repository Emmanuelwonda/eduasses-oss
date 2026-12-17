"""Cumulative transcript across terms/sessions.

A transcript collects one student's term results (from the core
gradebook) into a single record: per-term subject totals/grades,
term averages, and a cumulative average weighted by the number of
subjects taken each term. Renderers produce HTML, PDF (via the
zero-dependency PDF writer) and CSV.

Only recorded scores appear. A term with no subjects is shown as
having no recorded scores and contributes nothing to the cumulative
average -- it is never treated as zeros.

Added in 1.5.0: when subject credit units are supplied to
:func:`build_transcript`, each entry also carries its semester GPA
and the transcript a CGPA (see :mod:`eduassess.gpa`). With no units
the GPA fields are ``None`` and every renderer/dict/CSV shape is
exactly as before.
"""
from __future__ import annotations

import csv
import html
import io
from collections.abc import Sequence
from dataclasses import dataclass

from .branding import (
    DEFAULT_LAYOUT, ReportLayout, SchoolBranding, branding_style_html,
    coerce_branding, coerce_layout, school_header_html,
)
from .gradebook import StudentResult
from .security import escape_csv_cell


@dataclass(frozen=True)
class TranscriptEntry:
    session: str
    term: str
    class_name: str
    subjects: tuple  # tuple[SubjectResult, ...]
    average: float | None  # None when no subjects were recorded
    position: int | None = None
    # Added in 1.5.0 (tertiary GPA mode): semester GPA and its
    # denominator, present only when credit units were supplied.
    gpa: float | None = None
    credit_units: float | None = None
    quality_points: float | None = None

    def to_dict(self) -> dict:
        data = {
            "session": self.session,
            "term": self.term,
            "class_name": self.class_name,
            "subjects": [
                {"subject": s.subject, "total": s.total, "grade": s.grade}
                for s in self.subjects
            ],
            "average": self.average,
            "position": self.position,
        }
        if self.gpa is not None:
            data["gpa"] = self.gpa
            data["credit_units"] = self.credit_units
            data["quality_points"] = round(self.quality_points, 4)
        return data


@dataclass(frozen=True)
class Transcript:
    student_id: str
    name: str
    entries: tuple[TranscriptEntry, ...]
    cumulative_average: float | None  # None when nothing recorded at all
    # Added in 1.5.0: CGPA across every entry, present only when
    # credit units were supplied (see eduassess.gpa).
    cgpa: float | None = None
    total_credit_units: float | None = None

    def to_dict(self) -> dict:
        data = {
            "student_id": self.student_id,
            "name": self.name,
            "entries": [e.to_dict() for e in self.entries],
            "cumulative_average": self.cumulative_average,
        }
        if self.cgpa is not None:
            data["cgpa"] = self.cgpa
            data["total_credit_units"] = self.total_credit_units
        return data


def build_transcript(
    results: Sequence[StudentResult],
    credit_units=None,
    grade_point_scale=None,
) -> Transcript:
    """Build a transcript from one student's term results.

    All results must belong to the same student. Entries are ordered
    by (session, term) label; schools using sortable labels (for
    example session "2026/2027", term "Term 1") get chronological
    order. The cumulative average weights each term by its subject
    count, so a term with more subjects counts proportionally more.

    Added in 1.5.0: ``credit_units`` optionally maps subject name ->
    credit units (``None``/missing = the subject carries no units and
    stays out of GPA denominators). When at least one recorded
    subject has units, entries carry a semester GPA and the
    transcript a CGPA under ``grade_point_scale`` (default: the
    labelled example 5.0 scale in :mod:`eduassess.gpa`).
    """
    results = list(results)
    if not results:
        raise ValueError("a transcript needs at least one term result")
    student_ids = {r.student_id for r in results}
    if len(student_ids) != 1:
        raise ValueError(
            f"transcript results must be for one student, got {sorted(student_ids)}"
        )
    seen_periods: set[tuple[str, str]] = set()
    for r in results:
        period = (r.session, r.term)
        if period in seen_periods:
            raise ValueError(
                f"duplicate term result for session {r.session!r} term {r.term!r}"
            )
        seen_periods.add(period)

    ordered = sorted(results, key=lambda r: (r.session, r.term))
    # 1.5.0 GPA section: computed only when credit units are given.
    gpa_by_period = {}
    cgpa = None
    total_units = None
    if credit_units:
        from .gpa import (
            EXAMPLE_GRADE_POINT_SCALE, CourseResult, cumulative_gpa,
            semester_gpa,
        )

        scale = grade_point_scale or EXAMPLE_GRADE_POINT_SCALE

        def courses_for(result):
            return [
                CourseResult(
                    subject=s.subject,
                    total=s.total,
                    credit_units=credit_units.get(s.subject),
                )
                for s in result.subjects
            ]

        for r in ordered:
            gpa_by_period[(r.session, r.term)] = semester_gpa(
                courses_for(r), scale
            )
        cumulative_result = cumulative_gpa(
            [courses_for(r) for r in ordered], scale
        )
        if cumulative_result.gpa is not None:
            cgpa = cumulative_result.gpa
            total_units = cumulative_result.total_credit_units
    entries = []
    for r in ordered:
        semester = gpa_by_period.get((r.session, r.term))
        entries.append(TranscriptEntry(
            session=r.session,
            term=r.term,
            class_name=r.class_name,
            subjects=r.subjects,
            average=r.average if r.subjects else None,
            position=r.position,
            gpa=semester.gpa if semester else None,
            credit_units=(
                semester.total_credit_units
                if semester and semester.gpa is not None else None
            ),
            quality_points=(
                semester.quality_points
                if semester and semester.gpa is not None else None
            ),
        ))
    total_marks = sum(s.total for r in ordered for s in r.subjects)
    subject_count = sum(len(r.subjects) for r in ordered)
    cumulative = round(total_marks / subject_count, 2) if subject_count else None
    return Transcript(
        student_id=ordered[0].student_id,
        name=ordered[-1].name,
        entries=tuple(entries),
        cumulative_average=cumulative,
        cgpa=cgpa,
        total_credit_units=total_units,
    )


def export_transcript_csv(transcript: Transcript) -> str:
    """One row per term-subject, plus term/cumulative average columns."""
    out = io.StringIO()
    writer = csv.writer(out)
    # 1.5.0: GPA columns appear only when the transcript has a CGPA,
    # keeping the historical CSV shape otherwise.
    with_gpa = transcript.cgpa is not None
    header = [
        "student_id", "name", "session", "term", "class_name",
        "subject", "total", "grade", "term_average", "position",
        "cumulative_average",
    ]
    if with_gpa:
        header += ["term_gpa", "term_credit_units", "cgpa",
                   "total_credit_units"]
    writer.writerow(header)
    for entry in transcript.entries:
        gpa_cells = []
        if with_gpa:
            gpa_cells = [
                entry.gpa if entry.gpa is not None else "",
                entry.credit_units
                if entry.credit_units is not None else "",
                transcript.cgpa,
                transcript.total_credit_units,
            ]
        if not entry.subjects:
            writer.writerow([
                escape_csv_cell(transcript.student_id),
                escape_csv_cell(transcript.name),
                escape_csv_cell(entry.session),
                escape_csv_cell(entry.term),
                escape_csv_cell(entry.class_name), "", "", "",
                "", entry.position if entry.position is not None else "",
                transcript.cumulative_average
                if transcript.cumulative_average is not None else "",
            ] + gpa_cells)
            continue
        for s in entry.subjects:
            writer.writerow([
                escape_csv_cell(transcript.student_id),
                escape_csv_cell(transcript.name),
                escape_csv_cell(entry.session),
                escape_csv_cell(entry.term),
                escape_csv_cell(entry.class_name),
                escape_csv_cell(s.subject), s.total,
                escape_csv_cell(s.grade),
                entry.average,
                entry.position if entry.position is not None else "",
                transcript.cumulative_average,
            ] + gpa_cells)
    return out.getvalue()


def _period_label(entry: TranscriptEntry) -> str:
    return " ".join(p for p in (entry.session, entry.term) if p) or "Term"


def render_transcript_html(transcript: Transcript,
                           school_name: str = "School",
                           branding: SchoolBranding | dict | None = None,
                           layout: ReportLayout | dict | None = None) -> str:
    """HTML transcript; ``branding`` adds the school header (name
    takes precedence over ``school_name``) and ``layout`` gates the
    position lines and adds an escaped footer. Defaults preserve the
    historical unbranded output."""
    branding = coerce_branding(branding)
    effective_layout = coerce_layout(layout) or DEFAULT_LAYOUT
    sections = []
    for entry in transcript.entries:
        if entry.subjects:
            rows = "\n".join(
                f"<tr><td>{html.escape(s.subject)}</td><td>{s.total}</td>"
                f"<td>{html.escape(s.grade)}</td></tr>"
                for s in entry.subjects
            )
            body = (
                "<table><tr><th>Subject</th><th>Total</th><th>Grade</th></tr>"
                f"{rows}</table>"
                f"<p>Term average: {entry.average}"
                + (f" &middot; Position: {entry.position}"
                   if entry.position and effective_layout.show_position else "")
                + "</p>"
                + (
                    f"<p>Semester GPA: {entry.gpa} "
                    f"({entry.credit_units:g} credit unit(s))</p>"
                    if getattr(entry, "gpa", None) is not None else ""
                )
            )
        else:
            body = "<p>No scores recorded for this term.</p>"
        sections.append(
            f"<h2>{html.escape(_period_label(entry))}"
            + (f" &middot; {html.escape(entry.class_name)}" if entry.class_name else "")
            + f"</h2>{body}"
        )
    cumulative = (
        f"<p><strong>Cumulative average: {transcript.cumulative_average}</strong></p>"
        if transcript.cumulative_average is not None
        else "<p>No scores recorded yet; no cumulative average.</p>"
    )
    if getattr(transcript, "cgpa", None) is not None:
        cumulative += (
            f"<p><strong>CGPA: {transcript.cgpa}</strong> "
            f"({transcript.total_credit_units:g} credit unit(s))</p>"
        )
    footer_html = (
        f"\n<footer><p>{html.escape(effective_layout.footer_text)}</p></footer>"
        if effective_layout.footer_text else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Transcript - {html.escape(transcript.name)}</title>
<style>body{{font-family:sans-serif;margin:2rem}}table{{border-collapse:collapse}}
td,th{{border:1px solid #999;padding:.4rem .8rem}}{branding_style_html(branding)}</style></head>
<body>{school_header_html(branding, school_name)}
<p><strong>{html.escape(transcript.name)}</strong> ({html.escape(transcript.student_id)})</p>
{''.join(sections)}
{cumulative}{footer_html}
</body></html>"""


def render_transcript_pdf(transcript: Transcript,
                          school_name: str = "School",
                          branding: SchoolBranding | dict | None = None,
                          layout: ReportLayout | dict | None = None) -> bytes:
    """PDF transcript via the zero-dependency PDF writer.

    ``branding`` prints the school name/motto/address header lines
    (the logo URL is ignored -- no image is fetched); ``layout``
    gates the position lines and adds footer text.
    """
    from .pdf_report import render_text_pdf

    branding = coerce_branding(branding)
    effective_layout = coerce_layout(layout) or DEFAULT_LAYOUT
    header_name = (
        (branding.name if branding is not None else "") or school_name
    )
    lines: list[tuple[str, int, bool]] = [(header_name, 18, True)]
    if branding is not None:
        if branding.motto:
            lines.append((branding.motto, 11, False))
        if branding.address:
            lines.append((branding.address, 10, False))
    lines += [
        ("Cumulative Transcript", 13, True),
        (f"{transcript.name} ({transcript.student_id})", 12, True),
        ("", 11, False),
    ]
    for entry in transcript.entries:
        heading = _period_label(entry)
        if entry.class_name:
            heading += f" - {entry.class_name}"
        lines.append((heading, 12, True))
        if entry.subjects:
            for s in entry.subjects:
                lines.append((f"{s.subject}: {s.total} ({s.grade})", 11, False))
            summary = f"Term average: {entry.average}"
            if entry.position and effective_layout.show_position:
                summary += f"    Position: {entry.position}"
            lines.append((summary, 11, True))
            if getattr(entry, "gpa", None) is not None:
                lines.append((
                    f"Semester GPA: {entry.gpa} "
                    f"({entry.credit_units:g} credit unit(s))",
                    11, True,
                ))
        else:
            lines.append(("No scores recorded for this term.", 11, False))
        lines.append(("", 11, False))
    if transcript.cumulative_average is not None:
        lines.append(
            (f"Cumulative average: {transcript.cumulative_average}", 12, True)
        )
    else:
        lines.append(("No scores recorded yet; no cumulative average.", 11, False))
    if getattr(transcript, "cgpa", None) is not None:
        lines.append((
            f"CGPA: {transcript.cgpa} "
            f"({transcript.total_credit_units:g} credit unit(s))",
            12, True,
        ))
    if effective_layout.footer_text:
        lines.append(("", 11, False))
        lines.append((effective_layout.footer_text, 9, False))
    return render_text_pdf(lines)
