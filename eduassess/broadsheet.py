"""Class broadsheet, subject analytics and per-student progress.

All functions work on :class:`~eduassess.gradebook.StudentResult` lists
(typically from ``rank_students``) and only report numbers that are
actually present: a subject a student did not take is absent from their
row / blank in the CSV, never a fabricated 0.
"""
from __future__ import annotations

import csv
import html
import io
import statistics

from .gradebook import StudentResult
from .models import GradingConfig
from .security import escape_csv_cell


def _position_order(results: list[StudentResult]) -> list[StudentResult]:
    """Position order; unranked results fall back to average, then name."""
    return sorted(
        results,
        key=lambda r: (
            r.position is None,
            r.position if r.position is not None else 0,
            -r.average,
            r.name.lower(),
        ),
    )


def broadsheet(results: list[StudentResult]) -> dict:
    """Students x subjects matrix as plain data.

    Returns ``{"subjects": [...], "rows": [...]}`` where subjects is the
    sorted union of subjects taken and rows are in position order. Each
    row's ``scores``/``grades`` dicts contain only subjects that student
    actually took (missing subject = absent key, not 0).
    """
    subjects = sorted({s.subject for r in results for s in r.subjects})
    rows = []
    for r in _position_order(results):
        rows.append({
            "student_id": r.student_id,
            "name": r.name,
            "class_name": r.class_name,
            "term": getattr(r, "term", ""),
            "session": getattr(r, "session", ""),
            "scores": {s.subject: s.total for s in r.subjects},
            "grades": {s.subject: s.grade for s in r.subjects},
            "total": round(sum(s.total for s in r.subjects), 2),
            "average": r.average,
            "position": r.position,
        })
    return {"subjects": subjects, "rows": rows}


def export_broadsheet_csv(results: list[StudentResult]) -> str:
    """Broadsheet as CSV: one row per student, one column per subject,
    plus total/average/position. Missing subjects are blank cells."""
    sheet = broadsheet(results)
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["student_id", "name", "class_name", "term", "session",
                     *[escape_csv_cell(subject)
                       for subject in sheet["subjects"]],
                     "total", "average", "position"])
    for row in sheet["rows"]:
        writer.writerow([
            escape_csv_cell(row["student_id"]), escape_csv_cell(row["name"]),
            escape_csv_cell(row["class_name"]),
            escape_csv_cell(row["term"]), escape_csv_cell(row["session"]),
            *[row["scores"].get(subject, "") for subject in sheet["subjects"]],
            row["total"], row["average"],
            row["position"] if row["position"] is not None else "",
        ])
    return out.getvalue()


def render_broadsheet_html(results: list[StudentResult],
                           title: str = "Class Broadsheet") -> str:
    """Broadsheet as a standalone, escaped HTML table page."""
    sheet = broadsheet(results)
    header = "".join(f"<th>{html.escape(subject)}</th>"
                     for subject in sheet["subjects"])
    body_rows = []
    for row in sheet["rows"]:
        cells = "".join(
            f"<td>{row['scores'][subject]}</td>" if subject in row["scores"]
            else "<td></td>"
            for subject in sheet["subjects"]
        )
        position = row["position"] if row["position"] is not None else ""
        body_rows.append(
            "<tr>"
            f"<td>{html.escape(row['student_id'])}</td>"
            f"<td>{html.escape(row['name'])}</td>"
            f"<td>{html.escape(row['class_name'])}</td>"
            f"<td>{html.escape(row['term'])}</td>"
            f"<td>{html.escape(row['session'])}</td>"
            f"{cells}"
            f"<td>{row['total']}</td><td>{row['average']}</td>"
            f"<td>{position}</td>"
            "</tr>"
        )
    rows_html = "\n".join(body_rows)
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>{html.escape(title)}</title>
<style>body{{font-family:sans-serif;margin:2rem}}table{{border-collapse:collapse}}
td,th{{border:1px solid #999;padding:.4rem .8rem}}</style></head>
<body><h1>{html.escape(title)}</h1>
<table><tr><th>Student ID</th><th>Name</th><th>Class</th><th>Term</th><th>Session</th>{header}<th>Total</th><th>Average</th><th>Position</th></tr>
{rows_html}
</table>
</body></html>"""


def subject_analytics(results: list[StudentResult],
                      config: GradingConfig | None = None,
                      pass_mark: float = 40.0) -> dict:
    """Per-subject statistics over the students who took each subject.

    ``pass_rate`` is the percentage (0-100) of totals at or above
    ``pass_mark``. ``distribution`` counts totals per grade band and
    covers every band in ``config`` (default ``GradingConfig`` bands),
    including bands with zero students; a total no band covers (possible
    only with a custom config whose bands have gaps) is counted in
    ``count`` but in no band. Empty ``results`` returns ``{}``.
    """
    if not results:
        return {}
    config = config or GradingConfig()
    totals: dict[str, list[float]] = {}
    for r in results:
        for s in r.subjects:
            totals.setdefault(s.subject, []).append(s.total)
    analytics: dict[str, dict] = {}
    for subject in sorted(totals):
        values = totals[subject]
        distribution = {band.label: 0 for band in config.bands}
        for value in values:
            for band in config.bands:
                if band.contains(value):
                    distribution[band.label] += 1
                    break
        analytics[subject] = {
            "count": len(values),
            "mean": round(statistics.fmean(values), 2),
            "median": round(statistics.median(values), 2),
            "minimum": min(values),
            "maximum": max(values),
            "pass_rate": round(
                100.0 * sum(1 for v in values if v >= pass_mark) / len(values), 2
            ),
            "distribution": distribution,
        }
    return analytics


def student_progress(term_results: list[tuple[str, StudentResult]]) -> dict:
    """One student's progress across terms, in chronological order.

    ``term_results`` is a list of ``(term_label, StudentResult)`` pairs.
    ``deltas`` are consecutive average changes, ``overall_delta`` is
    last-minus-first (``None`` with fewer than two terms), and ``trend``
    is ``"improving"``/``"declining"`` only when the overall change
    exceeds +/-1.0, ``"steady"`` within that band, and
    ``"insufficient_data"`` with fewer than two terms. Only the real
    averages supplied are used; nothing is interpolated.
    """
    terms = [
        {"term": label, "average": result.average, "position": result.position}
        for label, result in term_results
    ]
    averages = [result.average for _, result in term_results]
    deltas = [round(b - a, 2) for a, b in zip(averages, averages[1:])]
    if len(averages) < 2:
        return {"terms": terms, "deltas": deltas, "overall_delta": None,
                "trend": "insufficient_data"}
    overall = round(averages[-1] - averages[0], 2)
    if overall > 1.0:
        trend = "improving"
    elif overall < -1.0:
        trend = "declining"
    else:
        trend = "steady"
    return {"terms": terms, "deltas": deltas, "overall_delta": overall,
            "trend": trend}
