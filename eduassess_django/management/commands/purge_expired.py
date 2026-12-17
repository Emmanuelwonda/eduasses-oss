"""Purge expired guardian links, old outbox rows and old audit rows.

Dry-run by default: counts are printed and nothing is deleted unless
``--apply`` is passed. Retention windows (days; ``0`` = keep forever):

* Guardian links -- ``--guardian-days`` /
  ``EDUASSESS_RETENTION_GUARDIAN_DAYS`` (default 30): a link is
  purged only when it expired more than that many days ago *and*, if
  it was revoked, the revocation is also older than the window, so a
  recent revocation record is never deleted early.
* Notification outbox -- ``--outbox-days`` /
  ``EDUASSESS_RETENTION_OUTBOX_DAYS`` (default 90): rows created
  more than that many days ago, whatever their status (a row still
  pending after 90 days is stale; the dry-run output shows the count
  before anything is removed). Outbox rows hold recipient addresses,
  so this is also the PII-retention control for them.
* Audit log -- ``--audit-days`` / ``EDUASSESS_RETENTION_AUDIT_DAYS``
  (default 365): rows created more than that many days ago. Audit
  history is evidence; think before shortening this.

Example (cron, weekly)::

    python manage.py purge_expired            # report only
    python manage.py purge_expired --apply    # actually delete
"""
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q
from django.utils import timezone

from ...models import AuditLog, GuardianAccessLink, NotificationOutbox

# (option dest, setting name, default days, label)
RETENTION = (
    ("guardian_days", "EDUASSESS_RETENTION_GUARDIAN_DAYS", 30,
     "guardian links"),
    ("outbox_days", "EDUASSESS_RETENTION_OUTBOX_DAYS", 90,
     "notification outbox rows"),
    ("audit_days", "EDUASSESS_RETENTION_AUDIT_DAYS", 365,
     "audit log rows"),
)


def retention_days(override, setting_name, default):
    """Effective retention days: CLI override, else setting, else default."""
    value = override
    if value is None:
        value = getattr(settings, setting_name, default)
    try:
        days = int(value)
    except (TypeError, ValueError):
        raise CommandError(
            f"{setting_name} must be an integer number of days "
            f"(0 = keep forever), got {value!r}"
        )
    if days < 0:
        raise CommandError(
            f"retention days must not be negative (0 = keep forever), "
            f"got {days} for {setting_name}"
        )
    return days


class Command(BaseCommand):
    help = (
        "Delete expired/revoked guardian links, old notification "
        "outbox rows and old audit rows past their retention windows. "
        "Dry-run (report only) unless --apply is passed."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--apply", action="store_true",
            help="Actually delete. Without this flag the command only "
                 "reports what would be deleted (dry-run).",
        )
        parser.add_argument(
            "--dry-run", action="store_true",
            help="Report only, delete nothing (the default).",
        )
        parser.add_argument(
            "--guardian-days", type=int, default=None,
            help="Days after expiry/revocation before a guardian link "
                 "is purged (default: EDUASSESS_RETENTION_GUARDIAN_DAYS "
                 "setting, else 30; 0 = keep forever).",
        )
        parser.add_argument(
            "--outbox-days", type=int, default=None,
            help="Days after creation before an outbox row is purged "
                 "(default: EDUASSESS_RETENTION_OUTBOX_DAYS setting, "
                 "else 90; 0 = keep forever).",
        )
        parser.add_argument(
            "--audit-days", type=int, default=None,
            help="Days after creation before an audit row is purged "
                 "(default: EDUASSESS_RETENTION_AUDIT_DAYS setting, "
                 "else 365; 0 = keep forever).",
        )

    def _querysets(self, now, days_by_dest):
        querysets = {}
        guardian_days = days_by_dest["guardian_days"]
        if guardian_days:
            cutoff = now - timedelta(days=guardian_days)
            querysets["guardian_days"] = GuardianAccessLink.objects.filter(
                expires_at__lt=cutoff,
            ).filter(
                Q(revoked_at__isnull=True) | Q(revoked_at__lt=cutoff)
            )
        outbox_days = days_by_dest["outbox_days"]
        if outbox_days:
            querysets["outbox_days"] = NotificationOutbox.objects.filter(
                created_at__lt=now - timedelta(days=outbox_days)
            )
        audit_days = days_by_dest["audit_days"]
        if audit_days:
            querysets["audit_days"] = AuditLog.objects.filter(
                created_at__lt=now - timedelta(days=audit_days)
            )
        return querysets

    def handle(self, *args, **options):
        if options["apply"] and options["dry_run"]:
            raise CommandError("pass only one of --apply and --dry-run")
        apply = options["apply"]
        days_by_dest = {
            dest: retention_days(options[dest], setting_name, default)
            for dest, setting_name, default, _label in RETENTION
        }
        querysets = self._querysets(timezone.now(), days_by_dest)

        total = 0
        for dest, setting_name, _default, label in RETENTION:
            days = days_by_dest[dest]
            if not days:
                self.stdout.write(
                    f"{label}: keeping forever ({setting_name}=0), "
                    "0 to purge"
                )
                continue
            queryset = querysets[dest]
            count = queryset.count()
            total += count
            verb = "deleted" if apply else "would delete"
            self.stdout.write(
                f"{label}: {verb} {count} row(s) older than "
                f"{days} day(s)"
            )
            if apply and count:
                queryset.delete()
        if apply:
            self.stdout.write(f"Done: deleted {total} row(s) in total.")
        else:
            self.stdout.write(
                f"Dry run: {total} row(s) would be deleted. "
                "Re-run with --apply to delete them."
            )
