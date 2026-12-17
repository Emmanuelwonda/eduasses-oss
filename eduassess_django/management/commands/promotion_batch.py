"""Apply a class promotion batch from the command line (v1.2).

Dry-run by default: the engine decisions and what would happen are
printed and nothing is written (no drafts, no finalization, no class
moves, no records, no audit). ``--apply`` confirms the batch:
decisions are finalized, promoted students move to
``--target-class-id``, not-promoted students stay, and one
``PromotionRecord`` per student makes re-runs idempotent.

Finalizing needs an authorised user
(``services.can_finalize_promotion`` refuses anonymous/system
actors, and the approver group when configured), so ``--apply``
requires ``--username`` naming that staff/approver user. There are
no CLI overrides: ``review`` decisions are skipped and reported --
resolve them on the promotion batch page, where the mandatory
override reason is recorded.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError

from ...promotion_batch import apply_promotion_batch


class Command(BaseCommand):
    help = (
        "Preview/apply a class promotion batch. Dry-run (writes "
        "nothing) unless --apply is passed; --apply requires "
        "--username of a user who may finalize promotions."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--class-id", type=int, required=True,
            help="Database ID of the class being promoted.",
        )
        parser.add_argument(
            "--target-class-id", type=int, required=True,
            help="Database ID of the class promoted students move to.",
        )
        parser.add_argument(
            "--term", required=True, help='Term label, e.g. "Term 3".'
        )
        parser.add_argument(
            "--session", default="",
            help='Session label, e.g. "2026/2027" (blank = unspecified).',
        )
        parser.add_argument(
            "--username", default="",
            help="Staff/approver username finalizing the batch. "
                 "Required with --apply; optional for a dry run "
                 "(used for the finalize-permission check).",
        )
        parser.add_argument(
            "--apply", action="store_true",
            help="Actually finalize and apply. Without this flag the "
                 "command only reports (dry-run).",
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
                "--apply requires --username naming the staff/approver "
                "user who finalizes the batch (finalization is never "
                "anonymous)"
            )
        try:
            report = apply_promotion_batch(
                options["class_id"], options["term"], options["session"],
                options["target_class_id"], actor=actor,
                dry_run=not options["apply"],
            )
        except (ValueError, PermissionError) as exc:
            raise CommandError(str(exc)) from exc
        counts = report["counts"]
        period = f"{report['session']} {report['term']}".strip()
        if report["dry_run"]:
            self.stdout.write(
                f"Dry run for {report['class_name']} -> "
                f"{report['target_class_name']} ({period}): "
                f"{counts['would_apply']} would be applied "
                f"({counts['promoted']} promoted, "
                f"{counts['not_promoted']} not promoted), "
                f"{counts['skipped']} skipped. Nothing was written."
            )
            if report["finalize_refusal"]:
                self.stdout.write(
                    "Applying would be refused for this actor: "
                    + report["finalize_refusal"]
                )
        else:
            self.stdout.write(
                f"{report['class_name']} -> "
                f"{report['target_class_name']} ({period}): "
                f"{counts['applied']} applied "
                f"({counts['promoted']} promoted, "
                f"{counts['not_promoted']} not promoted), "
                f"{counts['skipped']} skipped."
            )
        for outcome in report["outcomes"]:
            line = (
                f"  {outcome['status']} {outcome['student_id']} "
                f"{outcome['name']}: engine="
                f"{outcome['engine_decision']} final="
                f"{outcome['final_decision']}"
            )
            if outcome["overridden"]:
                line += f" (override: {outcome['override_reason']})"
            self.stdout.write(line)
