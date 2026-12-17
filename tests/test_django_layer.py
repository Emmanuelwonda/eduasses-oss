"""Tests for the Django app layer that run WITHOUT Django installed.

The core package promises zero runtime dependencies, so this suite
must pass in a plain Python environment:

* every ``eduassess_django`` module compiles (syntax check),
* AST checks confirm the expected models/views/URL names exist,
* templates exist and POST forms carry CSRF tokens,
* the pure helpers in ``eduassess_django.services`` (which imports no
  Django at module top level) behave correctly against the core.

When Django *is* available, additionally run the real system checks
and migration check, e.g.::

    python -m django check --settings=<host settings>
    python -m django makemigrations eduassess_django --check --dry-run
"""
import ast
import os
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

EXPECTED_MODELS = {
    "SchoolClass", "Student", "Subject", "Score", "CommentApproval", "AuditLog",
}
EXPECTED_VIEWS = {
    "results_list", "student_detail", "csv_import", "generate_comment",
    "approve_comment", "edit_comment", "reject_comment",
    "report_card_html", "report_card_pdf",
}
EXPECTED_URL_NAMES = {
    "results", "csv_import", "student_detail", "generate_comment",
    "report_card_html", "report_card_pdf",
    "approve_comment", "edit_comment", "reject_comment",
}
EXPECTED_TEMPLATES = {"base.html", "results.html", "student_detail.html", "import.html"}


def _parse(relative_path):
    path = APP_DIR / relative_path
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _class_names(tree):
    return {node.name for node in tree.body if isinstance(node, ast.ClassDef)}


def _function_names(tree):
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


class SyntaxAndStructureTests(unittest.TestCase):
    def test_all_app_modules_compile(self):
        modules = sorted(APP_DIR.rglob("*.py"))
        self.assertTrue(modules, "no eduassess_django modules found")
        with tempfile.TemporaryDirectory() as tmp:
            for module in modules:
                py_compile.compile(
                    str(module),
                    cfile=str(Path(tmp) / (module.name + "c")),
                    doraise=True,
                )

    def test_expected_files_exist(self):
        for relative in (
            "__init__.py", "apps.py", "models.py", "admin.py", "services.py",
            "views.py", "urls.py", "forms.py",
            "migrations/__init__.py", "migrations/0001_initial.py",
        ):
            self.assertTrue((APP_DIR / relative).is_file(), relative)

    def test_models_define_expected_classes(self):
        self.assertTrue(EXPECTED_MODELS.issubset(_class_names(_parse("models.py"))))

    def test_model_fields_present_in_source(self):
        source = (APP_DIR / "models.py").read_text(encoding="utf-8")
        for token in (
            "ca_score", "exam_score", "term", "suggestion_text",
            "approved_text", "status", "provider", "teacher",
            "settings.AUTH_USER_MODEL", "unique_together",
            '"pending"', '"approved"', '"edited"', '"rejected"',
            "def __str__",
        ):
            self.assertIn(token, source)

    def test_views_define_expected_functions(self):
        self.assertTrue(EXPECTED_VIEWS.issubset(_function_names(_parse("views.py"))))

    def test_views_are_staff_only_and_post_protected(self):
        source = (APP_DIR / "views.py").read_text(encoding="utf-8")
        self.assertIn("login_required", source)
        self.assertIn("is_staff", source)
        self.assertIn("require_POST", source)
        # No raw SQL anywhere in the layer.
        for relative in ("views.py", "services.py", "models.py"):
            text = (APP_DIR / relative).read_text(encoding="utf-8")
            self.assertNotIn(".raw(", text, relative)
            self.assertNotIn("connection.cursor", text, relative)

    def test_pdf_view_has_graceful_fallback(self):
        source = (APP_DIR / "views.py").read_text(encoding="utf-8")
        self.assertIn("eduassess.pdf_report", source)
        self.assertIn("render_report_card_pdf", source)
        self.assertIn("not available", source)

    def test_urls_app_name_and_route_names(self):
        tree = _parse("urls.py")
        app_names = [
            node.value.value
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(t, ast.Name) and t.id == "app_name"
                for t in node.targets
            )
            and isinstance(node.value, ast.Constant)
        ]
        self.assertEqual(app_names, ["eduassess"])
        route_names = {
            keyword.value.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            for keyword in node.keywords
            if keyword.arg == "name" and isinstance(keyword.value, ast.Constant)
        }
        self.assertTrue(EXPECTED_URL_NAMES.issubset(route_names), route_names)

    def test_admin_registers_all_models(self):
        source = (APP_DIR / "admin.py").read_text(encoding="utf-8")
        for model in EXPECTED_MODELS:
            self.assertIn(f"@admin.register({model})", source)
        self.assertIn("list_display", source)
        self.assertIn("search_fields", source)

    def test_migration_creates_all_models(self):
        source = (APP_DIR / "migrations" / "0001_initial.py").read_text(
            encoding="utf-8"
        )
        for model in EXPECTED_MODELS:
            self.assertIn(f'name="{model}"', source)
        self.assertIn("swappable_dependency", source)

    def test_templates_exist_and_post_forms_have_csrf(self):
        for name in EXPECTED_TEMPLATES:
            self.assertTrue((TEMPLATE_DIR / name).is_file(), name)
        for name in EXPECTED_TEMPLATES:
            text = (TEMPLATE_DIR / name).read_text(encoding="utf-8")
            if 'method="post"' in text:
                self.assertIn("{% csrf_token %}", text, name)

    def test_services_imports_no_django_at_top_level(self):
        tree = _parse("services.py")
        for node in tree.body:
            if isinstance(node, ast.Import):
                self.assertFalse(
                    any(alias.name.startswith("django") for alias in node.names)
                )
            if isinstance(node, ast.ImportFrom):
                self.assertFalse((node.module or "").startswith("django"))
                self.assertNotEqual(node.module, "models")


