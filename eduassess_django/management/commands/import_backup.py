"""Restore an EduAssess backup JSON by idempotent natural-key upsert.

Dry-run is the default: without ``--apply`` nothing is written (not
even an audit row) and the report shows what would be created or
updated, plus conflicts and per-record errors. Review the dry run,
then re-run with ``--apply`` to restore. Re-applying the same
backup updates in place instead of duplicating records.
"""
import json

from django.core.management.base import BaseCommand, CommandError

from ...services import import_backup


class Command(BaseCommand):
    help = (
        "Restore a backup JSON (dry-run by default; pass --apply to "
        "write). Upserts by natural keys, so re-running is safe."
    )

    def add_arguments(self, parser):
        parser.add_argument("path", help="Backup JSON file to restore.")
        parser.add_argument(
            "--apply", action="store_true",
            help="Actually write the restore. Without this flag the "
                 "command only validates and reports (dry run).",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Explicit dry run (the default; conflicts with --apply).",
        )

    def handle(self, *args, **options):
        if options["apply"] and options["dry_run"]:
            raise CommandError("pass either --apply or --dry-run, not both")
        path = options["path"]
        try:
            with open(path, "r", encoding="utf-8-sig") as handle:
                data = json.load(handle)
        except OSError as exc:
            raise CommandError(f"could not read {path}: {exc}")
        except ValueError as exc:
            raise CommandError(f"{path} is not valid JSON: {exc}")
        report = import_backup(data, dry_run=not options["apply"])
        self.stdout.write(json.dumps(report, indent=2))
        mode = "applied" if options["apply"] else "dry run (nothing written)"
        self.stdout.write(
            f"Backup restore {mode}: created {report['created_total']}, "
            f"updated {report['updated_total']}, "
            f"conflicts {len(report['conflicts'])}, "
            f"errors {len(report['errors'])}."
        )
        if not options["apply"]:
            self.stdout.write(
                "Re-run with --apply to write this restore."
            )
        if report["errors"]:
            raise CommandError(
                f"backup restore reported {len(report['errors'])} "
                "error(s); see the report above"
            )
