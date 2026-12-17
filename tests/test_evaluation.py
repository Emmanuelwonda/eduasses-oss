import unittest

from eduassess.cli import demo, main
from eduassess.evaluation import run_evaluation


class EvaluationTests(unittest.TestCase):
    def test_synthetic_evaluation_passes(self):
        summary = run_evaluation()
        self.assertEqual(summary["cases"], 6)
        self.assertEqual(summary["passed"], 6)
        for name, score in summary["checks"].items():
            self.assertEqual(score, "6/6", name)

    def test_demo_smoke(self):
        output = demo()
        self.assertIn("synthetic data", output)
        self.assertIn("Teacher-approved comment", output)

    def test_cli_eval_exit_code(self):
        self.assertEqual(main(["eval"]), 0)


if __name__ == "__main__":
    unittest.main()
