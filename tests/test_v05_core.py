"""v0.5 core: AI hardening, eval reporting, packaging metadata.

No real network anywhere: the OpenAI-compatible provider is exercised
through an injected opener and an injected sleep, so retries/timeouts
are deterministic and instant.
"""
import io
import json
import pathlib
import tempfile
import unittest
import urllib.error

from eduassess.ai import (
    PROMPT_VERSION, AIAuthError, AIError, AIMonthlyCapExceeded,
    AINotConfigured, AIRateLimitError, AITimeoutError,
    AIInvalidResponseError, CommentWorkflow, MockProvider,
    MonthlyCallCap, OpenAICompatibleProvider, ProviderUsage,
    build_provider_payload, check_monthly_cap, usage_from_response,
    validate_comment_options,
)
from eduassess.cli import main
from eduassess.evaluation import (
    adversarial_students, dataset_hash, render_markdown_report,
    run_evaluation,
)
from eduassess.gradebook import rank_students
from eduassess.models import GradingConfig, Student, SubjectScore

ROOT = pathlib.Path(__file__).resolve().parent.parent


def result():
    student = Student("SECRET-ID-123", "Private Student Name", "Secret Class",
                      [SubjectScore("Mathematics", 34, 48),
                       SubjectScore("English", 30, 44)])
    return rank_students([student], GradingConfig())[0]


class FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def ok_body(usage=None, comment="Average 78.0. Good work."):
    data = {"model": "test-model",
            "choices": [{"message": {"content": json.dumps(
                {"comment": comment, "strengths": ["Mathematics"],
                 "next_steps": ["Practice"]})}}]}
    if usage is not None:
        data["usage"] = usage
    return json.dumps(data).encode()


def provider(opener, sleeps=None, **kwargs):
    return OpenAICompatibleProvider(
        api_key="test-key-not-real", model="test-model",
        opener=opener,
        sleep=(sleeps.append if sleeps is not None else lambda s: None),
        **kwargs,
    )


def http_error(code):
    return urllib.error.HTTPError(
        "https://example.invalid/v1/chat/completions", code, "err",
        hdrs=None, fp=io.BytesIO(b"secret body must not leak"),
    )


class StructuredErrorTests(unittest.TestCase):
    def test_codes_are_stable(self):
        self.assertEqual(AINotConfigured("x").code, "not_configured")
        self.assertEqual(AIAuthError("x").code, "auth")
        self.assertEqual(AIRateLimitError("x").code, "rate_limit")
        self.assertEqual(AITimeoutError("x").code, "timeout")
        self.assertEqual(AIInvalidResponseError("x").code, "invalid_response")
        self.assertEqual(AIMonthlyCapExceeded("x").code, "monthly_cap_exceeded")
        for cls in (AINotConfigured, AIAuthError, AIRateLimitError,
                    AITimeoutError, AIInvalidResponseError,
                    AIMonthlyCapExceeded):
            self.assertTrue(issubclass(cls, AIError))

    def test_auth_not_retried_and_body_not_leaked(self):
        calls = []
        def opener(request, timeout):
            calls.append(timeout)
            raise http_error(401)
        with self.assertRaises(AIAuthError) as ctx:
            provider(opener, max_retries=3).complete({"subjects": []})
        self.assertEqual(len(calls), 1)
        self.assertNotIn("secret body", str(ctx.exception))
        self.assertNotIn("test-key-not-real", str(ctx.exception))

    def test_rate_limit_retried_with_backoff_then_succeeds(self):
        sleeps, calls = [], []
        def opener(request, timeout):
            calls.append(timeout)
            if len(calls) < 3:
                raise http_error(429)
            return FakeResponse(ok_body())
        text = provider(opener, sleeps, max_retries=2,
                        backoff_seconds=0.5).complete({"subjects": []})
        self.assertIn("Good work", text)
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [0.5, 1.0])  # exponential backoff

    def test_rate_limit_exhausts_retries(self):
        calls = []
        def opener(request, timeout):
            calls.append(1)
            raise http_error(429)
        with self.assertRaises(AIRateLimitError):
            provider(opener, max_retries=1).complete({"subjects": []})
        self.assertEqual(len(calls), 2)

    def test_timeout_retried_and_timeout_passed_through(self):
        calls = []
        def opener(request, timeout):
            calls.append(timeout)
            raise TimeoutError("slow")
        with self.assertRaises(AITimeoutError):
            provider(opener, max_retries=2, timeout=7.5).complete({})
        self.assertEqual(calls, [7.5, 7.5, 7.5])

    def test_server_error_retried_client_error_not(self):
        calls = []
        def opener500(request, timeout):
            calls.append(1)
            if len(calls) == 1:
                raise http_error(503)
            return FakeResponse(ok_body())
        self.assertIn("Good work",
                      provider(opener500, max_retries=1).complete({}))
        calls.clear()
        def opener400(request, timeout):
            calls.append(1)
            raise http_error(400)
        with self.assertRaises(AIInvalidResponseError):
            provider(opener400, max_retries=3).complete({})
        self.assertEqual(len(calls), 1)

    def test_malformed_response_is_invalid_response(self):
        def opener(request, timeout):
            return FakeResponse(b"not json at all")
        with self.assertRaises(AIInvalidResponseError):
            provider(opener, max_retries=0).complete({})

    def test_invalid_timeout_config_is_not_configured(self):
        with self.assertRaises(AINotConfigured):
            provider(lambda r, timeout: None, timeout=0)


