"""v0.8 Django layer: branding/layout, indexes, caching, deployment,
accessibility/i18n scaffolding.

Runs without Django installed (like earlier Django tests):
source-level assertions for models/migrations/forms/views/templates/
deployment files, plus direct tests of the pure helpers (branding/
layout validation and resolution defaults, contrast warning, cache
key/version helpers with a fake cache backend). Live Django behaviour
(makemigrations --check, query counts, page rendering) is verified by
the Django smoke run, not here.
"""
import importlib.util
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"
HAS_BRANDING = importlib.util.find_spec("eduassess.branding") is not None

INDEX_NAMES = (
    "edu_student_class_active_idx",
    "edu_score_student_period_idx",
    "edu_score_period_subject_idx",
    "edu_comment_status_period_idx",
    "edu_comment_student_period_idx",
    "edu_audit_action_created_idx",
    "edu_audit_created_idx",
    "edu_guardian_student_idx",
    "edu_guardian_expiry_idx",
    "edu_outbox_status_created_idx",
)
BRANDING_LAYOUT_FIELDS = (
    "school_name", "motto", "address", "primary_colour", "logo_url",
    "report_layout", "show_domains", "show_attendance", "show_remarks",
    "show_promotion", "show_position", "report_footer_text",
)


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


def read_root(*parts):
    return ROOT.joinpath(*parts).read_text(encoding="utf-8")


class FakeCache:
    """Minimal Django-cache stand-in (incr raises ValueError if absent,
    like Django's backends)."""

    def __init__(self):
        self.store = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, timeout=None):
        self.store[key] = value

    def add(self, key, value, timeout=None):
        if key in self.store:
            return False
        self.store[key] = value
        return True

    def incr(self, key):
        if key not in self.store:
            raise ValueError("key does not exist")
        self.store[key] += 1
        return self.store[key]


class ModelAndMigrationTests(unittest.TestCase):
    def test_school_settings_branding_layout_fields(self):
        source = read("models.py")
        for field in BRANDING_LAYOUT_FIELDS:
            self.assertIn(f"{field} = models.", source, field)
        self.assertIn('default="#1a5276"', source)
        self.assertIn('choices=[("classic", "Classic"), ("compact", "Compact")]',
                      source)
        # Model clean validates branding/layout via services.
        self.assertIn('"primary_colour": self.primary_colour', source)
        self.assertIn('"report_layout": self.report_layout', source)

    def test_migration_0007_branding_layout(self):
        source = read("migrations", "0007_branding_layout.py")
        self.assertIn('"0006_school_settings"', source)
        self.assertEqual(source.count("migrations.AddField("),
                         len(BRANDING_LAYOUT_FIELDS))
        for field in BRANDING_LAYOUT_FIELDS:
            self.assertIn(f'name="{field}"', source, field)
        self.assertIn('model_name="schoolsettings"', source)

    def test_indexes_in_models_and_migration_0008(self):
        models = read("models.py")
        migration = read("migrations", "0008_indexes.py")
        self.assertIn('"0007_branding_layout"', migration)
        self.assertEqual(migration.count("migrations.AddIndex("),
                         len(INDEX_NAMES))
        for name in INDEX_NAMES:
            self.assertIn(f'name="{name}"', models, name)
            self.assertIn(f'name="{name}"', migration, name)
        # Hot-path field combinations, not just names.
        for fields in (
            'fields=["student", "term", "session"]',
            'fields=["session", "term", "subject"]',
            'fields=["action", "-created_at"]',
            'fields=["status", "term", "session"]',
            'fields=["status", "created_at"]',
        ):
            self.assertIn(fields, models, fields)
            self.assertIn(fields, migration, fields)
        # Guardian token lookup is already unique-indexed; say so.
        self.assertIn("token_hash is unique", models)


class BrandingLayoutServiceTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import services

        self.services = services

    def test_service_functions_exist(self):
        source = read("services.py")
        for name in ("branding_layout_errors", "clean_branding_layout",
                     "effective_branding", "effective_layout",
                     "branding_to_dict", "layout_to_dict",
                     "branding_contrast_warning", "branding_text_colour",
                     "cache_version", "bump_cache_version", "cache_key",
                     "cached_broadsheet", "cached_subject_analytics"):
            self.assertIn(f"def {name}(", source, name)
        for setting in ("EDUASSESS_BRANDING", "EDUASSESS_REPORT_LAYOUT",
                        "EDUASSESS_CACHE_TIMEOUT"):
            self.assertIn(setting, source, setting)

    def test_effective_defaults_without_django(self):
        branding = self.services.effective_branding()
        self.assertEqual(branding.name, "School")
        self.assertEqual(branding.primary_colour, "#1a5276")
        self.assertEqual(branding.logo_url, "")
        layout = self.services.effective_layout()
        self.assertEqual(layout.layout, "classic")
        for field in ("show_domains", "show_attendance", "show_remarks",
                      "show_promotion", "show_position"):
            self.assertTrue(getattr(layout, field), field)
        self.assertEqual(layout.footer_text, "")

    @unittest.skipUnless(HAS_BRANDING, "core eduassess.branding absent")
    def test_validation_via_core_classes(self):
        errors = self.services.branding_layout_errors({
            "school_name": "x" * 121,
            "primary_colour": "red",
            "logo_url": "javascript:alert(1)",
            "report_layout": "wide",
            "show_domains": "yes",
        })
        for field in ("school_name", "primary_colour", "logo_url",
                      "report_layout", "show_domains"):
            self.assertIn(field, errors, field)
        # Valid values, incl. relative logo path and compact layout.
        self.assertEqual(self.services.branding_layout_errors({
            "school_name": "Synthetic School",
            "primary_colour": "#AABBCC",
            "logo_url": "/static/logo.png",
            "report_layout": "compact",
            "show_position": False,
        }), {})
        # Protocol-relative and credentialed logo URLs are rejected.
        for bad_logo in ("//evil.example/logo.png",
                         "https://user:pass@example.com/logo.png"):
            self.assertIn(
                "logo_url",
                self.services.branding_layout_errors(
                    {"logo_url": bad_logo}),
                bad_logo,
            )

    def test_clean_branding_layout_normalises(self):
        cleaned = self.services.clean_branding_layout({
            "school_name": "  Synthetic School  ",
            "primary_colour": "#AABBCC",
            "report_layout": "COMPACT",
            "show_domains": False,
        })
        self.assertEqual(cleaned["school_name"], "Synthetic School")
        self.assertEqual(cleaned["primary_colour"], "#aabbcc")
        self.assertEqual(cleaned["report_layout"], "compact")
        self.assertFalse(cleaned["show_domains"])
        self.assertTrue(cleaned["show_attendance"])  # default filled
        with self.assertRaises(ValueError):
            self.services.clean_branding_layout(
                {"primary_colour": "not-a-colour"})

    def test_school_settings_clean_includes_branding_only_when_given(self):
        # Pre-v0.8 payload (old backup): branding keys absent, so a
        # restore leaves stored branding untouched.
        cleaned = self.services.clean_school_settings(
            {"ca_weight": 40, "exam_weight": 60})
        self.assertNotIn("school_name", cleaned)
        # With branding supplied it is validated and normalised.
        cleaned = self.services.clean_school_settings({
            "ca_weight": 40, "exam_weight": 60,
            "school_name": "Synthetic School",
            "primary_colour": "#112233",
        })
        self.assertEqual(cleaned["school_name"], "Synthetic School")
        self.assertEqual(cleaned["primary_colour"], "#112233")
        errors = self.services.school_settings_errors(
            {"primary_colour": "blue"})
        self.assertIn("primary_colour", errors)

    @unittest.skipUnless(HAS_BRANDING, "core eduassess.branding absent")
    def test_contrast_warning_and_text_colour(self):
        warning = self.services.branding_contrast_warning("#ffffff")
        self.assertIsNotNone(warning)
        self.assertIn("contrast", warning.lower())
        self.assertIsNone(
            self.services.branding_contrast_warning("#1a5276"))
        # Invalid colour: message, not an exception (settings page).
        self.assertIsNotNone(
            self.services.branding_contrast_warning("red"))
        self.assertEqual(
            self.services.branding_text_colour("#ffffff"), "#000000")
        self.assertEqual(
            self.services.branding_text_colour("#1a5276"), "#ffffff")


