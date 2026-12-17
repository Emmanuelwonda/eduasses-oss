"""App configuration for the EduAssess Django layer."""
from django.apps import AppConfig


class EduAssessDjangoConfig(AppConfig):
    """Django app config; discovered automatically by Django >= 3.2."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "eduassess_django"
    label = "eduassess_django"
    verbose_name = "EduAssess"

    def ready(self):
        # v0.8 cache invalidation: any Score save/delete (admin edits
        # included, not just import/grid) bumps the broadsheet/
        # analytics cache version. Student changes (class move,
        # deactivation) and school-settings saves change those
        # aggregates too. Handlers never raise -- bump_cache_version
        # swallows cache-backend failures -- and bulk_create/bulk_update
        # (which emit no signals) are not used by this app; the service
        # layer also bumps explicitly after import/grid/backup/settings.
        from django.db.models.signals import post_delete, post_save

        from . import services
        from .models import (
            AssessmentComponent, ComponentScore, SchoolSettings, Score,
            Student, Subject,
        )

        def _bump(sender, instance, **kwargs):
            if kwargs.get("raw"):
                return
            services.bump_cache_version()

        # v1.5: component configuration/scores and subject credit
        # units change derived CA/GPA aggregates too.
        for model in (
            Score, Student, SchoolSettings, AssessmentComponent,
            ComponentScore, Subject,
        ):
            post_save.connect(
                _bump, sender=model,
                dispatch_uid=f"eduassess-cache-bump-save-{model.__name__}",
            )
            post_delete.connect(
                _bump, sender=model,
                dispatch_uid=f"eduassess-cache-bump-delete-{model.__name__}",
            )
