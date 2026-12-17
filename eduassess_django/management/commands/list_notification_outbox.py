"""List queued report notifications. This command sends nothing.

EduAssess only queues notifications in ``NotificationOutbox``; a
channel delivers only when the school marks it configured
(``EDUASSESS_NOTIFICATION_<CHANNEL>_CONFIGURED``) and wires its own
sender to drain the outbox. Rows shown as ``not_configured`` will
not be delivered until that happens.
"""
from django.core.management.base import BaseCommand, CommandError

from ...services import pending_notifications


class Command(BaseCommand):
    help = (
        "List pending/not-configured notification outbox rows, oldest "
        "first. Sends nothing: delivery needs a school-configured sender."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--limit", type=int, default=100,
            help="Maximum rows to list (default 100).",
        )

    def handle(self, *args, **options):
        limit = options["limit"]
        if limit <= 0:
            raise CommandError("--limit must be a positive integer")
        rows = list(pending_notifications(limit=limit))
        if not rows:
            self.stdout.write(
                "No pending or not-configured notifications in the outbox."
            )
        for row in rows:
            period = f"{row.session} {row.term}".strip()
            student = str(row.student) if row.student_id else "-"
            self.stdout.write(
                f"#{row.pk} [{row.status}] {row.channel} -> "
                f"{row.recipient or '(no recipient)'} | {student} | "
                f"{period} | {row.subject or '(no subject)'} | "
                f"queued {row.created_at.isoformat()}"
                + (f" | {row.detail}" if row.detail else "")
            )
        self.stdout.write(
            "Note: EduAssess does not send notifications itself. "
            "Rows marked not_configured need a configured sender "
            "(EDUASSESS_NOTIFICATION_<CHANNEL>_CONFIGURED plus the "
            "school's own sending code) before any delivery can happen."
        )