class CacheHelperTests(unittest.TestCase):
    def setUp(self):
        from eduassess_django import services

        self.services = services
        self.cache = FakeCache()

    def test_version_and_bump(self):
        self.assertEqual(self.services.cache_version(self.cache), 1)
        self.assertEqual(self.services.bump_cache_version(self.cache), 2)
        self.assertEqual(self.services.bump_cache_version(self.cache), 3)
        self.assertEqual(self.services.cache_version(self.cache), 3)
        # First bump on a fresh cache starts at 2 (version-1 entries
        # written before any bump are stale).
        fresh = FakeCache()
        self.assertEqual(self.services.bump_cache_version(fresh), 2)

    def test_cache_key_versioned_and_hashed(self):
        key_v1 = self.services.cache_key(
            "broadsheet", "Term 1", "2026/2027", None, version=1)
        key_v2 = self.services.cache_key(
            "broadsheet", "Term 1", "2026/2027", None, version=2)
        self.assertNotEqual(key_v1, key_v2)
        self.assertIn(":v1:", key_v1)
        # Period labels with spaces/slashes never appear raw in keys.
        self.assertNotIn(" ", key_v1)
        self.assertNotIn("2026/2027", key_v1)
        # Class cohort is a different entry.
        self.assertNotEqual(
            key_v1,
            self.services.cache_key(
                "broadsheet", "Term 1", "2026/2027", 7, version=1),
        )

    def test_cached_broadsheet_hit_and_invalidation(self):
        calls = {"ranked": 0}
        original_ranked = self.services.ranked_results
        original_sheet = self.services.get_broadsheet
        self.services.ranked_results = (
            lambda term, school_class_id=None, session="": (
                calls.__setitem__("ranked", calls["ranked"] + 1) or []
            )
        )
        self.services.get_broadsheet = (
            lambda results: {"subjects": [], "rows": [],
                             "call": calls["ranked"]}
        )
        try:
            first = self.services.cached_broadsheet(
                "Term 1", session="2026/2027", cache=self.cache)
            second = self.services.cached_broadsheet(
                "Term 1", session="2026/2027", cache=self.cache)
            self.assertEqual(first, second)
            self.assertEqual(calls["ranked"], 1)  # second was a hit
            self.services.bump_cache_version(self.cache)
            third = self.services.cached_broadsheet(
                "Term 1", session="2026/2027", cache=self.cache)
            self.assertEqual(calls["ranked"], 2)  # recomputed
            self.assertEqual(third["call"], 2)
        finally:
            self.services.ranked_results = original_ranked
            self.services.get_broadsheet = original_sheet

    def test_invalidation_wiring(self):
        services = read("services.py")
        # Explicit bumps: import, grid save, backup restore, settings.
        self.assertGreaterEqual(services.count("bump_cache_version()"), 4)
        apps = read("apps.py")
        self.assertIn("post_save.connect", apps)
        self.assertIn("post_delete.connect", apps)
        for model in ("Score", "Student", "SchoolSettings"):
            self.assertIn(model, apps)
        views = read("views.py")
        self.assertIn("services.cached_broadsheet(", views)
        self.assertIn("services.cached_subject_analytics(", views)


class ViewFormTemplateTests(unittest.TestCase):
    def test_settings_form_branding_layout_fields(self):
        source = read("forms.py")
        for field in BRANDING_LAYOUT_FIELDS:
            self.assertIn(f"{field} = forms.", source, field)
        self.assertIn('choices=[("classic", "Classic"), '
                      '("compact", "Compact")]', source)

    def test_views_apply_branding_layout(self):
        source = read("views.py")
        for marker in ("def _branding(", "def _layout(",
                       "def _branding_context(",
                       "services.effective_branding()",
                       "services.effective_layout()",
                       "services.branding_contrast_warning(",
                       '"contrast_warning": contrast_warning',
                       'kwargs["branding"] = _branding()',
                       'kwargs["layout"] = _layout()'):
            self.assertIn(marker, source, marker)
        # Bulk ZIP passthrough lives in services.
        services = read("services.py")
        self.assertIn("def build_bulk_zip(", services)
        self.assertIn('kwargs["branding"] = branding', services)
        self.assertIn('kwargs["layout"] = layout', services)
        # Backup export carries branding/layout (not secret).
        self.assertIn('"school_name": settings_row.school_name', services)
        self.assertIn('"report_layout": settings_row.report_layout',
                      services)

    def test_prefetch_and_select_related(self):
        services = read("services.py")
        self.assertIn("prefetch_related(", services)
        self.assertIn("Prefetch(", services)
        self.assertIn("_prefetched_objects_cache", services)
        self.assertIn('"student", "student__school_class"', services)
        views = read("views.py")
        self.assertIn('select_related("teacher", "generated_by")', views)
        self.assertIn('select_related("student", "created_by")', views)
        self.assertIn('select_related("created_by")', views)

    def test_template_a11y_and_i18n_markers(self):
        base = read("templates", "eduassess_django", "base.html")
        for marker in ("{% load i18n %}", "get_current_language",
                       "lang=\"{{ LANGUAGE_CODE|default:'en' }}\"",
                       'class="skip-link" href="#main"',
                       '<main id="main" tabindex="-1">',
                       "aria-label=", ":focus-visible",
                       '{% trans "Dashboard" %}'):
            self.assertIn(marker, base, marker)
        guardian = read(
            "templates", "eduassess_django", "guardian_report.html")
        for marker in ("{% load i18n %}", 'class="skip-link"',
                       '<main id="main"', "_branding_header.html",
                       "layout.show_position != False",
                       "layout.show_attendance != False",
                       "layout.show_domains != False",
                       "layout.footer_text"):
            self.assertIn(marker, guardian, marker)
        header = read(
            "templates", "eduassess_django", "_branding_header.html")
        self.assertIn("branding.logo_url", header)
        self.assertIn('alt="{{ school_name }}', header)
        self.assertIn("branding.primary_colour", header)
        # No |safe on branding values (autoescaping must apply).
        self.assertNotIn("|safe", header)
        dashboard = read("templates", "eduassess_django", "dashboard.html")
        self.assertIn("_branding_header.html", dashboard)
        self.assertIn("{% load i18n %}", dashboard)
        settings_page = read(
            "templates", "eduassess_django", "school_settings.html")
        self.assertIn("contrast_warning", settings_page)
        self.assertIn('role="status"', settings_page)
        self.assertIn('role="alert"', settings_page)

    def test_locale_stub_covers_template_msgids(self):
        po_path = (DJANGO / "locale" / "en" / "LC_MESSAGES" / "django.po")
        self.assertTrue(po_path.exists())
        po = po_path.read_text(encoding="utf-8")
        self.assertIn("English ships today", po)
        msgids = set()
        for template in (DJANGO / "templates").rglob("*.html"):
            text = template.read_text(encoding="utf-8")
            for match in re.finditer(
                    r"""\{% trans (?:"([^"]*)"|'([^']*)') %\}""", text):
                msgids.add(match.group(1) or match.group(2))
        self.assertTrue(msgids)
        for msgid in msgids:
            escaped = msgid.replace("\\", "\\\\").replace('"', '\\"')
            self.assertIn(f'msgid "{escaped}"', po, msgid)


