import unittest

from eduassess.csv_io import export_results_csv, export_students_csv, import_students_csv
from eduassess.gradebook import class_summary, grade_for, rank_students, weighted_total
from eduassess.models import GradeBand, GradingConfig, Student, SubjectScore


def student(sid, name, scores):
    return Student(sid, name, "Demo", [SubjectScore(s, ca, ex) for s, ca, ex in scores])


class WeightingTests(unittest.TestCase):
    def test_default_weighting(self):
        # CA 34/40=85%, exam 48/60=80% -> 85*.4 + 80*.6 = 82
        self.assertEqual(weighted_total(SubjectScore("Maths", 34, 48), GradingConfig()), 82.0)

    def test_custom_weighting_and_maximums(self):
        config = GradingConfig(ca_weight=30, exam_weight=70)
        score = SubjectScore("Maths", 15, 35, ca_max=30, exam_max=70)
        self.assertEqual(weighted_total(score, config), 50.0)

    def test_weights_must_sum_to_100(self):
        with self.assertRaises(ValueError):
            GradingConfig(ca_weight=40, exam_weight=50)

    def test_score_out_of_range_rejected(self):
        with self.assertRaises(ValueError):
            SubjectScore("Maths", 41, 10)


class BandTests(unittest.TestCase):
    def test_example_bands(self):
        config = GradingConfig()
        self.assertEqual(grade_for(70, config), "A")
        self.assertEqual(grade_for(69.99, config), "B")
        self.assertEqual(grade_for(0, config), "F")

    def test_custom_bands(self):
        config = GradingConfig(bands=(GradeBand("Pass", 50, 100), GradeBand("Fail", 0, 49.99)))
        self.assertEqual(grade_for(50, config), "Pass")
        self.assertEqual(grade_for(49.99, config), "Fail")

    def test_uncovered_total_rejected(self):
        config = GradingConfig(bands=(GradeBand("Pass", 50, 100),))
        with self.assertRaises(ValueError):
            grade_for(10, config)


class RankingTests(unittest.TestCase):
    def test_competition_ranking_with_ties(self):
        students = [
            student("1", "Ada", [("Maths", 40, 60)]),
            student("2", "Bola", [("Maths", 32, 48)]),
            student("3", "Chidi", [("Maths", 32, 48)]),
            student("4", "Dara", [("Maths", 20, 30)]),
        ]
        ranked = rank_students(students, GradingConfig())
        self.assertEqual([r.position for r in ranked], [1, 2, 2, 4])

    def test_class_summary(self):
        ranked = rank_students([student("1", "Ada", [("Maths", 40, 60)]),
                                student("2", "Bola", [("Maths", 20, 30)])], GradingConfig())
        summary = class_summary(ranked)
        self.assertEqual(summary["students"], 2)
        self.assertEqual(summary["class_average"], 75.0)


class CsvTests(unittest.TestCase):
    def test_round_trip(self):
        students = [student("S1", "Ada Lovelace", [("Maths", 34, 48), ("English", 30, 44)]),
                    student("S2", "Bola Ahmed", [("Maths", 20, 30)])]
        imported = import_students_csv(export_students_csv(students))
        self.assertEqual(len(imported), 2)
        self.assertEqual(imported[0].name, "Ada Lovelace")
        self.assertEqual(len(imported[0].scores), 2)
        self.assertEqual(imported[0].scores[0].ca_score, 34.0)

    def test_missing_column_rejected(self):
        with self.assertRaises(ValueError):
            import_students_csv("student_id,name\nS1,Ada\n")

    def test_results_export_has_header_and_rows(self):
        ranked = rank_students([student("S1", "Ada", [("Maths", 34, 48)])], GradingConfig())
        lines = export_results_csv(ranked).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("position", lines[0])


if __name__ == "__main__":
    unittest.main()
