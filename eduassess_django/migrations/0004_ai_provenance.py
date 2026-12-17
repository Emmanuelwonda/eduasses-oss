# Hand-written migration: AI provenance/usage (v0.5).
# Adds prompt_version/style/language and provider-reported usage
# fields to CommentApproval. Null usage = provider reported none.
# Verified with: python -m django makemigrations eduassess_django --check --dry-run
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("eduassess_django", "0003_report_domains"),
    ]

    operations = [
        migrations.AddField(
            model_name="commentapproval",
            name="prompt_version",
            field=models.CharField(blank=True, default="", max_length=100),
        ),
        migrations.AddField(
            model_name="commentapproval",
            name="style",
            field=models.CharField(default="encouraging", max_length=20),
        ),
        migrations.AddField(
            model_name="commentapproval",
            name="language",
            field=models.CharField(default="en", max_length=20),
        ),
        migrations.AddField(
            model_name="commentapproval",
            name="prompt_tokens",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="commentapproval",
            name="completion_tokens",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="commentapproval",
            name="total_tokens",
            field=models.PositiveIntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name="commentapproval",
            name="cost_usd",
            field=models.FloatField(
                blank=True,
                help_text="Only when the provider itself reports a cost.",
                null=True,
            ),
        ),
    ]
