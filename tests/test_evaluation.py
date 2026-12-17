import unittest

from eduassess.cli import demo, main
from eduassess.evaluation import run_evaluation, synthetic_students
from eduassess.gradebook import rank_students
from eduassess.models import GradingConfig


class EvaluationTests(unittest.TestCase):
    def test_synthetic_evaluation_passes(self):
        summary = run_evaluation()
        self.assertEqual(summary["cases"], 24)
        self.assertEqual(summary["passed"], 24)
        for name, score in summary["checks"].items():
            self.assertEqual(score, "24/24", name)
        self.assertIn("synthetic", summary["dataset"])
        self.assertIn("not real-model quality", summary["dataset"])

    def test_dataset_covers_edges_and_subject_range(self):
        students = synthetic_students()
        self.assertGreaterEqual(len(students), 18)
        results = rank_students(students, GradingConfig())
        totals = {s.total for r in results for s in r.subjects}
        subjects = {s.subject for r in results for s in r.subjects}
        # Score edges: zero, perfect, and grade-band borderlines.
        self.assertTrue({0.0, 100.0, 70.0, 69.0, 60.0, 59.0,
                         50.0, 49.0, 45.0, 44.0, 40.0, 39.0} <= totals)
        # Sciences, languages and vocational subjects are represented.
        self.assertTrue({"Physics", "Chemistry", "Biology", "French",
                         "Yoruba Language", "Food and Nutrition",
                         "Technical Drawing"} <= subjects)
        # Single-subject, many-subject and no-score cases exist.
        counts = [len(r.subjects) for r in results]
        self.assertIn(0, counts)
        self.assertIn(1, counts)
        self.assertGreaterEqual(max(counts), 10)
        # Multiple school levels are represented.
        levels = {r.class_name.split()[0] for r in results}
        self.assertTrue({"Primary", "JSS", "SSS"} <= levels)

    def test_demo_smoke(self):
        output = demo()
        self.assertIn("synthetic data", output)
        self.assertIn("Teacher-approved comment", output)
        self.assertIn("Report card PDF rendered:", output)

    def test_cli_eval_exit_code(self):
        self.assertEqual(main(["eval"]), 0)


if __name__ == "__main__":
    unittest.main()