class PureHelperTests(unittest.TestCase):
    """services helpers must work with no Django installed/configured."""

    @classmethod
    def setUpClass(cls):
        from eduassess_django import services

        cls.services = services

    def test_normalise_term(self):
        s = self.services
        self.assertEqual(s.normalise_term(None), "Term 1")
        self.assertEqual(s.normalise_term("  "), "Term 1")
        self.assertEqual(s.normalise_term(" Term 2 "), "Term 2")

    def test_decode_csv_upload(self):
        s = self.services
        self.assertEqual(s.decode_csv_upload(b"a,b\n1,2\n"), "a,b\n1,2\n")
        self.assertEqual(s.decode_csv_upload(b"\xef\xbb\xbfa,b\n"), "a,b\n")
        with self.assertRaises(ValueError):
            s.decode_csv_upload(b"")
        with self.assertRaises(ValueError):
            s.decode_csv_upload(b"\xff\xfe\x00bad")

    def test_score_rows_to_core_and_ranking(self):
        s = self.services
        ada = s.score_rows_to_core_student(
            "S1", "Ada Example", "Demo Class",
            [
                {"subject": "Mathematics", "ca_score": 34, "exam_score": 48},
                {"subject": "English", "ca_score": 30, "exam_score": 44,
                 "ca_max": 40, "exam_max": 60},
            ],
        )
        bola = s.score_rows_to_core_student(
            "S2", "Bola Example", "Demo Class",
            [{"subject": "Mathematics", "ca_score": 20, "exam_score": 30}],
        )
        ranked = s.compute_ranked([bola, ada])
        self.assertEqual([r.student_id for r in ranked], ["S1", "S2"])
        self.assertEqual(ranked[0].position, 1)
        # 34/40*40 + 48/60*60 = 82.0 ; 30/40*40 + 44/60*60 = 74.0
        self.assertEqual(ranked[0].subjects[0].total, 82.0)
        self.assertEqual(ranked[0].average, 78.0)
        summary = s.summarise(ranked)
        self.assertEqual(summary["students"], 2)
        self.assertEqual(summary["highest_average"], 78.0)

    def test_score_rows_accept_objects_and_reject_bad_marks(self):
        s = self.services

        class Subject:
            name = "Science"

        class Row:
            subject = Subject()
            ca_score = 36
            exam_score = 50
            ca_max = 40
            exam_max = 60

        student = s.score_rows_to_core_student("S3", "Cee Example", "", [Row()])
        self.assertEqual(student.scores[0].subject, "Science")
        with self.assertRaises(ValueError):
            s.score_rows_to_core_student(
                "S4", "Dee Example", "",
                [{"subject": "Science", "ca_score": 99, "exam_score": 10}],
            )

    def test_decide_comment_rules(self):
        s = self.services
        self.assertEqual(
            s.decide_comment("approve", " Good term. "), ("approved", "Good term.")
        )
        self.assertEqual(
            s.decide_comment("edit", "Good term.", "Great term."),
            ("edited", "Great term."),
        )
        # Editing to the identical text is a plain approval.
        self.assertEqual(
            s.decide_comment("edit", "Good term.", "Good term."),
            ("approved", "Good term."),
        )
        self.assertEqual(s.decide_comment("reject", "Good term."), ("rejected", ""))
        for args in (
            ("edit", "Good term.", "  "),
            ("approve", "  "),
            ("publish", "Good term."),
        ):
            with self.assertRaises(ValueError, msg=str(args)):
                s.decide_comment(*args)

    def test_is_printable_gate(self):
        s = self.services
        self.assertTrue(s.is_printable("approved", "Text"))
        self.assertTrue(s.is_printable("edited", "Text"))
        self.assertFalse(s.is_printable("pending", "Text"))
        self.assertFalse(s.is_printable("rejected", "Text"))
        self.assertFalse(s.is_printable("approved", "  "))

    def test_mock_provider_is_default_without_env_key(self):
        s = self.services
        provider, label = s.provider_from_environment(env={})
        self.assertEqual(label, "mock")
        student = s.score_rows_to_core_student(
            "S1", "Ada Example", "Demo Class",
            [{"subject": "Mathematics", "ca_score": 34, "exam_score": 48}],
        )
        result = s.compute_result(student)
        suggestion = s.generate_suggestion(result, provider)
        self.assertTrue(suggestion.comment)
        # No PII in the suggestion produced through the bridge.
        self.assertNotIn("Ada Example", suggestion.comment)
        self.assertNotIn("S1", suggestion.comment)

    def test_no_api_key_hardcoded_in_layer(self):
        for module in APP_DIR.rglob("*.py"):
            text = module.read_text(encoding="utf-8")
            self.assertNotIn("sk-", text, str(module))
            # The key is only ever referenced via the core env constant.
            if "API_KEY" in text:
                self.assertIn("ENV_API_KEY", text, str(module))


if __name__ == "__main__":
    unittest.main()
