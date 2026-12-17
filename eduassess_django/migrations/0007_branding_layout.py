# Hand-written migration: school branding + report layout (v0.8).
# Adds branding/layout fields to the SchoolSettings singleton only.
# Defaults (blank text, #1a5276, classic layout, all sections shown)
# preserve pre-v0.8 rendering; blank fields fall back to the
# EDUASSESS_BRANDING / EDUASSESS_REPORT_LAYOUT Django settings dicts
# and then the core defaults (services.effective_branding /
# effective_layout).
# Verified with: python -m django makemigrations eduassess_django --check --dry-run
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("eduassess_django", "0006_school_settings"),
    ]

    operations = [
        migrations.AddField(
            model_name="schoolsettings",
            name="school_name",
            field=models.CharField(blank=True, default="", help_text="Printed on report cards. Blank = EDUASSESS_SCHOOL_NAME setting / branding dict / 'School'.", max_length=120),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="motto",
            field=models.CharField(blank=True, default="", max_length=200),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="address",
            field=models.CharField(blank=True, default="", max_length=300),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="primary_colour",
            field=models.CharField(default="#1a5276", help_text="Hex colour for report/dashboard headers, e.g. #1a5276.", max_length=20),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="logo_url",
            field=models.CharField(blank=True, default="", help_text="http(s) URL or relative path of the school logo (optional). The image is referenced, never fetched or stored.", max_length=2048),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="report_layout",
            field=models.CharField(choices=[("classic", "Classic"), ("compact", "Compact")], default="classic", max_length=20),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="show_domains",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="show_attendance",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="show_remarks",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="show_promotion",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="show_position",
            field=models.BooleanField(default=True),
        ),
        migrations.AddField(
            model_name="schoolsettings",
            name="report_footer_text",
            field=models.CharField(blank=True, default="", help_text="Optional line printed at the foot of report cards.", max_length=300),
        ),
    ]
