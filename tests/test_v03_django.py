"""Static/logic tests for the v0.3 Django layer + demo (no Django needed).

Following tests/test_django_layer.py: AST/source checks for the session
field + migration 0002, the staff-gated JSON API, broadsheet/analytics/
bulk views and routes, and the synthetic demo project -- plus pure
helper behaviour (session normalisation, result dicts) against the
core. The real Django smoke test (check/migrate/seed/test client) is
run manually in a venv; see examples/django_demo/README.md.
"""
import ast
import inspect
import py_compile
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

APP_DIR = ROOT / "eduassess_django"
TEMPLATE_DIR = APP_DIR / "templates" / "eduassess_django"
DEMO_DIR = ROOT / "examples" / "django_demo"

API_VIEWS = {"api_results", "api_broadsheet", "api_analytics"}
PAGE_VIEWS = {"broadsheet_page", "analytics_page", "bulk_report_zip"}
EXPECTED_NEW_URL_NAMES = {
    "broadsheet", "analytics", "bulk_report_zip",
    "api_results", "api_broadsheet", "api_analytics",
}
EXPECTED_API_PATHS = {"api/results/", "api/broadsheet/", "api/analytics/"}


def _parse(path):
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _functions(tree):
    return {
        node.name: node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _decorator_names(func_node):
    names = set()
    for decorator in func_node.decorator_list:
        node = decorator.func if isinstance(decorator, ast.Call) else decorator
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
    return names


class SessionFieldAndMigrationTests(unittest.TestCase):
    def test_score_and_comment_approval_have_session_field(self):
        source = (APP_DIR / "models.py").read_text(encoding="utf-8")
        # Score and CommentApproval (v0.3) plus the v0.4 report-domain
        # models all carry the same session field definition.
        self.assertGreaterEqual(
            source.count(
                "session = models.CharField(max_length=20, blank=True, "
                "default=DEFAULT_SESSION)"
            ),
            2,
            "Score and CommentApproval should both carry session",
        )
        self.assertIn(
            'unique_together = [("student", "subject", "term", "session")]',
            source,
        )
        self.assertIn('"session", "term"', source)  # Score ordering

    def test_migration_0002_exists_depends_and_adds_session(self):
        migration = APP_DIR / "migrations" / "0002_session.py"
        self.assertTrue(migration.is_file())
        source = migration.read_text(encoding="utf-8")
        self.assertIn('("eduassess_django", "0001_initial")', source)
        self.assertIn("AddField", source)
        self.assertIn('model_name="score"', source)
        self.assertIn('model_name="commentapproval"', source)
        self.assertIn('name="session"', source)
        self.assertIn("max_length=20", source)
        self.assertIn("AlterUniqueTogether", source)
        self.assertIn('("student", "subject", "term", "session")', source)

    def test_admin_shows_and_filters_session(self):
        source = (APP_DIR / "admin.py").read_text(encoding="utf-8")
        self.assertGreaterEqual(source.count('"session"'), 4)


class ApiAndPageViewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.views_source = (APP_DIR / "views.py").read_text(encoding="utf-8")
        cls.functions = _functions(_parse(APP_DIR / "views.py"))

    def test_api_and_page_views_exist(self):
        self.assertTrue(API_VIEWS.issubset(self.functions), self.functions.keys())
        self.assertTrue(PAGE_VIEWS.issubset(self.functions), self.functions.keys())
        self.assertIn("api_staff_required", self.functions)

    def test_api_views_are_staff_gated_with_json_403(self):
        for name in API_VIEWS:
            self.assertIn(
                "api_staff_required", _decorator_names(self.functions[name]), name
            )
        # Documented choice: 403 JSON for anon and non-staff, no redirect.
        self.assertIn("JsonResponse", self.views_source)
        self.assertIn("authentication required", self.views_source)
        self.assertIn("staff access required", self.views_source)
        self.assertIn("status=403", self.views_source)
        self.assertNotIn("rest_framework", self.views_source)  # no DRF

    def test_pages_staff_only_and_bulk_is_post(self):
        for name in PAGE_VIEWS:
            self.assertIn(
                "staff_required", _decorator_names(self.functions[name]), name
            )
        self.assertIn(
            "require_POST", _decorator_names(self.functions["bulk_report_zip"])
        )
        self.assertIn("application/zip", self.views_source)

    def test_urls_names_and_api_paths(self):
        tree = _parse(APP_DIR / "urls.py")
        route_names = set()
        route_paths = set()
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            for keyword in node.keywords:
                if keyword.arg == "name" and isinstance(keyword.value, ast.Constant):
                    route_names.add(keyword.value.value)
            if node.args and isinstance(node.args[0], ast.Constant):
                route_paths.add(node.args[0].value)
        self.assertTrue(
            EXPECTED_NEW_URL_NAMES.issubset(route_names), route_names
        )
        self.assertTrue(EXPECTED_API_PATHS.issubset(route_paths), route_paths)

    def test_new_templates_exist_and_bulk_form_has_csrf(self):
        for name in ("broadsheet.html", "analytics.html"):
            self.assertTrue((TEMPLATE_DIR / name).is_file(), name)
        broadsheet = (TEMPLATE_DIR / "broadsheet.html").read_text(encoding="utf-8")
        self.assertIn('method="post"', broadsheet)
        self.assertIn("{% csrf_token %}", broadsheet)
        self.assertIn("bulk_report_zip", broadsheet)
        base = (TEMPLATE_DIR / "base.html").read_text(encoding="utf-8")
        self.assertIn("eduassess:broadsheet", base)
        self.assertIn("eduassess:analytics", base)


class ServicesSessionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from eduassess_django import services

        cls.services = services

    def test_session_threaded_through_service_signatures(self):
        s = self.services
        for func in (
            s.student_to_core, s.ranked_results, s.result_for_student,
            s.import_core_students, s.create_comment_suggestion,
            s.latest_approved_comment, s.report_workflow,
            s.bulk_entries, s.build_bulk_zip,
        ):
            params = inspect.signature(func).parameters
            self.assertIn("session", params, func.__name__)
            self.assertEqual(params["session"].default, "", func.__name__)

    def test_normalise_session(self):
        s = self.services
        self.assertEqual(s.normalise_session(None), "")
        self.assertEqual(s.normalise_session("  "), "")
        self.assertEqual(s.normalise_session(" 2026/2027 "), "2026/2027")

    def test_score_rows_carry_term_and_session_to_core(self):
        s = self.services
        student = s.score_rows_to_core_student(
            "SYNTH-1", "Synthetic One", "Synthetic Class",
            [{"subject": "Mathematics", "ca_score": 34, "exam_score": 48}],
            term="Term 2", session="2026/2027",
        )
        # Core v0.3 Student carries term/session; older cores ignore them.
        if hasattr(student, "term"):
            self.assertEqual(student.term, "Term 2")
            self.assertEqual(student.session, "2026/2027")
        result = s.compute_result(student)
        data = s.result_to_dict(result, term="Term 2", session="2026/2027")
        self.assertEqual(data["student_id"], "SYNTH-1")
        self.assertEqual(data["term"], "Term 2")
        self.assertEqual(data["session"], "2026/2027")
        self.assertEqual(data["total"], 82.0)
        self.assertEqual(data["average"], 82.0)
        self.assertEqual(
            data["subjects"],
            [{"subject": "Mathematics", "total": 82.0, "grade": "A"}],
        )

    def test_services_use_core_broadsheet_and_bulk(self):
        source = (APP_DIR / "services.py").read_text(encoding="utf-8")
        self.assertIn("from eduassess.broadsheet import broadsheet", source)
        self.assertIn("subject_analytics", source)
        self.assertIn("from eduassess.bulk import BulkEntry", source)
        self.assertIn("build_bulk_report_zip", source)
        # Unapproved students are explicitly non-approved, never printed.
        self.assertIn('workflow.status = "pending"', source)


class DemoProjectTests(unittest.TestCase):
    EXPECTED_FILES = (
        "manage.py",
        "README.md",
        "demo_project/__init__.py",
        "demo_project/settings.py",
        "demo_project/urls.py",
        "demo_project/wsgi.py",
        "demo_app/__init__.py",
        "demo_app/apps.py",
        "demo_app/models.py",
        "demo_app/management/__init__.py",
        "demo_app/management/commands/__init__.py",
        "demo_app/management/commands/seed_demo.py",
    )

    def test_demo_files_exist_and_compile(self):
        for relative in self.EXPECTED_FILES:
            self.assertTrue((DEMO_DIR / relative).is_file(), relative)
        with tempfile.TemporaryDirectory() as tmp:
            for module in sorted(DEMO_DIR.rglob("*.py")):
                py_compile.compile(
                    str(module),
                    cfile=str(Path(tmp) / (module.name + "c")),
                    doraise=True,
                )

    def test_demo_settings_are_labelled_demo_only(self):
        settings = (DEMO_DIR / "demo_project" / "settings.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("demo-only", settings.lower())
        self.assertIn("DEBUG = True", settings)
        self.assertIn('"eduassess_django"', settings)
        self.assertIn('"demo_app"', settings)
        self.assertIn("sys.path", settings)  # runs from a clone
        urls = (DEMO_DIR / "demo_project" / "urls.py").read_text(encoding="utf-8")
        self.assertIn("eduassess_django.urls", urls)
        self.assertIn("admin.site.urls", urls)
        self.assertIn("RedirectView", urls)

    def test_seed_is_synthetic_and_idempotent(self):
        seed = (
            DEMO_DIR / "demo_app" / "management" / "commands" / "seed_demo.py"
        ).read_text(encoding="utf-8")
        self.assertIn("synthetic", seed.lower())
        self.assertIn("SYNTH-001", seed)
        self.assertIn("Term 1", seed)
        self.assertIn("Term 2", seed)
        self.assertIn("update_or_create", seed)  # idempotent re-runs
        self.assertIn("Status.APPROVED", seed)
        self.assertIn("Status.PENDING", seed)
        self.assertIn("set_unusable_password", seed)

    def test_demo_readme_documents_run_steps_and_warning(self):
        readme = (DEMO_DIR / "README.md").read_text(encoding="utf-8")
        for token in (
            "pip install django", "migrate", "seed_demo", "runserver",
            "synthetic", "DEBUG", "SECRET_KEY",
        ):
            self.assertIn(token, readme)


if __name__ == "__main__":
    unittest.main()
