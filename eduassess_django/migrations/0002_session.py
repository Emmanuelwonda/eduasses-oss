# Hand-written migration: add academic session (e.g. "2026/2027") to
# Score and CommentApproval. Existing rows get session="" (unspecified),
# which is exactly how pre-v0.3 queries behave by default.
# Verified with: python -m django makemigrations eduassess_django --check --dry-run
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("eduassess_django", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="commentapproval",
            name="session",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.AddField(
            model_name="score",
            name="session",
            field=models.CharField(blank=True, default="", max_length=20),
        ),
        migrations.AlterModelOptions(
            name="score",
            options={
                "ordering": [
                    "student__full_name", "subject__name", "session", "term",
                ]
            },
        ),
        migrations.AlterUniqueTogether(
            name="score",
            unique_together={("student", "subject", "term", "session")},
        ),
    ]
