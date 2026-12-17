"""v1.8 core: rubrics, mastery, assignment helpers (synthetic)."""
import datetime
import unittest

import eduassess
from eduassess.assignments import scale_to_max, submission_is_late
from eduassess.mastery import Evidence, compute_mastery
from eduassess.rubrics import (
    grade_rubric, parse_rubric_spec, render_rubric_html,
    rubric_from_dicts, rubric_to_dicts, validate_rubric,
)

SPEC = (
    "Content | 2 | Excellent:4:Full and accurate; "
    "Good:3:Mostly complete; Weak:1:Gaps\n"
    "Presentation | 1 | Clear:2:Neat; Messy:0:Hard to read\n"
)


class RubricTests(unittest.TestCase):
    def test_parse_and_weighted_grade_maths(self):
        rubric = parse_rubric_spec("Essay rubric", SPEC)
        self.assertEqual(validate_rubric(rubric), [])
        grade = grade_rubric(
            rubric, {"Content": "Good", "Presentation": "Clear"}
        )
        # Content 2*(3/4)=1.5, Presentation 1*(2/2)=1 -> 2.5/3
        self.assertEqual(grade.weighted_total, 2.5)
        self.assertEqual(grade.weighted_max, 3.0)
        self.assertEqual(grade.percent, 83.33)
        self.assertEqual(grade.scaled_to(10), 8.33)
        self.assertEqual(len(grade.per_criterion), 2)

    def test_round_trip_dicts(self):
        rubric = parse_rubric_spec("Essay rubric", SPEC)
        again = rubric_from_dicts("Essay rubric", rubric_to_dicts(rubric))
        self.assertEqual(again, rubric)

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            parse_rubric_spec("X", "Only | 1 | One:1:desc")
        with self.assertRaises(ValueError):
            parse_rubric_spec(
                "X",
                "A | 0 | Hi:2:x; Lo:1:y\n",
            )
        with self.assertRaises(ValueError):
            parse_rubric_spec(
                "X",
                "A | 1 | Hi:2:x; Hi:1:y\n",
            )
        with self.assertRaises(ValueError):
            parse_rubric_spec("X", "not a rubric line at all |")
        with self.assertRaises(ValueError):
            rubric_from_dicts("", [])

    def test_grade_requires_every_criterion_and_known_level(self):
        rubric = parse_rubric_spec("Essay rubric", SPEC)
        with self.assertRaises(ValueError):
            grade_rubric(rubric, {"Content": "Good"})
        with self.assertRaises(ValueError):
            grade_rubric(
                rubric,
                {"Content": "Superb", "Presentation": "Clear"},
            )
        with self.assertRaises(ValueError):
            grade_rubric(
                rubric,
                {"Content": "Good", "Presentation": "Clear",
                 "Extra": "Clear"},
            )
        # Case-insensitive matching.
        grade = grade_rubric(
            rubric, {"content": "excellent", "presentation": "messy"}
        )
        self.assertEqual(grade.percent, 66.67)

    def test_render_html_escapes(self):
        rubric = parse_rubric_spec(
            "<b>Rubric</b>",
            "Content | 1 | Good:2:<script>x</script>; Weak:0:No",
        )
        page = render_rubric_html(rubric, school_name="Demo <School>")
        self.assertIn("&lt;b&gt;Rubric&lt;/b&gt;", page)
        self.assertNotIn("<script>x</script>", page)
        self.assertIn("weight 1", page)


class MasteryTests(unittest.TestCase):
    def test_insufficient_evidence_never_fake_percent(self):
        result = compute_mastery([Evidence(9, 10, source="quiz")])
        self.assertEqual(result.status, "insufficient_evidence")
        self.assertIsNone(result.percent)
        self.assertEqual(result.evidence_count, 1)
        self.assertEqual(result.min_evidence, 3)
        self.assertEqual((result.earned, result.possible), (9.0, 10.0))
        self.assertIn("Insufficient evidence (1/3)", result.label)
        empty = compute_mastery([])
        self.assertIsNone(empty.percent)
        self.assertEqual(empty.evidence_count, 0)

    def test_weighted_percent_and_statuses(self):
        result = compute_mastery([
            Evidence(8, 10), Evidence(6, 10), Evidence(10, 10),
        ])
        self.assertEqual(result.percent, 80.0)
        self.assertEqual(result.status, "secure")
        self.assertEqual((result.earned, result.possible), (24.0, 30.0))
        developing = compute_mastery([
            Evidence(5, 10), Evidence(6, 10), Evidence(4, 10),
        ])
        self.assertEqual(developing.percent, 50.0)
        self.assertEqual(developing.status, "developing")
        beginning = compute_mastery(
            [Evidence(1, 10), Evidence(2, 10)],
            min_evidence=2,
        )
        self.assertEqual(beginning.status, "beginning")
        weighted = compute_mastery([
            Evidence(10, 10, weight=3), Evidence(0, 10),
            Evidence(0, 10),
        ])
        self.assertEqual(weighted.percent, 60.0)
        self.assertEqual((weighted.earned, weighted.possible),
                         (30.0, 50.0))

    def test_invalid_evidence_rejected(self):
        with self.assertRaises(ValueError):
            compute_mastery([Evidence(11, 10)] * 3)
        with self.assertRaises(ValueError):
            compute_mastery([Evidence(1, 0)] * 3)
        with self.assertRaises(ValueError):
            compute_mastery([Evidence(1, 10, weight=0)] * 3)
        with self.assertRaises(ValueError):
            compute_mastery([], min_evidence=0)


class AssignmentHelperTests(unittest.TestCase):
    def test_late_rule(self):
        due = datetime.datetime(2026, 12, 20, 12, 0)
        self.assertFalse(submission_is_late(due, due))
        self.assertFalse(submission_is_late(
            due - datetime.timedelta(minutes=1), due))
        self.assertTrue(submission_is_late(
            due + datetime.timedelta(seconds=1), due))
        self.assertFalse(submission_is_late(None, due))

    def test_scale_to_max(self):
        self.assertEqual(scale_to_max(8.33, 10, 5), 4.17)
        self.assertEqual(scale_to_max(10, 10, 10), 10.0)
        with self.assertRaises(ValueError):
            scale_to_max(11, 10, 5)
        with self.assertRaises(ValueError):
            scale_to_max(5, 0, 5)


class ExportTests(unittest.TestCase):
    def test_version_and_exports(self):
        self.assertEqual(eduassess.__version__, "1.8.0")
        for name in (
            "Rubric", "grade_rubric", "parse_rubric_spec",
            "compute_mastery", "Evidence", "submission_is_late",
            "scale_to_max", "render_rubric_html",
        ):
            self.assertIn(name, eduassess.__all__)
            self.assertTrue(hasattr(eduassess, name))


if __name__ == "__main__":
    unittest.main()
