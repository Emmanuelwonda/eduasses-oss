"""HTML report-card rendering (print-ready; PDF via browser print)."""
from __future__ import annotations

import html

from .ai import CommentWorkflow
from .gradebook import StudentResult


def render_report_card_html(result: StudentResult, workflow: CommentWorkflow | None = None,
                            school_name: str = "School") -> str:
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
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Report card - {html.escape(result.name)}</title>
<style>body{{font-family:sans-serif;margin:2rem}}table{{border-collapse:collapse}}
td,th{{border:1px solid #999;padding:.4rem .8rem}}</style></head>
<body><h1>{html.escape(school_name)}</h1>
<p><strong>{html.escape(result.name)}</strong> ({html.escape(result.student_id)})
&middot; {html.escape(result.class_name)} &middot; Average: {result.average}{position}</p>
<table><tr><th>Subject</th><th>Total</th><th>Grade</th></tr>
{rows}</table>
{comment_html}
</body></html>"""
