# Hand-written migration: report-card completeness (v0.4).
# Adds Attendance, DomainRating, Remark, PromotionDecision and
# CommentApproval.generated_by (separation-of-duties support).
# Verified with: python -m django makemigrations eduassess_django --check --dry-run
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("eduassess_django", "0002_session"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name="commentapproval",
            name="generated_by",
            field=models.ForeignKey(
                blank=True,
                help_text=(
                    "Staff user who requested the suggestion. Used by the "
                    "optional separation-of-duties rule: the generator "
                    "cannot approve their own comment."
                ),
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="eduassess_generated_comments",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.CreateModel(
            name="Attendance",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("term", models.CharField(default="Term 1", max_length=50)),
                ("session", models.CharField(blank=True, default="", max_length=20)),
                ("days_present", models.PositiveIntegerField()),
                ("days_absent", models.PositiveIntegerField()),
                ("total_days", models.PositiveIntegerField(help_text="Days school was open; must be >= present + absent.")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("recorded_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="eduassess_attendance_records", to=settings.AUTH_USER_MODEL)),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="attendance_records", to="eduassess_django.student")),
            ],
            options={
                "verbose_name_plural": "attendance",
                "ordering": ["student__full_name", "session", "term"],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(("total_days__gt", 0)), name="eduassess_attendance_total_positive"),
                    models.CheckConstraint(condition=models.Q(("days_present__lte", models.F("total_days")), ("days_absent__lte", models.F("total_days"))), name="eduassess_attendance_within_total"),
                ],
                "unique_together": {("student", "term", "session")},
            },
        ),
        migrations.CreateModel(
            name="DomainRating",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("term", models.CharField(default="Term 1", max_length=50)),
                ("session", models.CharField(blank=True, default="", max_length=20)),
                ("domain", models.CharField(choices=[("affective", "Affective"), ("psychomotor", "Psychomotor")], max_length=20)),
                ("trait", models.CharField(max_length=100)),
                ("rating", models.PositiveSmallIntegerField(help_text="Whole number from 1 (lowest) to 5 (highest).")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("rated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="eduassess_domain_ratings", to=settings.AUTH_USER_MODEL)),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="domain_ratings", to="eduassess_django.student")),
            ],
            options={
                "ordering": ["student__full_name", "session", "term", "domain", "trait"],
                "constraints": [
                    models.CheckConstraint(condition=models.Q(("rating__gte", 1), ("rating__lte", 5)), name="eduassess_domain_rating_1_to_5"),
                ],
                "unique_together": {("student", "term", "session", "domain", "trait")},
            },
        ),
        migrations.CreateModel(
            name="PromotionDecision",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("term", models.CharField(default="Term 1", max_length=50)),
                ("session", models.CharField(blank=True, default="", max_length=20)),
                ("decision", models.CharField(choices=[("promoted", "Promoted"), ("not_promoted", "Not promoted"), ("review", "Review required")], max_length=20)),
                ("reasons", models.JSONField(blank=True, default=list)),
                ("average", models.FloatField(blank=True, null=True)),
                ("failed_subjects", models.JSONField(blank=True, default=list)),
                ("finalized", models.BooleanField(default=False)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("finalized_at", models.DateTimeField(blank=True, null=True)),
                ("decided_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="eduassess_promotion_decisions", to=settings.AUTH_USER_MODEL)),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="promotion_decisions", to="eduassess_django.student")),
            ],
            options={
                "ordering": ["student__full_name", "session", "term"],
                "unique_together": {("student", "term", "session")},
            },
        ),
        migrations.CreateModel(
            name="Remark",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("term", models.CharField(default="Term 1", max_length=50)),
                ("session", models.CharField(blank=True, default="", max_length=20)),
                ("role", models.CharField(choices=[("class_teacher", "Class teacher"), ("principal", "Principal")], max_length=20)),
                ("text", models.TextField()),
                ("author_label", models.CharField(help_text="Display name printed with the remark, e.g. 'Mrs A. Bello'.", max_length=200)),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("author", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="eduassess_remarks", to=settings.AUTH_USER_MODEL)),
                ("student", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="remarks", to="eduassess_django.student")),
            ],
            options={
                "ordering": ["student__full_name", "session", "term", "role"],
                "unique_together": {("student", "term", "session", "role")},
            },
        ),
    ]
