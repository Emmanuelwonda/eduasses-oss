# Hand-written migration: teacher scope assignments (v1.1).
# Additive only: one new table. Assignments restrict nobody until the
# host enables EDUASSESS_ENFORCE_TEACHER_SCOPE (default off).
# Verified with: python -m django makemigrations eduassess_django --check --dry-run
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):

    dependencies = [
        ("eduassess_django", "0008_indexes"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.CreateModel(
            name="TeacherAssignment",
            fields=[
                ("id", models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name="ID")),
                ("created_at", models.DateTimeField(auto_now_add=True)),
                ("updated_at", models.DateTimeField(auto_now=True)),
                ("school_class", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="teacher_assignments", to="eduassess_django.schoolclass")),
                ("subject", models.ForeignKey(blank=True, help_text="Blank = the whole class (all subjects).", null=True, on_delete=django.db.models.deletion.CASCADE, related_name="teacher_assignments", to="eduassess_django.subject")),
                ("user", models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name="eduassess_teacher_assignments", to=settings.AUTH_USER_MODEL)),
            ],
            options={
                "ordering": ["user__username", "school_class__name", "subject__name"],
                "indexes": [
                    models.Index(fields=["user", "school_class"], name="edu_teacher_assign_user_idx"),
                    models.Index(fields=["school_class", "subject"], name="edu_teacher_assign_class_idx"),
                ],
                "constraints": [
                    models.UniqueConstraint(fields=("user", "school_class", "subject"), name="edu_teacher_assignment_unique"),
                    models.UniqueConstraint(condition=models.Q(("subject__isnull", True)), fields=("user", "school_class"), name="edu_teacher_assignment_whole_unique"),
                ],
            },
        ),
    ]