class DeploymentTests(unittest.TestCase):
    def test_dockerfile(self):
        dockerfile = read_root("Dockerfile")
        for marker in ("FROM python:3.12-slim", "USER eduassess",
                       'pip install --no-cache-dir ".[django,deploy]"',
                       "collectstatic", "HEALTHCHECK",
                       "deploy/healthcheck.py",
                       "demo_project.production_settings",
                       "gunicorn demo_project.wsgi:application",
                       'VOLUME ["/data"]'):
            self.assertIn(marker, dockerfile, marker)
        # No real-looking secret baked in; only the labelled
        # collectstatic throwaway.
        self.assertIn("build-only-collectstatic-not-a-real-secret",
                      dockerfile)
        self.assertNotIn("DJANGO_SECRET_KEY=change-me", dockerfile)

    def test_compose_and_dockerignore(self):
        compose = read_root("docker-compose.yml")
        self.assertIn("change-me-generate-a-real-secret-key", compose)
        self.assertIn("eduassess-data:/data", compose)
        self.assertIn("demo", compose.lower())
        self.assertIn("never commit a real secret", compose.lower())
        dockerignore = read_root(".dockerignore")
        for marker in (".git", ".env", "*.sqlite3", "__pycache__"):
            self.assertIn(marker, dockerignore, marker)

    def test_pyproject_deploy_extra(self):
        pyproject = read_root("pyproject.toml")
        self.assertIn('deploy = ["gunicorn>=21.2"]', pyproject)
        self.assertIn('django = ["Django>=5.0,<6.0"]', pyproject)

    def test_production_settings_env_driven(self):
        source = read_root(
            "examples", "django_demo", "demo_project",
            "production_settings.py")
        for marker in ('os.environ.get("DJANGO_SECRET_KEY"',
                       'startswith("change-me")',
                       "ImproperlyConfigured",
                       "DJANGO_ALLOWED_HOSTS", "EDUASSESS_DB_PATH",
                       "SESSION_COOKIE_SECURE", "USE_I18N = True"):
            self.assertIn(marker, source, marker)
        # The demo settings' published key must not leak into prod.
        self.assertNotIn("demo-only-insecure-key", source)

    def test_healthcheck_script(self):
        source = read_root("deploy", "healthcheck.py")
        self.assertIn("EDUASSESS_HEALTHCHECK_KEY", source)
        self.assertIn("/eduassess/api/health/", source)
        self.assertIn("X-Api-Key", source)
        # Honest limitation is documented in the script itself.
        self.assertIn("NOT that the database", source)

    def test_deployment_and_localisation_docs(self):
        deployment = read_root("docs", "deployment.md")
        for marker in ("DJANGO_SECRET_KEY", "EDUASSESS_AI_API_KEY",
                       "EDUASSESS_HEALTHCHECK_KEY", "export_backup",
                       "collectstatic", "guardian", "SQLite",
                       "Render", "Railway", "change-me"):
            self.assertIn(marker, deployment, marker)
        localisation = read_root("docs", "localisation.md")
        self.assertIn("English only", localisation)
        self.assertIn("issues/5", localisation)
        self.assertIn("compilemessages", localisation)


if __name__ == "__main__":
    unittest.main()
