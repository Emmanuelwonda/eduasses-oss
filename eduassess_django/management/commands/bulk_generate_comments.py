"""Bulk-generate pending comment suggestions for one class (v1.1).

Eligible students only: active, with scores in the period, and no
pending/approved/edited comment for it -- re-running is idempotent
and nothing is ever auto-approved. ``--dry-run`` prints the counts
(including how many would be generated) and writes nothing.
``--source template`` needs no AI provider; ``--source ai`` (the
default) uses the configured provider or the mock, respecting the
monthly cap exactly like single generation.
"""
from django.core.management.base import BaseCommand, CommandError

from ...services import bulk_generate_comments


class Command(BaseCommand):
    help = (
        "Bulk-generate pending comment suggestions for a class "
        "(eligible students only, idempotent, never auto-approved)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--class-id", type=int, required=True,
            help="Database ID of the school class.",
        )
        parser.add_argument(
            "--term", required=True, help='Term label, e.g. "Term 1".'
        )
        parser.add_argument(
            "--session", default="",
            help='Session label, e.g. "2026/2027" (blank = unspecified).',
        )
        parser.add_argument(
            "--source", choices=("ai", "template"), default="ai",
            help="ai = configured provider/mock; template = no AI call.",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Count only; generate and write nothing.",
        )

    def handle(self, *args, **options):
        try:
            report = bulk_generate_comments(
                options["class_id"], options["term"],
                session=options["session"], source=options["source"],
                dry_run=options["dry_run"],
            )
        except (ValueError, PermissionError) as exc:
            raise CommandError(str(exc)) from exc
        counts = report["counts"]
        period = f"{report['session']} {report['term']}".strip()
        if report["dry_run"]:
            self.stdout.write(
                f"Dry run for {report['class_name']} ({period}, "
                f"source={report['source']}): {counts['eligible']} "
                f"eligible, {counts['would_generate']} would be "
                f"generated, {counts['skipped']} skipped. "
                "Nothing was written."
            )
        else:
            self.stdout.write(
                f"{report['class_name']} ({period}, "
                f"source={report['source']}): {counts['eligible']} "
                f"eligible, {counts['generated']} generated "
                f"(pending teacher approval), {counts['skipped']} "
                f"skipped, {counts['failed']} failed. "
                "Nothing was auto-approved."
            )
        for row in report["skipped"]:
            self.stdout.write(
                f"  skipped {row['student_id']}: {row['reason']}"
            )
        for row in report["failed"]:
            code = f"[{row['code']}] " if row.get("code") else ""
            self.stdout.write(
                f"  failed {row['student_id']}: {code}{row['error']}"
            )
