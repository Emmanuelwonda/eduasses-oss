"""v0.5 Django layer: static checks + pure service helpers.

Runs without Django installed (like earlier Django tests):
source-level assertions for model/migration/admin/views/urls, plus
direct tests of the pure AI-option helpers in services.
"""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class ModelAndMigrationTests(unittest.TestCase):
    def test_provenance_fields_on_comment_approval(self):
        source = read("models.py")
        for field in ("prompt_version", "style", "language",
                      "prompt_tokens", "completion_tokens",
                      "total_tokens", "cost_usd"):
            self.assertIn(field, source)
        self.assertIn("never estimated or invented", source)

    def test_migration_0004(self):
        source = read("migrations", "0004_ai_provenance.py")
        self.assertIn('"0003_report_domains"', source)
        for field in ("prompt_version", "style", "language",
                      "prompt_tokens", "completion_tokens",
                      "total_tokens", "cost_usd"):
            self.assertIn(f'name="{field}"', source)

    def test_admin_shows_provenance_readonly(self):
        source = read("admin.py")
        self.assertIn('"prompt_version", "style", "language"', source)
        self.assertIn("readonly_fields", source)
        self.assertIn('"total_tokens", "cost_usd"', source)

    def test_template_shows_provenance(self):
        source = read("templates", "eduassess_django", "student_detail.html")
        self.assertIn("comment.prompt_version", source)
        self.assertIn("provider reported none", source)


class ViewAndApiTests(unittest.TestCase):
    def test_api_routes_exist(self):
        source = read("urls.py")
        self.assertIn("api/ai-usage/", source)
        self.assertIn("api/students/<int:pk>/generate-comment/", source)

    def test_api_generate_returns_503_with_code(self):
        source = read("views.py")
        self.assertIn("def api_generate_comment", source)
        self.assertIn('{"error": str(exc), "code": exc.code}, status=503',
                      source)
        self.assertIn("def api_ai_usage", source)
        self.assertIn("status=201", source)

    def test_html_generate_shows_reason_code(self):
        source = read("views.py")
        self.assertIn("Could not generate a comment [{exc.code}]", source)
        self.assertIn("except AIError", source)

    def test_form_has_style_language(self):
        source = read("forms.py")
        self.assertIn("style = forms.ChoiceField", source)
        self.assertIn("language = forms.CharField", source)
        self.assertIn("Non-English output is untested", source)


class ServiceHelperTests(unittest.TestCase):
    def test_ai_comment_options_defaults_and_validation(self):
        from eduassess_django import services
        self.assertEqual(services.ai_comment_options(),
                         ("encouraging", "en"))
        self.assertEqual(services.ai_comment_options("concise", "fr"),
                         ("concise", "fr"))
        with self.assertRaises(ValueError):
            services.ai_comment_options("poetic", "en")
        with self.assertRaises(ValueError):
            services.ai_comment_options("concise", "not a language!")

    def test_monthly_cap_setting_helper_present(self):
        source = read("services.py")
        self.assertIn("EDUASSESS_AI_MONTHLY_CALL_CAP", source)
        self.assertIn("MonthlyCallCap(", source)
        self.assertIn("ai_calls_this_month", source)
        self.assertIn("ai_usage_summary", source)
        # Mock calls never count against the real-provider cap.
        self.assertIn('exclude(provider="mock")', source)

    def test_provider_from_environment_mock_without_key(self):
        from eduassess.ai import MockProvider
        from eduassess_django import services
        provider, label = services.provider_from_environment(env={})
        self.assertIsInstance(provider, MockProvider)
        self.assertEqual(label, "mock")

    def test_generate_suggestion_records_usage_unknown_for_mock(self):
        from eduassess.gradebook import rank_students
        from eduassess.models import GradingConfig, Student, SubjectScore
        from eduassess_django import services
        student = Student("S1", "Synthetic", "JSS 1",
                          [SubjectScore("Mathematics", 34, 48)])
        result = rank_students([student], GradingConfig())[0]
        suggestion = services.generate_suggestion(
            result, style="detailed", language="en")
        self.assertEqual(suggestion.style, "detailed")
        self.assertIsNone(suggestion.usage)
        self.assertTrue(suggestion.prompt_version)


if __name__ == "__main__":
    unittest.main()
