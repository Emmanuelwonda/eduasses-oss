"""HTML report-card rendering (print-ready; PDF via browser print)."""
from __future__ import annotations

import html

from .ai import CommentWorkflow
from .domains import DOMAINS, ReportCardExtras
from .gradebook import StudentResult


def _extras_html(extras: ReportCardExtras | None) -> str:
    """Attendance/domains/remarks/promotion sections, omitted if absent."""
    if extras is None or extras.is_empty:
        return ""
    parts = []
    if extras.attendance is not None:
        a = extras.attendance
        parts.append(
            "<h2>Attendance</h2>"
            f"<p>Present: {a.days_present} &middot; Absent: {a.days_absent} "
            f"&middot; Total school days: {a.total_days} "
            f"&middot; Attendance: {a.percentage}%</p>"
        )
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
    for remark in extras.remarks:
        parts.append(
            f"<h2>{html.escape(remark.label)}</h2>"
            f"<p>{html.escape(remark.text)}</p>"
            f"<p>&mdash; {html.escape(remark.author)}</p>"
        )
    if extras.promotion is not None:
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
                            extras: ReportCardExtras | None = None) -> str:
    comment_html = ""
    if workflow is not None:
        # Raises unless a teacher has approved the text.
        comment = workflow.require_approved_text()
        comment_html = f"<h2>Teacher's comment</h2><p>{html.escape(comment)}</p>"
    rows = "\n".join(
        f"<tr><td>{html.escape(s.subject)}</td><td>{s.total}</td><td>{html.escape(s.grade)}</td></tr>"
        for s in result.subjects
    )
    position = f" &middot; Position: {result.position}" if result.position else ""
    period = " ".join(p for p in (result.session, result.term) if p)
    period_html = f" &middot; {html.escape(period)}" if period else ""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Report card - {html.escape(result.name)}</title>
<style>body{{font-family:sans-serif;margin:2rem}}table{{border-collapse:collapse}}
td,th{{border:1px solid #999;padding:.4rem .8rem}}</style></head>
<body><h1>{html.escape(school_name)}</h1>
<p><strong>{html.escape(result.name)}</strong> ({html.escape(result.student_id)})
&middot; {html.escape(result.class_name)}{period_html} &middot; Average: {result.average}{position}</p>
<table><tr><th>Subject</th><th>Total</th><th>Grade</th></tr>
{rows}</table>
{comment_html}
{_extras_html(extras)}
</body></html>"""
