"""Roll subject registrations over to the next term/session (v1.2).

Dry-run by default: counts are printed and nothing is written.
``--apply`` copies ``StudentSubjectRegistration`` rows to the new
period idempotently (electives preserved; a re-run creates 0 new
rows) and, only with ``--archive-guardian-links``, revokes the old
period's guardian links. Existing classes are reused: rollover
creates no duplicate classes and moves no students (promotion
batches do the moving). ``--apply`` requires ``--username`` naming
the staff user responsible, so the audit entry names a person, not
an anonymous system job.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from ...promotion_batch import term_rollover


class Command(BaseCommand):
    help = (
        "Copy subject registrations to the next term/session "
        "(idempotent, classes reused, no students moved). Dry-run "
        "unless --apply; --apply requires --username."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--from-term", required=True,
            help='Source term label, e.g. "Term 3".',
        )
        parser.add_argument(
            "--from-session", default="",
            help='Source session label, e.g. "2026/2027".',
        )
        parser.add_argument(
            "--to-term", required=True,
            help='Destination term label, e.g. "Term 1".',
        )
        parser.add_argument(
            "--to-session", default="",
            help='Destination session label, e.g. "2027/2028".',
        )
        parser.add_argument(
            "--copy-registrations", action="store_true", default=True,
            help="Copy subject registrations (the default).",
        )
        parser.add_argument(
            "--no-copy-registrations", dest="copy_registrations",
            action="store_false",
            help="Do not copy subject registrations.",
        )
        parser.add_argument(
            "--archive-guardian-links", action="store_true",
            help="Also revoke guardian links for the old period.",
        )
        parser.add_argument(
            "--username", default="",
            help="Staff username responsible for the rollover. "
                 "Required with --apply.",
        )
        parser.add_argument(
            "--apply", action="store_true",
            help="Actually roll over. Without this flag the command "
                 "only reports (dry-run).",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report only, write nothing (the default).",
        )

    def handle(self, *args, **options):
        if options["apply"] and options["dry_run"]:
            raise CommandError("pass only one of --apply and --dry-run")
        actor = None
        username = (options["username"] or "").strip()
        if username:
            actor = get_user_model().objects.filter(
                username=username
            ).first()
            if actor is None:
                raise CommandError(f"no user named {username!r}")
        elif options["apply"]:
            raise CommandError(
                "--apply requires --username naming the staff user "
                "responsible for the rollover"
            )
        try:
            report = term_rollover(
                options["from_term"], options["from_session"],
                options["to_term"], options["to_session"],
                actor=actor,
                copy_registrations=options["copy_registrations"],
                archive_guardian_links=options["archive_guardian_links"],
                dry_run=not options["apply"],
            )
        except (ValueError, PermissionError) as exc:
            raise CommandError(str(exc)) from exc
        counts = report["counts"]
        source = f"{report['from_session']} {report['from_term']}".strip()
        dest = f"{report['to_session']} {report['to_term']}".strip()
        if report["dry_run"]:
            self.stdout.write(
                f"Dry run {source} -> {dest}: "
                f"{counts['classes']} class(es) reused, "
                f"{counts['active_students']} active student(s), "
                f"{counts['registrations_to_copy']} registration(s) "
                f"would be copied "
                f"({counts['registrations_already_present']} already "
                f"present), {counts['guardian_links_to_revoke']} "
                "guardian link(s) would be revoked. "
                "Nothing was written."
            )
        else:
            self.stdout.write(
                f"Rollover {source} -> {dest}: "
                f"{counts['registrations_created']} registration(s) "
                f"copied, {counts['registrations_existing']} already "
                f"present, {counts['guardian_links_revoked']} "
                "guardian link(s) revoked. Classes reused; "
                "no students moved."
            )
