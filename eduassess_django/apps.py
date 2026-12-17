"""App configuration for the EduAssess Django layer."""
from django.apps import AppConfig


class EduAssessDjangoConfig(AppConfig):
    """Django app config; discovered automatically by Django >= 3.2."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "eduassess_django"
    label = "eduassess_django"
    verbose_name = "EduAssess"
