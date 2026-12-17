# Hand-written migration: hot-path database indexes (v0.8).
# Index-only; no data or behaviour change. GuardianAccessLink.token_hash
# and ApiKey.key_hash are already unique (hence indexed), and the
# attendance/domain/remark/promotion unique_together constraints already
# lead with (student, term, session), so those need no extra index.
# Verified with: python -m django makemigrations eduassess_django --check --dry-run
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("eduassess_django", "0007_branding_layout"),
    ]

    operations = [
        migrations.AddIndex(
            model_name="student",
            index=models.Index(fields=["school_class", "is_active"], name="edu_student_class_active_idx"),
        ),
        migrations.AddIndex(
            model_name="score",
            index=models.Index(fields=["student", "term", "session"], name="edu_score_student_period_idx"),
        ),
        migrations.AddIndex(
            model_name="score",
            index=models.Index(fields=["session", "term", "subject"], name="edu_score_period_subject_idx"),
        ),
        migrations.AddIndex(
            model_name="commentapproval",
            index=models.Index(fields=["status", "term", "session"], name="edu_comment_status_period_idx"),
        ),
        migrations.AddIndex(
            model_name="commentapproval",
            index=models.Index(fields=["student", "term", "session", "status"], name="edu_comment_student_period_idx"),
        ),
        migrations.AddIndex(
            model_name="auditlog",
            index=models.Index(fields=["action", "-created_at"], name="edu_audit_action_created_idx"),
        ),
        migrations.AddIndex(
            model_name="auditlog",
            index=models.Index(fields=["-created_at", "-id"], name="edu_audit_created_idx"),
        ),
        migrations.AddIndex(
            model_name="guardianaccesslink",
            index=models.Index(fields=["student", "-created_at"], name="edu_guardian_student_idx"),
        ),
        migrations.AddIndex(
            model_name="guardianaccesslink",
            index=models.Index(fields=["expires_at", "revoked_at"], name="edu_guardian_expiry_idx"),
        ),
        migrations.AddIndex(
            model_name="notificationoutbox",
            index=models.Index(fields=["status", "created_at"], name="edu_outbox_status_created_idx"),
        ),
    ]
