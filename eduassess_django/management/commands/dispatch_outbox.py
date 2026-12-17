"""Dispatch pending email rows from the notification outbox (v1.6).

Dry-run is the default: without ``--send`` this command only lists
what *would* be dispatched and sends nothing. With ``--send`` it
dispatches ``channel="email"`` rows in ``pending`` status (the only
dispatchable state; ``not_configured`` rows stay untouched, honestly
recording that no sender was wired up when they were queued) through
the host project's own Django email configuration --
``EMAIL_BACKEND``/``EMAIL_HOST`` and friends, read by
``django.core.mail.get_connection()``. EduAssess stores no email
credentials anywhere; the host owns its settings/secrets.

The sender address is the host's ``DEFAULT_FROM_EMAIL`` setting
(Django's own fallback applies when the host has not set it).

Announcement rows (channel/status ``announcement``/``recorded``) are
recorded-only and are never dispatched, whatever flags are passed;
SMS/WhatsApp rows are likewise left for the school's own sender.

A row is marked ``sent`` (with ``sent_at``) only when the backend
reports success (``EmailMessage.send()`` returns 1). On any exception
-- or a backend that reports 0 sent -- the row keeps its ``pending``
status, ``retry_count`` is incremented and the truncated error is
recorded in ``last_error`` so a later run can retry it.
"""
from django.conf import settings
from django.core.mail import EmailMessage, get_connection
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ...models import NotificationOutbox

MAX_ERROR_CHARS = 500


def dispatchable_rows(limit=100):
    """Pending email rows, oldest first. Never announcement rows."""
    return NotificationOutbox.objects.filter(
        channel=NotificationOutbox.Channel.EMAIL,
        status=NotificationOutbox.Status.PENDING,
    ).order_by("created_at", "id")[:limit]


class Command(BaseCommand):
    help = (
        "Dispatch pending email notification-outbox rows through the "
        "host project's Django email settings. Dry-run by default: "
        "nothing is sent unless --send is passed. Announcement "
        "(recorded-only) rows are never dispatched."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--send", action="store_true",
            help=(
                "Actually send. Without this flag the command is a "
                "dry run and sends nothing."
            ),
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Explicit dry run (the default behaviour).",
        )
        parser.add_argument(
            "--limit", type=int, default=100,
            help="Maximum rows to dispatch (default 100).",
        )

    def handle(self, *args, **options):
        limit = options["limit"]
        if limit <= 0:
            raise CommandError("--limit must be a positive integer")
        send = bool(options["send"]) and not options["dry_run"]
        rows = list(dispatchable_rows(limit=limit))
        if not rows:
            self.stdout.write(
                "No pending email rows in the notification outbox."
            )
            return
        if not send:
            for row in rows:
                self.stdout.write(
                    f"[dry-run] would send #{row.pk} email -> "
                    f"{row.recipient or '(no recipient)'} | "
                    f"{row.subject or '(no subject)'}"
                )
            self.stdout.write(
                f"Dry run: {len(rows)} pending email row(s) listed, "
                "nothing sent. Re-run with --send to dispatch through "
                "the host project's email settings "
                "(DEFAULT_FROM_EMAIL is the sender)."
            )
            return
        from_email = getattr(settings, "DEFAULT_FROM_EMAIL", None)
        try:
            connection = get_connection()
        except Exception as exc:
            # Host email misconfigured (e.g. bad EMAIL_BACKEND path):
            # record the failure on every row so it is visible and
            # retryable, instead of crashing with nothing recorded.
            error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
            for row in rows:
                row.retry_count = (row.retry_count or 0) + 1
                row.last_error = error
                row.save(update_fields=["retry_count", "last_error"])
            self.stdout.write(
                f"Dispatch complete: 0 sent, {len(rows)} failed "
                f"(email connection failed: {error}; failed rows "
                "stay pending for a later retry)."
            )
            return
        sent = failed = 0
        for row in rows:
            message = EmailMessage(
                subject=row.subject or "",
                body=row.body or "",
                from_email=from_email,
                to=[row.recipient] if row.recipient else [],
                connection=connection,
            )
            try:
                delivered = message.send(fail_silently=False)
                if delivered != 1:
                    raise RuntimeError(
                        f"email backend reported {delivered} "
                        "message(s) sent"
                    )
            except Exception as exc:  # keep pending; record + retry later
                row.retry_count = (row.retry_count or 0) + 1
                row.last_error = (
                    f"{type(exc).__name__}: {exc}"
                )[:MAX_ERROR_CHARS]
                row.save(update_fields=["retry_count", "last_error"])
                failed += 1
                self.stdout.write(
                    f"#{row.pk} FAILED (kept pending, retry "
                    f"{row.retry_count}): {row.last_error}"
                )
            else:
                row.status = NotificationOutbox.Status.SENT
                row.sent_at = timezone.now()
                row.last_error = ""
                row.save(
                    update_fields=["status", "sent_at", "last_error"]
                )
                sent += 1
                self.stdout.write(
                    f"#{row.pk} sent email -> {row.recipient}"
                )
        self.stdout.write(
            f"Dispatch complete: {sent} sent, {failed} failed "
            "(failed rows stay pending for a later retry)."
        )
