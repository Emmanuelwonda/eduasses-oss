"""Command line: python -m eduassess demo | eval"""
from __future__ import annotations

import argparse
import json

from .ai import CommentWorkflow, MockProvider
from .csv_io import export_results_csv
from .evaluation import format_summary, run_evaluation, synthetic_students
from .gradebook import class_summary, rank_students
from .models import GradingConfig
from .pdf_report import render_report_card_pdf
from .report import render_report_card_html


def demo() -> str:
    config = GradingConfig()
    students = synthetic_students()
    results = rank_students(students, config)
    lines = ["EduAssess OSS demo (synthetic data, mock AI provider)", ""]
    for r in results:
        lines.append(f"{r.position}. {r.name} - average {r.average}")
        for s in r.subjects:
            lines.append(f"     {s.subject}: {s.total} ({s.grade})")
    lines.append("")
    lines.append(f"Class summary: {class_summary(results)}")
    workflow = CommentWorkflow(results[0])
    workflow.suggest(MockProvider())
    lines.append(f"AI suggestion (pending teacher approval): {workflow.suggestion.comment}")
    workflow.approve("Demo Teacher")
    lines.append(f"Teacher-approved comment: {workflow.approved_text}")
    html = render_report_card_html(results[0], workflow, school_name="Demo School")
    lines.append(f"Report card HTML rendered: {len(html)} characters")
    top_scores = next(s.scores for s in students
                      if s.student_id == results[0].student_id)
    pdf = render_report_card_pdf(results[0], workflow, school_name="Demo School",
                                 term="Demo Term", scores=top_scores)
    lines.append(f"Report card PDF rendered: {len(pdf)} bytes")
    lines.append(f"Results CSV rows: {len(export_results_csv(results).splitlines())}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eduassess")
    parser.add_argument("command", choices=["demo", "eval"])
    parser.add_argument("--json", action="store_true", help="eval: print JSON summary")
    args = parser.parse_args(argv)
    if args.command == "demo":
        print(demo())
    else:
        summary = run_evaluation()
        print(json.dumps(summary, indent=2) if args.json else format_summary(summary))
        return 0 if summary["passed"] == summary["cases"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
