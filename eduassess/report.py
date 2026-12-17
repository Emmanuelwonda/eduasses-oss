"""HTML report-card rendering (print-ready; PDF via browser print)."""
from __future__ import annotations

import html

from .ai import CommentWorkflow
from .branding import (
    DEFAULT_LAYOUT, ReportLayout, SchoolBranding, branding_style_html,
    coerce_branding, coerce_layout, school_header_html,
)
from .domains import DOMAINS, ReportCardExtras
from .gradebook import StudentResult
from .verification import _resolve_printed_code

_COMPACT_CSS = (
    "\nbody.compact{margin:1rem;font-size:.9rem}"
    "\nbody.compact h1{font-size:1.4rem;margin:.2rem 0}"
    "\nbody.compact h2{font-size:1.05rem;margin:.6rem 0 .3rem}"
    "\nbody.compact td,body.compact th{padding:.2rem .5rem}"
    "\nbody.compact p{margin:.3rem 0}"
)


def _extras_html(extras: ReportCardExtras | None,
                 layout: ReportLayout = DEFAULT_LAYOUT) -> str:
    """Attendance/domains/remarks/promotion sections, omitted if absent
    or switched off in ``layout``."""
    if extras is None or extras.is_empty:
        return ""
    parts = []
    if layout.show_attendance and extras.attendance is not None:
        a = extras.attendance
        parts.append(
            "<h2>Attendance</h2>"
            f"<p>Present: {a.days_present} &middot; Absent: {a.days_absent} "
            f"&middot; Total school days: {a.total_days} "
            f"&middot; Attendance: {a.percentage}%</p>"
        )
    if layout.show_domains:
        for domain in DOMAINS:
            ratings = extras.ratings_for(domain)
            if not ratings:
                continue
            rows = "\n".join(
                f"<tr><td>{html.escape(r.trait)}</td><td>{r.rating} / 5</td></tr>"
                for r in ratings
            )
            parts.append(
                f"<h2>{domain.capitalize()} domain</h2>"
                "<table><tr><th>Trait</th><th>Rating</th></tr>"
                f"{rows}</table>"
            )
    if layout.show_remarks:
        for remark in extras.remarks:
            parts.append(
                f"<h2>{html.escape(remark.label)}</h2>"
                f"<p>{html.escape(remark.text)}</p>"
                f"<p>&mdash; {html.escape(remark.author)}</p>"
            )
    if layout.show_promotion and extras.promotion is not None:
        reasons = "".join(
            f"<li>{html.escape(reason)}</li>"
            for reason in extras.promotion.reasons
        )
        parts.append(
            f"<h2>{html.escape(extras.promotion.label)}</h2>"
            f"<ul>{reasons}</ul>"
        )
    return "\n".join(parts)


def render_report_card_html(result: StudentResult, workflow: CommentWorkflow | None = None,
                            school_name: str = "School",
                            extras: ReportCardExtras | None = None,
                            branding: SchoolBranding | dict | None = None,
                            layout: ReportLayout | dict | None = None,
                            verification_code: str | bool | None = None) -> str:
    """Render one student's report card as print-ready HTML.

    ``branding`` (a :class:`~eduassess.branding.SchoolBranding` or a
    dict for ``branding_from_dict``) adds a school header -- logo,
    name, motto, address, primary-colour styling; its name takes
    precedence over ``school_name``. ``layout`` (a
    :class:`~eduassess.branding.ReportLayout` or dict) gates the
    domains/attendance/remarks/promotion/position sections, selects
    the compact spacing, and adds an escaped footer.

    ``verification_code`` controls the printed verification line (see
    :mod:`eduassess.verification`): ``None`` (the default)
    auto-computes the unsecreted code for this result and prints
    ``Verification code: EA-...``; an explicit string is printed as
    given (escaped) -- use that for a secreted code minted with
    ``verification_code_for_result(..., secret=...)``; ``False`` or
    ``""`` disables the line. With ``verification_code=""`` and no
    branding/layout the output is exactly the historical unbranded
    card.
    """
    branding = coerce_branding(branding)
    layout_obj = coerce_layout(layout)
    effective_layout = layout_obj or DEFAULT_LAYOUT
    comment_html = ""
    if workflow is not None:
        # Raises unless a teacher has approved the text.
        comment = workflow.require_approved_text()
        comment_html = f"<h2>Teacher's comment</h2><p>{html.escape(comment)}</p>"
    rows = "\n".join(
        f"<tr><td>{html.escape(s.subject)}</td><td>{s.total}</td><td>{html.escape(s.grade)}</td></tr>"
        for s in result.subjects
    )
    position = (
        f" &middot; Position: {result.position}"
        if result.position and effective_layout.show_position else ""
    )
    period = " ".join(p for p in (result.session, result.term) if p)
    period_html = f" &middot; {html.escape(period)}" if period else ""
    style_extra = branding_style_html(branding)
    if effective_layout.is_compact:
        style_extra += _COMPACT_CSS
    body_tag = (
        f'<body class="report-card {effective_layout.layout}">'
        if layout_obj is not None else "<body>"
    )
    footer_html = (
        f"\n<footer><p>{html.escape(effective_layout.footer_text)}</p></footer>"
        if effective_layout.footer_text else ""
    )
    printed_code = _resolve_printed_code(result, verification_code)
    verification_html = (
        f"\n<p>Verification code: {html.escape(printed_code)}</p>"
        if printed_code else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Report card - {html.escape(result.name)}</title>
<style>body{{font-family:sans-serif;margin:2rem}}table{{border-collapse:collapse}}
td,th{{border:1px solid #999;padding:.4rem .8rem}}{style_extra}</style></head>
{body_tag}{school_header_html(branding, school_name)}
<p><strong>{html.escape(result.name)}</strong> ({html.escape(result.student_id)})
&middot; {html.escape(result.class_name)}{period_html} &middot; Average: {result.average}{position}</p>
<table><tr><th>Subject</th><th>Total</th><th>Grade</th></tr>
{rows}</table>
{comment_html}
{_extras_html(extras, effective_layout)}{verification_html}{footer_html}
</body></html>"""


# Short alias matching the PDF renderer's naming pattern.
render_report_card = render_report_card_html
