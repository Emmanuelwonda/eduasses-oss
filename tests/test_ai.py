import json
import os
import unittest
from unittest.mock import patch

from eduassess.ai import (
    AINotConfigured, CommentWorkflow, InvalidAIOutput, MockProvider,
    OpenAICompatibleProvider, build_provider_payload, parse_and_validate,
)
from eduassess.gradebook import rank_students
from eduassess.models import GradingConfig, Student, SubjectScore
from eduassess.report import render_report_card_html


def result():
    student = Student("SECRET-ID-123", "Private Student Name", "Secret Class",
                      [SubjectScore("Mathematics", 34, 48), SubjectScore("English", 30, 44)])
    return rank_students([student], GradingConfig())[0]


class RedactionTests(unittest.TestCase):
    def test_payload_contains_no_pii(self):
        payload_text = json.dumps(build_provider_payload(result()))
        self.assertNotIn("Private Student Name", payload_text)
        self.assertNotIn("SECRET-ID-123", payload_text)
        self.assertNotIn("Secret Class", payload_text)
        self.assertIn("Mathematics", payload_text)


class ValidationTests(unittest.TestCase):
    def test_valid_structured_output(self):
        r = result()
        raw = json.dumps({"comment": f"Average {r.average}. Good work.",
                          "strengths": ["Mathematics"], "next_steps": ["Practice"]})
        self.assertEqual(parse_and_validate(raw, r).strengths, ("Mathematics",))

    def test_invented_score_rejected(self):
        raw = json.dumps({"comment": "Excellent, scored 99 overall.",
                          "strengths": [], "next_steps": []})
        with self.assertRaises(InvalidAIOutput):
            parse_and_validate(raw, result())

    def test_unknown_subject_rejected(self):
        raw = json.dumps({"comment": "Good work.", "strengths": ["Physics"], "next_steps": []})
        with self.assertRaises(InvalidAIOutput):
            parse_and_validate(raw, result())

    def test_non_json_rejected(self):
        with self.assertRaises(InvalidAIOutput):
            parse_and_validate("Great student!", result())


class TeacherGateTests(unittest.TestCase):
    def test_pending_cannot_be_printed(self):
        workflow = CommentWorkflow(result())
        workflow.suggest(MockProvider())
        self.assertEqual(workflow.status, "pending")
        with self.assertRaises(RuntimeError):
            render_report_card_html(result(), workflow)

    def test_approve_then_print_and_audit(self):
        workflow = CommentWorkflow(result())
        workflow.suggest(MockProvider())
        workflow.approve("Mrs Teacher", edited_text="Teacher-edited comment.")
        self.assertEqual(workflow.approved_text, "Teacher-edited comment.")
        self.assertIn("Teacher-edited comment.", render_report_card_html(result(), workflow))
        self.assertEqual([a.action for a in workflow.audit], ["suggested", "edited_and_approved"])

    def test_reject_blocks_use(self):
        workflow = CommentWorkflow(result())
        workflow.suggest(MockProvider())
        workflow.reject("Mrs Teacher")
        with self.assertRaises(RuntimeError):
            workflow.require_approved_text()

    def test_not_configured_is_honest(self):
        workflow = CommentWorkflow(result())
        self.assertEqual(workflow.suggest(None), "not_configured")
        self.assertIsNone(workflow.suggestion)
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(AINotConfigured):
                OpenAICompatibleProvider()


class ReportTests(unittest.TestCase):
    def test_html_escapes_names(self):
        student = Student("S1", "<script>alert(1)</script>", "Demo",
                          [SubjectScore("Maths", 20, 30)])
        ranked = rank_students([student], GradingConfig())[0]
        html = render_report_card_html(ranked)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("&lt;script&gt;", html)


if __name__ == "__main__":
    unittest.main()
