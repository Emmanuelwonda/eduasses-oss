# Hand-written migration: school settings singleton (v0.7).
# Adds SchoolSettings only. With no row, services fall back to the
# EDUASSESS_* Django settings and then the core defaults, so existing
# installations see no behaviour change from migrating.
# Verified with: python -m django makemigrations eduassess_django --check --dry-run
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("eduassess_django", "0005_guardian_api_outbox"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="SchoolSettings",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("ca_weight", models.FloatField(default=40.0)),
                ("exam_weight", models.FloatField(default=60.0)),
                ("ca_max", models.FloatField(default=40.0)),
                ("exam_max", models.FloatField(default=60.0)),
                ("grade_bands", models.JSONField(blank=True, default=list, help_text='[{"label": "A", "minimum": 70, "maximum": 100}, ...], highest band first. Empty = core example bands.')),
                ("domain_traits", models.JSONField(blank=True, default=dict, help_text='{"affective": [...], "psychomotor": [...]}. Empty = EDUASSESS_DOMAIN_TRAITS setting / core examples.')),
                ("promotion_rules", models.JSONField(blank=True, default=dict, help_text='{"min_average": 40, "max_failed_subjects": 2, "pass_mark": 40, "core_subjects": [...], "core_pass_mark": 40}. Empty = EDUASSESS_PROMOTION_RULES setting / core defaults.')),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("updated_by", models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name="eduassess_school_settings", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "verbose_name": "school settings",
                "verbose_name_plural": "school settings",
            },
        ),
    ]
