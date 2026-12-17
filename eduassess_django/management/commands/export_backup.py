"""Export a whole-school EduAssess backup as JSON.

The backup contains classes, students, subjects, scores, comment
approvals, attendance, domain ratings, remarks, promotions, school
settings and (unless ``--no-audit``) the audit log. Clinic visits
(health records, staff notes included) are excluded unless
``--include-clinic`` is given (or the
``EDUASSESS_BACKUP_INCLUDE_CLINIC`` setting is on) -- store such a
file like health records. Secrets are
excluded entirely: no API keys, no guardian-link token hashes, no
notification recipients, no user accounts/passwords -- the payload
lists the exclusions under ``excluded``. Restore with the
``import_backup`` command (dry-run by default).
"""
import json

from django.core.management.base import BaseCommand, CommandError

from ...services import export_backup


class Command(BaseCommand):
    help = (
        "Export a whole-school backup as JSON (secrets excluded: no "
        "API keys, guardian token hashes or notification recipients)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--output", default="",
            help="Write to this file instead of stdout.",
        )
        parser.add_argument(
            "--no-audit", action="store_true",
            help="Leave the audit log out of the backup.",
        )
        parser.add_argument(
            "--include-clinic", action="store_true", default=None,
            help=(
                "Include clinic visits (health records, staff "
                "notes included) in the backup. Excluded by "
                "default; without this flag the "
                "EDUASSESS_BACKUP_INCLUDE_CLINIC setting decides "
                "(default off)."
            ),
        )

    def handle(self, *args, **options):
        payload = export_backup(include_audit=not options["no_audit"],
                                include_clinic=options["include_clinic"])
        text = json.dumps(payload, indent=2)
        output = options["output"]
        if output:
            try:
                with open(output, "w", encoding="utf-8") as handle:
                    handle.write(text + "\n")
            except OSError as exc:
                raise CommandError(f"could not write {output}: {exc}")
            counts = {
                section: len(rows)
                for section, rows in payload["data"].items()
                if isinstance(rows, list)
            }
            self.stdout.write(
                f"Wrote backup to {output}: "
                + ", ".join(
                    f"{count} {section}"
                    for section, count in counts.items()
                )
                + ". Secrets excluded (see 'excluded' in the file)."
            )
        else:
            self.stdout.write(text)