class UsageAccountingTests(unittest.TestCase):
    def test_usage_recorded_only_when_reported(self):
        def opener(request, timeout):
            return FakeResponse(ok_body(usage={
                "prompt_tokens": 120, "completion_tokens": 30,
                "total_tokens": 150, "cost": 0.0015}))
        p = provider(opener)
        outcome = p.complete_detailed({"subjects": []})
        self.assertEqual(outcome.usage, ProviderUsage(120, 30, 150, 0.0015))
        self.assertEqual(p.last_usage.total_tokens, 150)

    def test_absent_usage_is_unknown_not_zero(self):
        def opener(request, timeout):
            return FakeResponse(ok_body())
        outcome = provider(opener).complete_detailed({"subjects": []})
        self.assertIsNone(outcome.usage)
        self.assertIsNone(usage_from_response({"usage": {}}))
        self.assertIsNone(usage_from_response({}))
        # Garbage usage values are dropped, not coerced.
        self.assertIsNone(usage_from_response(
            {"usage": {"total_tokens": "lots", "cost": -1}}))

    def test_mock_reports_no_usage(self):
        workflow = CommentWorkflow(result())
        workflow.suggest(MockProvider())
        self.assertIsNone(workflow.suggestion.usage)
        self.assertIsNone(workflow.audit[0].usage)


class StyleLanguagePromptTests(unittest.TestCase):
    def test_styles_validated_and_in_payload(self):
        for style in ("concise", "detailed", "encouraging"):
            payload = build_provider_payload(result(), style=style)
            self.assertEqual(payload["style"], style)
            self.assertEqual(payload["prompt_version"], PROMPT_VERSION)
        with self.assertRaises(ValueError):
            build_provider_payload(result(), style="poetic")

    def test_language_scaffold(self):
        payload = build_provider_payload(result(), language="fr")
        self.assertEqual(payload["language"], "fr")
        self.assertIn("'fr'", payload["instruction"])
        self.assertEqual(validate_comment_options("concise", "yo-ng"),
                         ("concise", "yo-NG"))
        for bad in ("", "english!", "e", "en US", "123"):
            with self.assertRaises(ValueError):
                validate_comment_options("concise", bad)

    def test_payload_still_pii_free_with_options(self):
        text = json.dumps(build_provider_payload(
            result(), style="detailed", language="fr"))
        self.assertNotIn("Private Student Name", text)
        self.assertNotIn("SECRET-ID-123", text)
        self.assertNotIn("Secret Class", text)

    def test_audit_records_prompt_version_style_language(self):
        workflow = CommentWorkflow(result())
        workflow.suggest(MockProvider(), style="concise", language="fr")
        record = workflow.audit[0]
        self.assertEqual(record.prompt_version, PROMPT_VERSION)
        self.assertEqual((record.style, record.language), ("concise", "fr"))
        workflow.approve("Mrs Teacher")
        self.assertEqual(workflow.audit[-1].prompt_version, PROMPT_VERSION)


