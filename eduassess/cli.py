"""Command line: python -m eduassess demo | eval | broadsheet | analytics | bulk-reports | validate-csv"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .ai import AuditRecord, CommentWorkflow, MockProvider
from .broadsheet import export_broadsheet_csv, subject_analytics
from .bulk import BulkEntry, build_bulk_report_zip
from .csv_io import export_results_csv, import_students_csv, validate_students_csv
from .evaluation import (
    format_summary, render_markdown_report, run_evaluation,
    synthetic_students,
)
from .gradebook import StudentResult, class_summary, rank_students
from .models import GradingConfig, Student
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
    broadsheet_lines = export_broadsheet_csv(results).splitlines()
    lines.append(f"Broadsheet CSV rows (synthetic): {len(broadsheet_lines)}")
    analytics = subject_analytics(results, config)
    lines.append(f"Subject analytics (synthetic): {len(analytics)} subjects; "
                 f"Mathematics: {analytics.get('Mathematics')}")
    from .domains import (
        AttendanceSummary, DomainRating, PromotionRules, Remark,
        ReportCardExtras, evaluate_promotion,
    )
    extras = ReportCardExtras(
        attendance=AttendanceSummary(days_present=57, days_absent=3),
        domain_ratings=(
            DomainRating("affective", "Punctuality", 5, rated_by="Demo Teacher"),
            DomainRating("psychomotor", "Handwriting", 4, rated_by="Demo Teacher"),
        ),
        remarks=(
            Remark("class_teacher", "A focused term (synthetic).", "Demo Teacher"),
            Remark("principal", "Keep it up (synthetic).", "Demo Principal"),
        ),
        promotion=evaluate_promotion(
            results[0],
            PromotionRules(core_subjects=("Mathematics", "English")),
        ),
    )
    lines.append(
        "Report extras (synthetic): attendance "
        f"{extras.attendance.percentage}%, promotion "
        f"{extras.promotion.decision} ({'; '.join(extras.promotion.reasons)})"
    )
    from .transcript import build_transcript
    transcript = build_transcript(results[:1])
    lines.append(
        f"Transcript (synthetic): cumulative average "
        f"{transcript.cumulative_average}"
    )
    return "\n".join(lines)


def _load_students(path: str, term: str | None) -> list[Student]:
    students = import_students_csv(Path(path).read_text(encoding="utf-8"))
    if term is not None:
        students = [s for s in students if s.term == term]
    return students


def _load_results(path: str, term: str | None) -> list[StudentResult]:
    return rank_students(_load_students(path, term), GradingConfig())


def _teacher_supplied_workflow(result: StudentResult, entry: object,
                               student_id: str) -> CommentWorkflow:
    """Build an approved workflow from teacher-supplied approved text.

    This is NOT an AI suggestion: the text and the approving teacher come
    from the comments JSON file, and the audit record says so
    (``teacher_supplied_approved``). Anything malformed raises ValueError
    rather than silently producing an unapproved or unattributed PDF.
    """
    if not isinstance(entry, dict):
        raise ValueError(
            f"comments entry for {student_id!r} must be an object with "
            '"approved_text" and "teacher"'
        )
    text = entry.get("approved_text")
    teacher = entry.get("teacher")
    if not isinstance(text, str) or not text.strip():
        raise ValueError(
            f"comments entry for {student_id!r} needs a non-empty "
            '"approved_text"'
        )
    if not isinstance(teacher, str) or not teacher.strip():
        raise ValueError(
            f"comments entry for {student_id!r} needs a non-empty "
            '"teacher" (the approving teacher must be identified)'
        )
    workflow = CommentWorkflow(result)
    workflow.approved_text = text.strip()
    workflow.status = "approved"
    workflow.audit.append(
        AuditRecord("teacher_supplied_approved", teacher.strip(), text.strip())
    )
    return workflow


def _bulk_reports(args: argparse.Namespace) -> int:
    students = _load_students(args.input, None)
    if args.term and any(s.term for s in students):
        # CSV carries terms: --term selects that term (and labels PDFs).
        # With a term-less CSV, --term is just the label printed/manifested.
        students = [s for s in students if s.term == args.term]
    results = rank_students(students, GradingConfig())
    scores_by_key = {(s.student_id, s.term, s.session): s.scores
                     for s in students}

    comments: dict = {}
    if args.comments_json:
        try:
            comments = json.loads(
                Path(args.comments_json).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"error: cannot read comments JSON: {exc}", file=sys.stderr)
            return 2
        if not isinstance(comments, dict):
            print("error: comments JSON must map student_id to "
                  '{"approved_text": ..., "teacher": ...}', file=sys.stderr)
            return 2

    entries: list[BulkEntry] = []
    try:
        for result in results:
            workflow = None
            if result.student_id in comments:
                workflow = _teacher_supplied_workflow(
                    result, comments[result.student_id], result.student_id)
            entries.append(BulkEntry(
                result, workflow,
                scores=scores_by_key.get(
                    (result.student_id, result.term, result.session)),
            ))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    zip_bytes, manifest = build_bulk_report_zip(
        entries, school_name=args.school, term=args.term)
    Path(args.output).write_bytes(zip_bytes)

    known_ids = {r.student_id for r in results}
    unknown = sorted(set(comments) - known_ids)
    if args.comments_json:
        print("Teacher-supplied approved comments from "
              f"{args.comments_json}: only listed students received PDFs.")
    else:
        print("No comments JSON supplied: no student has a "
              "teacher-approved comment, so no PDFs were included.")
    if unknown:
        print(f"Comments for unknown student_id(s) ignored: {unknown}")
    print(f"Included: {len(manifest['included'])}")
    print(f"Skipped: {len(manifest['skipped'])}")
    print(f"Wrote {args.output} ({len(zip_bytes)} bytes)")
    return 0


def _validate_csv(args: argparse.Namespace) -> int:
    """Dry run: validate a students CSV and report every row error.

    Nothing is imported or written; exit code is 0 when the file is
    valid and 1 when any row error was found.
    """
    try:
        text = Path(args.input).read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(f"error: cannot read CSV: {exc}", file=sys.stderr)
        return 2
    report = validate_students_csv(text)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"Rows checked: {report['rows']}")
        print(f"Students parsed: {report['students']} "
              f"({report['scores']} score(s))")
        if report["valid"]:
            print("Valid: no row errors. Nothing was imported (dry run).")
        else:
            print(f"Invalid: {len(report['errors'])} row error(s). "
                  "Nothing was imported (dry run).")
            for error in report["errors"]:
                print(f"  line {error['line']}: {error['message']}")
    return 0 if report["valid"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="eduassess")
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("demo", help="synthetic demo (mock AI provider)")

    eval_parser = subparsers.add_parser("eval", help="synthetic/mock evaluation")
    eval_parser.add_argument("--json", action="store_true",
                             help="print JSON summary")
    eval_parser.add_argument(
        "--report", default=None, metavar="FILE.md",
        help="also write a markdown evaluation report (per-check "
             "table, dataset hash, prompt version, provider label)")

    for name, help_text in (
        ("broadsheet", "print broadsheet CSV for a students CSV"),
        ("analytics", "print subject analytics JSON for a students CSV"),
    ):
        sub = subparsers.add_parser(name, help=help_text)
        sub.add_argument("--input", required=True, help="students CSV file")
        sub.add_argument("--term", default=None,
                         help="only include students with this term")

    bulk_parser = subparsers.add_parser(
        "bulk-reports", help="write a ZIP of teacher-approved report PDFs")
    bulk_parser.add_argument("--input", required=True, help="students CSV file")
    bulk_parser.add_argument("--output", required=True, help="output ZIP file")
    bulk_parser.add_argument(
        "--comments-json", default=None,
        help='JSON mapping student_id to {"approved_text": ..., '
             '"teacher": ...}; only those students get PDFs')
    bulk_parser.add_argument("--school", default="School", help="school name")
    validate_parser = subparsers.add_parser(
        "validate-csv",
        help="dry-run a students CSV: list row errors, import nothing")
    validate_parser.add_argument("--input", required=True,
                                 help="students CSV file")
    validate_parser.add_argument("--json", action="store_true",
                                 help="print JSON validation report")

    bulk_parser.add_argument(
        "--term", default="",
        help="term label for PDFs/manifest; when the CSV carries term "
             "values, also only include students with this term")

    args = parser.parse_args(argv)
    if args.command == "demo":
        print(demo())
    elif args.command == "eval":
        summary = run_evaluation()
        print(json.dumps(summary, indent=2) if args.json else format_summary(summary))
        if args.report:
            Path(args.report).write_text(
                render_markdown_report(summary), encoding="utf-8")
            print(f"Wrote markdown evaluation report to {args.report}")
        return 0 if summary["passed"] == summary["cases"] else 1
    elif args.command == "broadsheet":
        print(export_broadsheet_csv(_load_results(args.input, args.term)),
              end="")
    elif args.command == "analytics":
        print(json.dumps(subject_analytics(
            _load_results(args.input, args.term)), indent=2, sort_keys=True))
    elif args.command == "bulk-reports":
        return _bulk_reports(args)
    elif args.command == "validate-csv":
        return _validate_csv(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
