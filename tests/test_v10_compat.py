"""v1.0.0 backwards-compatibility tests for the frozen public API.

These tests pin the stable surface documented in
``docs/api-stability.md``: every name in ``eduassess.__all__`` stays
importable, key public functions keep their documented behaviour,
the CLI keeps its subcommands/flags, the Django JSON API keeps its
endpoint paths and response keys, and the version stays
single-sourced (``eduassess.__version__``; pyproject reads it via
setuptools ``attr``; ``eduassess_django.__version__`` matches).

All data here is synthetic and the AI provider is the mock provider;
nothing here is a real-provider evaluation or a claim of users.

Django is optional (like the other Django-layer tests): the JSON API
shape tests are source-level assertions over views/urls/docs plus
live checks of the core dict shapes the API serialises. When Django
is installed and settings are unconfigured, an additional live test
checks the anonymous 403 JSON shape through the test client; it
skips gracefully otherwise.
"""
import contextlib
import importlib.util
import io
import pathlib
import unittest

import eduassess
from eduassess import (
    CommentWorkflow,
    GradingConfig,
    MockProvider,
    Student,
    SubjectScore,
    broadsheet,
    build_transcript,
    class_summary,
    escape_csv_cell,
    grade_for,
    rank_students,
    render_report_card_pdf,
    subject_analytics,
    weighted_total,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent

# The frozen 1.0.0 surface (docs/api-stability.md). Minor releases may
# ADD names; removing/renaming any of these is a major-version change,
# so this list must only ever grow within 1.x.
FROZEN_ALL = {
    "__version__", "PROMPT_VERSION", "AIError", "CommentWorkflow",
    "MockProvider", "MonthlyCallCap", "OpenAICompatibleProvider",
    "ProviderUsage",
    "broadsheet", "export_broadsheet_csv", "render_broadsheet_html",
    "student_progress", "subject_analytics",
    "BulkEntry", "build_bulk_report_zip",
    "SchoolBranding", "ReportLayout", "contrast_ratio",
    "best_text_colour", "contrast_warning",
    "class_summary", "grade_for", "rank_students", "weighted_total",
    "render_report_card_pdf", "EXAMPLE_BANDS", "GradeBand",
    "GradingConfig", "Student", "SubjectScore",
    "AttendanceSummary", "DomainConfig", "DomainRating",
    "PromotionDecision", "PromotionRules", "Remark",
    "ReportCardExtras", "evaluate_promotion",
    "build_transcript",
    "write_xlsx", "read_xlsx", "import_students_xlsx",
    "validate_students_xlsx", "export_students_xlsx",
    "export_results_xlsx", "export_broadsheet_xlsx",
    "FixedWindowRateLimiter", "RateLimitResult", "RedactingFilter",
    "check_upload_size", "escape_csv_cell", "escape_csv_row",
    "redact_text", "retention_cutoff", "safe_filename",
    "validate_zip_entries",
}

CLI_SUBCOMMANDS = [
    "demo", "eval", "broadsheet", "analytics", "bulk-reports",
    "validate-csv",
]

CLI_FLAGS = {
    "demo": [],
    "eval": ["--json", "--report"],
    "broadsheet": ["--input", "--term"],
    "analytics": ["--input", "--term"],
    "bulk-reports": [
        "--input", "--output", "--comments-json", "--school", "--term",
    ],
    "validate-csv": ["--input", "--json"],
}

# Frozen JSON API: endpoint path (as in eduassess_django/urls.py) ->
# response keys that must stay present (docs/api-stability.md).
# Keys are checked against the view/service/core sources that build
# the payloads, following the source-level pattern of
# tests/test_v09_django.py for environments without Django.
API_ENDPOINT_KEYS = {
    "api/health/": {
        "status", "version", "app_version", "db_ok", "ai_configured",
        "counts", "students", "classes", "pending_approvals",
    },
    "api/results/": {
        "term", "session", "class_id", "query", "summary", "results",
        "pagination", "page", "per_page", "total", "total_pages",
        "has_next", "has_previous",
        "student_id", "name", "class_name", "subjects", "subject",
        "total", "grade", "average", "position",
        "class_average", "highest_average", "lowest_average",
    },
    "api/broadsheet/": {
        "term", "session", "class_id", "broadsheet", "subjects",
        "rows", "scores", "grades",
    },
    "api/analytics/": {
        "term", "session", "class_id", "analytics", "count", "mean",
        "median", "minimum", "maximum", "pass_rate", "distribution",
    },
    "api/transcript/<int:pk>/": {
        "transcript", "student_id", "name", "entries",
        "cumulative_average", "session", "term", "class_name",
        "subjects", "average", "position",
    },
    "api/promotions/": {
        "term", "session", "class_id", "promotions", "student_id",
        "decision", "reasons", "average", "failed_subjects",
        "finalized", "decided_by",
    },
    "api/students/<int:pk>/generate-comment/": {
        "id", "student_id", "term", "session", "status", "provider",
        "prompt_version", "style", "language", "usage",
        "suggestion_text", "error", "code",
    },
    "api/ai-usage/": {
        "ai_usage", "month", "calls", "monthly_cap", "remaining",
        "prompt_tokens", "completion_tokens", "total_tokens",
        "cost_usd", "prompt_version",
    },
    "api/students/<int:pk>/guardian-links/": {
        "id", "label", "term", "session", "expires_at", "revoked_at",
        "created_at", "last_accessed_at", "access_count", "is_active",
        "student_id", "url", "guardian_link",
    },
    "api/guardian-links/<int:link_id>/revoke/": {
        "id", "label", "term", "session", "expires_at", "revoked_at",
        "created_at", "last_accessed_at", "access_count", "is_active",
        "revoked",
    },
}


def synthetic_students():
    """Two synthetic students (no real student data)."""
    ada = Student(
        "SYNTH-001", "Synthetic Ada", "JSS 1",
        scores=[
            SubjectScore("Mathematics", 32, 48),   # 80% / 80% -> 80.0
            SubjectScore("English", 28, 42),       # 70% / 70% -> 70.0
        ],
        term="Term 1", session="2026/2027",
    )
    bola = Student(
        "SYNTH-002", "Synthetic Bola", "JSS 1",
        scores=[
            SubjectScore("Mathematics", 20, 30),   # 50% / 50% -> 50.0
        ],
        term="Term 1", session="2026/2027",
    )
    return [ada, bola]


def synthetic_results():
    return rank_students(synthetic_students(), GradingConfig())


class FrozenSurfaceTests(unittest.TestCase):
    def test_every_all_name_importable(self):
        self.assertEqual(len(eduassess.__all__), len(set(eduassess.__all__)))
        for name in eduassess.__all__:
            self.assertTrue(hasattr(eduassess, name), name)
            self.assertIsNotNone(getattr(eduassess, name), name)

    def test_frozen_names_still_exported(self):
        missing = FROZEN_ALL - set(eduassess.__all__)
        self.assertEqual(missing, set())

    def test_version_single_sourced_at_1_0_0(self):
        import eduassess_django

        self.assertEqual(eduassess.__version__, "1.0.0")
        self.assertEqual(eduassess_django.__version__, eduassess.__version__)
        pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('dynamic = ["version"]', pyproject)
        self.assertIn(
            'version = { attr = "eduassess.__version__" }', pyproject)
        # No second static version string to drift out of sync.
        self.assertNotIn('\nversion = "1.0.0"', pyproject)
        self.assertIn(
            "Development Status :: 5 - Production/Stable", pyproject)

    def test_api_stability_doc_exists(self):
        doc = (ROOT / "docs" / "api-stability.md").read_text(
            encoding="utf-8")
        for needle in ("eduassess.__all__", "bulk-reports",
                       "api/results/", "EDUASSESS_AI_API_KEY",
                       "recorded-only", "DeprecationWarning",
                       "eduassess.__version__"):
            self.assertIn(needle, doc)


class CoreBehaviourCompatTests(unittest.TestCase):
    def test_weighted_total_and_grade_for(self):
        config = GradingConfig()
        score = SubjectScore("Mathematics", 32, 48)  # 80% CA, 80% exam
        self.assertEqual(weighted_total(score, config), 80.0)
        # Default 40/60 weighting of normalised percentages.
        mixed = SubjectScore("Mathematics", 40, 0)   # 100% CA, 0% exam
        self.assertEqual(weighted_total(mixed, config), 40.0)
        self.assertEqual(grade_for(80.0, config), "A")
        self.assertEqual(grade_for(39.99, config), "F")
        with self.assertRaises(ValueError):
            grade_for(100.01, config)

    def test_rank_students_and_class_summary(self):
        results = synthetic_results()
        self.assertEqual([r.student_id for r in results],
                         ["SYNTH-001", "SYNTH-002"])
        self.assertEqual([r.position for r in results], [1, 2])
        self.assertEqual(results[0].average, 75.0)
        self.assertEqual(
            [(s.subject, s.total, s.grade) for s in results[0].subjects],
            [("Mathematics", 80.0, "A"), ("English", 70.0, "A")],
        )
        summary = class_summary(results)
        self.assertEqual(
            set(summary),
            {"students", "class_average", "highest_average",
             "lowest_average"},
        )
        self.assertEqual(summary["students"], 2)
        self.assertEqual(summary["highest_average"], 75.0)
        self.assertEqual(summary["lowest_average"], 50.0)

    def test_broadsheet_shape_and_missing_subject_absent(self):
        sheet = broadsheet(synthetic_results())
        self.assertEqual(set(sheet), {"subjects", "rows"})
        self.assertEqual(sheet["subjects"], ["English", "Mathematics"])
        self.assertEqual(len(sheet["rows"]), 2)
        row = sheet["rows"][0]
        self.assertEqual(
            set(row),
            {"student_id", "name", "class_name", "term", "session",
             "scores", "grades", "total", "average", "position"},
        )
        # Bola did not take English: absent key, never a fabricated 0.
        bola_row = sheet["rows"][1]
        self.assertNotIn("English", bola_row["scores"])
        self.assertEqual(bola_row["scores"]["Mathematics"], 50.0)

    def test_subject_analytics_shape(self):
        analytics = subject_analytics(synthetic_results())
        self.assertEqual(set(analytics), {"English", "Mathematics"})
        maths = analytics["Mathematics"]
        self.assertEqual(
            set(maths),
            {"count", "mean", "median", "minimum", "maximum",
             "pass_rate", "distribution"},
        )
        self.assertEqual(maths["count"], 2)
        self.assertEqual(maths["mean"], 65.0)

    def test_build_transcript_minimal(self):
        results = synthetic_results()[:1]
        transcript = build_transcript(results)
        payload = transcript.to_dict()
        self.assertEqual(
            set(payload),
            {"student_id", "name", "entries", "cumulative_average"},
        )
        self.assertEqual(payload["student_id"], "SYNTH-001")
        self.assertEqual(payload["cumulative_average"], 75.0)
        self.assertEqual(len(payload["entries"]), 1)
        entry = payload["entries"][0]
        self.assertEqual(
            set(entry),
            {"session", "term", "class_name", "subjects", "average",
             "position"},
        )
        self.assertEqual(entry["average"], 75.0)
        with self.assertRaises(ValueError):
            build_transcript([])

    def test_escape_csv_cell(self):
        self.assertEqual(escape_csv_cell("=2+5"), "'=2+5")
        self.assertEqual(escape_csv_cell("@SUM(A1:A2)"), "'@SUM(A1:A2)")
        self.assertEqual(escape_csv_cell("Synthetic Ada"), "Synthetic Ada")
        # Numbers pass through unchanged (only strings are escaped).
        self.assertEqual(escape_csv_cell(-5), -5)
        self.assertIsNone(escape_csv_cell(None))

    def test_mock_provider_teacher_approve_gate(self):
        result = synthetic_results()[0]
        workflow = CommentWorkflow(result)
        # Nothing to approve before a suggestion exists.
        with self.assertRaises(RuntimeError):
            workflow.approve("Synthetic Teacher")
        with self.assertRaises(RuntimeError):
            workflow.require_approved_text()

        status = workflow.suggest(MockProvider())
        self.assertEqual(status, "pending")
        self.assertEqual(workflow.status, "pending")
        self.assertIsNone(workflow.approved_text)
        # Pending is not printable: the gate still holds.
        with self.assertRaises(RuntimeError):
            workflow.require_approved_text()

        approved = workflow.approve("Synthetic Teacher")
        self.assertEqual(workflow.status, "approved")
        self.assertEqual(workflow.approved_text, approved)
        self.assertEqual(workflow.require_approved_text(), approved)
        self.assertTrue(approved.strip())

    def test_render_report_card_pdf_returns_pdf_bytes(self):
        result = synthetic_results()[0]
        pdf = render_report_card_pdf(
            result, school_name="Synthetic School", term="Term 1")
        self.assertIsInstance(pdf, bytes)
        self.assertTrue(pdf.startswith(b"%PDF"))

        workflow = CommentWorkflow(result)
        workflow.suggest(MockProvider())
        workflow.approve("Synthetic Teacher")
        pdf = render_report_card_pdf(
            result, workflow, school_name="Synthetic School",
            term="Term 1")
        self.assertTrue(pdf.startswith(b"%PDF"))


class CliCompatTests(unittest.TestCase):
    def run_help(self, argv):
        from eduassess.cli import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as caught:
                main(argv)
        self.assertEqual(caught.exception.code, 0)
        return out.getvalue()

    def test_top_level_help_lists_subcommands(self):
        help_text = self.run_help(["--help"])
        for command in CLI_SUBCOMMANDS:
            self.assertIn(command, help_text)

    def test_each_subcommand_help_exits_zero_with_flags(self):
        for command in CLI_SUBCOMMANDS:
            with self.subTest(command=command):
                help_text = self.run_help([command, "--help"])
                self.assertIn("usage:", help_text)
                self.assertIn(command, help_text)
                for flag in CLI_FLAGS[command]:
                    self.assertIn(flag, help_text)


class JsonApiShapeCompatTests(unittest.TestCase):
    """Source-level shape pins (test_v09_django pattern).

    The core dict shapes the API serialises are exercised live in
    CoreBehaviourCompatTests; here the endpoint paths and the
    wrapper/error keys are pinned against urls.py, views.py,
    services.py and the core modules that build the payloads.
    """

    @classmethod
    def setUpClass(cls):
        cls.urls = (ROOT / "eduassess_django" / "urls.py").read_text(
            encoding="utf-8")
        sources = [
            ROOT / "eduassess_django" / "views.py",
            ROOT / "eduassess_django" / "services.py",
            ROOT / "eduassess" / "broadsheet.py",
            ROOT / "eduassess" / "transcript.py",
            ROOT / "eduassess" / "gradebook.py",
        ]
        cls.payload_source = "\n".join(
            path.read_text(encoding="utf-8") for path in sources)
        cls.api_doc = (ROOT / "docs" / "api.md").read_text(
            encoding="utf-8")

    def test_endpoint_paths_still_routed(self):
        for path in API_ENDPOINT_KEYS:
            with self.subTest(path=path):
                self.assertIn(f'"{path}"', self.urls)

    def test_response_keys_still_built(self):
        for path, keys in API_ENDPOINT_KEYS.items():
            for key in sorted(keys):
                with self.subTest(path=path, key=key):
                    self.assertIn(f'"{key}"', self.payload_source)

    def test_auth_error_shapes_still_present(self):
        for message in ("authentication required",
                        "staff access required",
                        "insufficient scope",
                        "insufficient_scope",
                        "invalid_request",
                        "student not found",
                        "guardian link not found"):
            self.assertIn(message, self.payload_source)

    def test_endpoints_documented_in_api_md(self):
        # api.md uses <pk> shorthand for the <int:pk> routes; health
        # and guardian-link endpoints are frozen in api-stability.md.
        for documented in ("api/results/", "api/broadsheet/",
                           "api/analytics/", "api/transcript/<pk>/",
                           "api/promotions/",
                           "api/students/<pk>/generate-comment/",
                           "api/ai-usage/"):
            self.assertIn(documented, self.api_doc)


@unittest.skipUnless(
    importlib.util.find_spec("django") is not None,
    "Django not installed; source-level JSON shape tests cover this",
)
class LiveDjangoJsonApiTests(unittest.TestCase):
    """Anonymous requests get 403 JSON, never a login redirect.

    Only runs when Django is installed and no host settings are
    configured yet (otherwise the mount point is the host's choice
    and this test skips rather than guessing it).
    """

    def test_anonymous_results_is_403_json(self):
        from django.conf import settings

        if settings.configured:
            self.skipTest("host Django settings already configured")
        settings.configure(
            DEBUG=False,
            SECRET_KEY="x",  # throwaway test settings, not a real key
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_django.urls",
            INSTALLED_APPS=[
                "django.contrib.contenttypes",
                "django.contrib.auth",
                "eduassess_django",
            ],
            DATABASES={
                "default": {
                    "ENGINE": "django.db.backends.sqlite3",
                    "NAME": ":memory:",
                }
            },
            USE_TZ=True,
        )
        import django

        django.setup()
        from django.test import Client

        response = Client().get("/api/results/")
        self.assertEqual(response.status_code, 403)
        self.assertEqual(
            response.json(), {"error": "authentication required"})


if __name__ == "__main__":
    unittest.main()