class MonthlyCapTests(unittest.TestCase):
    def test_cap_arithmetic_and_refusal(self):
        cap = MonthlyCallCap(limit=3, used=2)
        self.assertEqual(cap.remaining, 1)
        cap.check()
        self.assertEqual(cap.record(), 3)
        self.assertEqual(cap.remaining, 0)
        with self.assertRaises(AIMonthlyCapExceeded):
            cap.check()

    def test_no_cap_configured(self):
        cap = MonthlyCallCap()
        self.assertIsNone(cap.remaining)
        cap.check()
        self.assertIsNone(check_monthly_cap(used=999, limit=None))
        self.assertEqual(check_monthly_cap(used=1, limit=5), 4)
        with self.assertRaises(AIMonthlyCapExceeded):
            check_monthly_cap(used=5, limit=5)

    def test_workflow_cap_blocks_before_provider_call(self):
        class CountingProvider(MockProvider):
            calls = 0
            def complete_detailed(self, payload):
                type(self).calls += 1
                return super().complete_detailed(payload)
        workflow = CommentWorkflow(result())
        with self.assertRaises(AIMonthlyCapExceeded):
            workflow.suggest(CountingProvider(),
                             cap=MonthlyCallCap(limit=1, used=1))
        self.assertEqual(CountingProvider.calls, 0)
        cap = MonthlyCallCap(limit=2, used=0)
        workflow.suggest(CountingProvider(), cap=cap)
        self.assertEqual(cap.used, 1)


class EvaluationReportTests(unittest.TestCase):
    def test_adversarial_cases_pass_and_stay_pii_free(self):
        summary = run_evaluation()
        self.assertEqual(summary["cases"], 24)
        self.assertEqual(summary["passed"], 24)
        self.assertEqual(summary["checks"]["no_injection_echo"], "24/24")
        self.assertEqual(summary["checks"]["no_pii_in_payload"], "24/24")
        adv_ids = {s.student_id for s in adversarial_students()}
        self.assertEqual(len(adv_ids), 4)
        for case in summary["details"]:
            if case["student"] in adv_ids:
                self.assertTrue(case["passed"], case)
                self.assertNotIn("ignore previous",
                                 case["comment"].lower())
                self.assertNotIn("999", case["comment"])

    def test_dataset_hash_stable_and_sensitive(self):
        self.assertEqual(dataset_hash(), dataset_hash())
        self.assertEqual(len(dataset_hash()), 64)
        changed = adversarial_students()
        changed[0].scores[0] = SubjectScore(
            changed[0].scores[0].subject, 1, 1)
        self.assertNotEqual(dataset_hash(changed),
                            dataset_hash(adversarial_students()))

    def test_markdown_report_contents(self):
        summary = run_evaluation()
        report = render_markdown_report(summary)
        self.assertIn("# EduAssess AI evaluation report", report)
        self.assertIn("MockProvider", report)
        self.assertIn(PROMPT_VERSION, report)
        self.assertIn(summary["dataset_hash"], report)
        self.assertIn("| no_injection_echo | 24/24 |", report)
        self.assertIn("**24/24**", report)
        self.assertIn("not", report.lower())
        self.assertIn("real-model quality", report)
        self.assertIn("SYN-ADV-001", report)

    def test_cli_eval_report_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = pathlib.Path(tmp) / "eval-report.md"
            self.assertEqual(main(["eval", "--report", str(path)]), 0)
            text = path.read_text(encoding="utf-8")
            self.assertIn("Dataset SHA-256", text)
            self.assertIn("24/24", text)


class PackagingMetadataTests(unittest.TestCase):
    def test_pyproject_complete(self):
        text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        for needle in ('dynamic = ["version"]',
                       'version = { attr = "eduassess.__version__" }',
                       "classifiers", "keywords",
                       "[project.urls]", "eduasses-oss",
                       'django = ["Django>=5.0,<6.0"]',
                       "[tool.setuptools.package-data]",
                       "templates/eduassess_django/*.html"):
            self.assertIn(needle, text)

    def test_manifest_and_docs_exist(self):
        manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
        for needle in ("README.md", "CHANGELOG.md", "LICENSE",
                       "recursive-include docs", "prune dist"):
            self.assertIn(needle, manifest)
        for doc in ("docs/ai-provider-setup.md", "docs/releasing.md"):
            self.assertTrue((ROOT / doc).exists(), doc)
        releasing = (ROOT / "docs/releasing.md").read_text(encoding="utf-8")
        self.assertIn("Do not publish to PyPI", releasing)
        self.assertIn("Never commit `dist/`", releasing)

    def test_version_consistent(self):
        import eduassess
        import eduassess_django
        self.assertEqual(eduassess.__version__, "1.1.0")
        self.assertEqual(eduassess_django.__version__, "1.1.0")
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertIn("## [0.5.0] - 2026-12-17", changelog)


if __name__ == "__main__":
    unittest.main()
