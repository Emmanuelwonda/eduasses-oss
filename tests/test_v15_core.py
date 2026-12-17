"""v1.5 core: CA components, GPA mode, interventions, class lists.

All maths below is hand-computed in the comments. Synthetic data
only; the example grade-point scale and example intervention
thresholds are labelled examples, not national/institutional claims.
"""
import unittest

import eduassess
import eduassess_django
from eduassess.class_lists import (
    ClassListStudent, order_class_list, render_class_list_html,
    render_class_list_pdf,
)
from eduassess.components import (
    AssessmentComponent, components_from_dicts, derive_ca_total,
    validate_components,
)
from eduassess.csv_io import export_students_csv, import_students_csv
from eduassess.gpa import (
    EXAMPLE_GRADE_POINT_SCALE, CourseResult, GradePointBand,
    class_gpa_summary, cumulative_gpa, grade_points_for, semester_gpa,
)
from eduassess.gradebook import StudentResult, SubjectResult
from eduassess.intervention import (
    EXAMPLE_INTERVENTION_RULES, InterventionRules, InterventionStudent,
    TermAverage, flag_interventions, intervention_rules_from_dict,
)
from eduassess.models import Student, SubjectScore
from eduassess.transcript import build_transcript, export_transcript_csv

COMPONENTS = (
    AssessmentComponent("Quiz 1", 10, 20),
    AssessmentComponent("Class test", 20, 30),
    AssessmentComponent("Assignment", 10, 50),
)


class ComponentDerivationTests(unittest.TestCase):
    def test_full_derivation_hand_computed(self):
        # 8/10*20=16, 15/20*30=22.5, 9/10*50=45; 83.5/100*40=33.4
        derived = derive_ca_total(
            {"Quiz 1": 8, "Class test": 15, "Assignment": 9},
            COMPONENTS, 40,
        )
        self.assertEqual(derived.total, 33.4)
        self.assertEqual(derived.present,
                         ("Quiz 1", "Class test", "Assignment"))
        self.assertEqual(derived.missing, ())
        self.assertFalse(derived.renormalised)
        self.assertEqual(derived.source, "components")

    def test_missing_component_excluded_and_renormalised(self):
        # Assignment missing: (16+22.5)/(20+30)*40 = 30.8, not the
        # zero-treated (16+22.5+0)/100*40 = 15.4.
        derived = derive_ca_total(
            {"Quiz 1": 8, "Class test": 15}, COMPONENTS, 40
        )
        self.assertEqual(derived.total, 30.8)
        self.assertEqual(derived.missing, ("Assignment",))
        self.assertTrue(derived.renormalised)
        # None is missing too.
        derived_none = derive_ca_total(
            {"Quiz 1": 8, "Class test": 15, "Assignment": None},
            COMPONENTS, 40,
        )
        self.assertEqual(derived_none.total, 30.8)

    def test_recorded_zero_counts_in_full(self):
        # (0 + 30 + 50)/100*40 = 32.0
        derived = derive_ca_total(
            {"Quiz 1": 0, "Class test": 20, "Assignment": 10},
            COMPONENTS, 40,
        )
        self.assertEqual(derived.total, 32.0)
        self.assertFalse(derived.renormalised)

    def test_no_component_scores_returns_none(self):
        self.assertIsNone(derive_ca_total({}, COMPONENTS, 40))
        self.assertIsNone(
            derive_ca_total({"Quiz 1": None}, COMPONENTS, 40)
        )
        self.assertIsNone(derive_ca_total({}, (), 40))

    def test_weights_are_relative_and_scale_to_ca_max(self):
        # Same ratios, weights x10, CA max 30: 83.5% of 30 = 25.05
        scaled = tuple(
            AssessmentComponent(c.name, c.max_score, c.weight * 10)
            for c in COMPONENTS
        )
        derived = derive_ca_total(
            {"Quiz 1": 8, "Class test": 15, "Assignment": 9},
            scaled, 30,
        )
        self.assertEqual(derived.total, 25.05)

    def test_rounding_to_two_decimals(self):
        one = (AssessmentComponent("Only", 3, 1),)
        self.assertEqual(
            derive_ca_total({"Only": 1}, one, 40).total, 13.33
        )
        self.assertEqual(
            derive_ca_total({"Only": 2}, one, 40).total, 26.67
        )
        # Exact half-cent case: 118.75/2000*40 = 2.375 -> 2.38.
        wide = (AssessmentComponent("Wide", 2000, 1),)
        derived = derive_ca_total({"Wide": 118.75}, wide, 40)
        self.assertEqual(derived.unrounded_total, 2.375)
        self.assertEqual(derived.total, 2.38)

    def test_config_validation(self):
        with self.assertRaises(ValueError):
            AssessmentComponent("Quiz", 0, 20)  # max must be > 0
        with self.assertRaises(ValueError):
            AssessmentComponent("Quiz", 10, 0)  # weight positive
        with self.assertRaises(ValueError):
            AssessmentComponent("Quiz", 10, -5)
        with self.assertRaises(ValueError):
            AssessmentComponent("  ", 10, 20)
        with self.assertRaises(ValueError):
            validate_components([
                AssessmentComponent("Quiz", 10, 20),
                AssessmentComponent("quiz", 10, 20),  # duplicate
            ])
        self.assertEqual(validate_components([]), ())
        from_dicts = components_from_dicts([
            {"name": "Quiz 1", "max_score": 10, "weight": 20},
            {"name": "Test", "max": 20, "weight": 30},
        ])
        self.assertEqual([c.name for c in from_dicts],
                         ["Quiz 1", "Test"])

    def test_score_validation(self):
        with self.assertRaises(ValueError):
            derive_ca_total({"Unknown": 5}, COMPONENTS, 40)
        with self.assertRaises(ValueError):
            derive_ca_total({"Quiz 1": 11}, COMPONENTS, 40)
        with self.assertRaises(ValueError):
            derive_ca_total({"Quiz 1": -1}, COMPONENTS, 40)
        with self.assertRaises(ValueError):
            derive_ca_total({"Quiz 1": 5}, COMPONENTS, 0)
        # Case-insensitive name match.
        self.assertEqual(
            derive_ca_total({"quiz 1": 10}, COMPONENTS, 40).total, 40.0
        )


class GpaTests(unittest.TestCase):
    SEMESTER_1 = [
        CourseResult("Mathematics", 80, 3),   # A=5, 15 QP
        CourseResult("English", 55, 2),       # C=3, 6 QP
        CourseResult("Physics", 45, 1),       # D=2, 2 QP
    ]
    SEMESTER_2 = [
        CourseResult("Mathematics", 65, 3),   # B=4, 12 QP
        CourseResult("English", 75, 2),       # A=5, 10 QP
    ]

    def test_semester_gpa_hand_computed(self):
        result = semester_gpa(self.SEMESTER_1)
        self.assertEqual(result.quality_points, 23.0)
        self.assertEqual(result.total_credit_units, 6.0)
        self.assertEqual(result.gpa, 3.83)  # 23/6 = 3.8333

    def test_cgpa_is_unit_weighted_not_mean_of_gpas(self):
        # (23+22)/(6+5) = 45/11 = 4.0909 -> 4.09. The mean of the
        # semester GPAs would be (3.83+4.4)/2 = 4.12 -- wrong.
        result = cumulative_gpa([self.SEMESTER_1, self.SEMESTER_2])
        self.assertEqual(result.gpa, 4.09)
        self.assertEqual(result.total_credit_units, 11.0)
        self.assertEqual(result.quality_points, 45.0)

    def test_no_units_is_no_data_never_zero(self):
        result = semester_gpa([
            CourseResult("Mathematics", 80),
            CourseResult("English", 55, None),
        ])
        self.assertIsNone(result.gpa)
        self.assertEqual(result.total_credit_units, 0)
        self.assertEqual(result.excluded_subjects,
                         ("Mathematics", "English"))

    def test_subject_without_units_excluded_but_named(self):
        result = semester_gpa(
            self.SEMESTER_1 + [CourseResult("Art", 90)]
        )
        self.assertEqual(result.gpa, 3.83)
        self.assertEqual(result.excluded_subjects, ("Art",))

    def test_example_scale_is_labelled_example(self):
        self.assertEqual(
            max(b.points for b in EXAMPLE_GRADE_POINT_SCALE), 5.0
        )
        self.assertEqual(grade_points_for(70), 5.0)
        self.assertEqual(grade_points_for(69.99), 4.0)
        self.assertEqual(grade_points_for(39.99), 0.0)

    def test_custom_scale(self):
        scale = (
            GradePointBand("Pass", 50, 100, 4.0),
            GradePointBand("Fail", 0, 49.99, 0.0),
        )
        result = semester_gpa(
            [CourseResult("M", 60, 2), CourseResult("E", 40, 2)],
            scale,
        )
        self.assertEqual(result.gpa, 2.0)  # (8+0)/4
        with self.assertRaises(ValueError):
            grade_points_for(60, (GradePointBand("A", 70, 100, 5),))
        with self.assertRaises(ValueError):
            semester_gpa(
                [CourseResult("M", 60, 2)],
                (GradePointBand("A", 60, 100, 5),
                 GradePointBand("B", 50, 70, 4)),  # overlap
            )

    def test_course_validation(self):
        with self.assertRaises(ValueError):
            CourseResult("M", 80, 0)
        with self.assertRaises(ValueError):
            CourseResult("M", 101, 2)

    def test_class_gpa_summary_denominator(self):
        summary = class_gpa_summary([3.83, None, 4.4])
        self.assertEqual(summary["students_with_gpa"], 2)
        self.assertEqual(summary["mean_gpa"], 4.12)  # 8.23/2=4.115
        self.assertEqual(summary["highest_gpa"], 4.4)
        empty = class_gpa_summary([None, None])
        self.assertEqual(empty["students_with_gpa"], 0)
        self.assertIsNone(empty["mean_gpa"])

    def test_transcript_gpa_section(self):
        def result(term, subjects, average):
            return StudentResult(
                "S1", "Ada", "JSS 2", tuple(subjects), average,
                term=term, session="2026/2027",
            )

        transcript = build_transcript(
            [
                result("Term 1", [
                    SubjectResult("Mathematics", 80, "A"),
                    SubjectResult("English", 55, "C"),
                    SubjectResult("Physics", 45, "D"),
                ], 60.0),
                result("Term 2", [
                    SubjectResult("Mathematics", 65, "B"),
                    SubjectResult("English", 75, "A"),
                ], 70.0),
            ],
            credit_units={"Mathematics": 3, "English": 2,
                          "Physics": 1},
        )
        self.assertEqual(transcript.entries[0].gpa, 3.83)
        self.assertEqual(transcript.entries[1].gpa, 4.4)
        self.assertEqual(transcript.cgpa, 4.09)
        self.assertEqual(transcript.total_credit_units, 11.0)
        data = transcript.to_dict()
        self.assertEqual(data["cgpa"], 4.09)
        self.assertEqual(data["entries"][0]["gpa"], 3.83)
        csv_text = export_transcript_csv(transcript)
        self.assertIn("term_gpa", csv_text.splitlines()[0])
        self.assertIn("4.09", csv_text)

    def test_transcript_without_units_unchanged(self):
        transcript = build_transcript([
            StudentResult(
                "S1", "Ada", "JSS 2",
                (SubjectResult("Mathematics", 80, "A"),), 80.0,
                term="Term 1", session="2026/2027",
            )
        ])
        self.assertIsNone(transcript.cgpa)
        self.assertNotIn("cgpa", transcript.to_dict())
        self.assertNotIn(
            "gpa", transcript.to_dict()["entries"][0]
        )
        self.assertNotIn(
            "term_gpa", export_transcript_csv(transcript)
        )


class InterventionTests(unittest.TestCase):
    RULES = InterventionRules(
        core_subjects=("Mathematics", "English"),
        core_pass_mark=40, decline_points=10,
        attendance_min_percent=75,
    )

    def student(self, **kwargs):
        defaults = dict(
            student_id="S1", name="Ada", class_name="JSS 2",
            subject_totals=(("Mathematics", 35), ("English", 60),
                            ("Art", 20)),
            term_averages=(
                TermAverage("2026/2027", "Term 1", 70),
                TermAverage("2026/2027", "Term 2", 55),
            ),
            attendance_present=60, attendance_total=100,
        )
        defaults.update(kwargs)
        return InterventionStudent(**defaults)

    def test_all_three_reasons_with_denominators(self):
        (flag,) = flag_interventions([self.student()], self.RULES)
        codes = [r.code for r in flag.reasons]
        self.assertEqual(codes, [
            "core_below_pass", "declining_trend", "attendance_risk",
        ])
        # Art (20) is not a core subject: only Mathematics flags.
        self.assertIn("Mathematics 35", flag.reasons[0].message)
        self.assertIn("fell 15 points", flag.reasons[1].message)
        self.assertIn("60% (60 of 100", flag.reasons[2].message)
        self.assertEqual(flag.denominators, {
            "core_subjects_recorded": 2,
            "terms_with_averages": 2,
            "attendance_days_recorded": 100,
        })

    def test_no_data_never_flags(self):
        student = self.student(
            subject_totals=(), term_averages=(),
            attendance_present=None, attendance_total=None,
        )
        self.assertEqual(flag_interventions([student], self.RULES), [])
        one_term = self.student(
            subject_totals=(("Mathematics", 80),),
            term_averages=(TermAverage("", "Term 1", 30),),
            attendance_present=0, attendance_total=0,
        )
        self.assertEqual(
            flag_interventions([one_term], self.RULES), []
        )

    def test_boundaries(self):
        # Exactly at the pass mark / attendance threshold: no flag.
        ok = self.student(
            subject_totals=(("Mathematics", 40),),
            term_averages=(
                TermAverage("", "Term 1", 60),
                TermAverage("", "Term 2", 51),  # drop 9 < 10
            ),
            attendance_present=75, attendance_total=100,
        )
        self.assertEqual(flag_interventions([ok], self.RULES), [])
        # Drop of exactly the threshold flags.
        edge = self.student(
            subject_totals=(("Mathematics", 80),),
            term_averages=(
                TermAverage("", "Term 1", 60),
                TermAverage("", "Term 2", 50),
            ),
            attendance_present=90, attendance_total=100,
        )
        (flag,) = flag_interventions([edge], self.RULES)
        self.assertEqual([r.code for r in flag.reasons],
                         ["declining_trend"])

    def test_example_rules_have_no_core_subjects(self):
        self.assertEqual(EXAMPLE_INTERVENTION_RULES.core_subjects, ())
        rules = intervention_rules_from_dict({
            "core_subjects": ["Mathematics"],
            "attendance_min_percent": 80,
        })
        self.assertEqual(rules.core_subjects, ("Mathematics",))
        self.assertEqual(rules.attendance_min_percent, 80.0)
        self.assertEqual(rules.core_pass_mark, 40.0)  # example kept
        with self.assertRaises(ValueError):
            intervention_rules_from_dict({"bogus": 1})
        with self.assertRaises(ValueError):
            InterventionRules(core_pass_mark=101)


class ClassListTests(unittest.TestCase):
    STUDENTS = [
        ClassListStudent("S3", "Chidi"),
        ClassListStudent("S1", "Ada"),
        ClassListStudent("S2", "Bola"),
        ClassListStudent("S4", "Dara"),
    ]

    def test_alphabetical_order(self):
        ordered = order_class_list(self.STUDENTS)
        self.assertEqual(
            [s.name for s in ordered],
            ["Ada", "Bola", "Chidi", "Dara"],
        )

    def test_random_seating_deterministic_with_seed(self):
        first = order_class_list(
            self.STUDENTS, order="random", seed=7
        )
        second = order_class_list(
            list(reversed(self.STUDENTS)), order="random", seed=7
        )
        self.assertEqual(first, second)  # input order irrelevant
        self.assertEqual(
            sorted(s.name for s in first),
            ["Ada", "Bola", "Chidi", "Dara"],
        )
        with self.assertRaises(ValueError):
            order_class_list(self.STUDENTS, order="random")
        with self.assertRaises(ValueError):
            render_class_list_html(
                "register", self.STUDENTS, order="random", seed=7
            )

    def test_html_kinds_and_branding(self):
        branding = {
            "name": "Synthetic School", "motto": "Learn",
            "primary_colour": "#14532d",
        }
        register = render_class_list_html(
            "register", self.STUDENTS, class_name="JSS 2",
            term="Term 1", session="2026/2027", branding=branding,
        )
        self.assertIn("Synthetic School", register)
        self.assertIn("Class register list", register)
        self.assertIn("<th>Mark</th>", register)
        sheet = render_class_list_html(
            "score_sheet", self.STUDENTS, class_name="JSS 2",
            subject="Mathematics",
            score_columns=["Quiz 1 (max 10)", "Exam", "Total"],
        )
        self.assertIn("Blank score sheet", sheet)
        self.assertIn("Quiz 1 (max 10)", sheet)
        seating = render_class_list_html(
            "seating", self.STUDENTS, order="random", seed=7
        )
        self.assertIn("random order, seed 7", seating)
        self.assertIn("<th>Seat</th>", seating)

    def test_html_escapes_names(self):
        html_text = render_class_list_html(
            "register",
            [ClassListStudent("S<1>", "<script>Ada</script>")],
        )
        self.assertNotIn("<script>Ada", html_text)
        self.assertIn("&lt;script&gt;", html_text)

    def test_pdf_kinds(self):
        for kind in ("register", "score_sheet", "seating"):
            pdf = render_class_list_pdf(
                kind, self.STUDENTS, class_name="JSS 2",
                order="random" if kind == "seating" else "alphabetical",
                seed=7 if kind == "seating" else None,
                branding={"name": "Synthetic School"},
            )
            self.assertTrue(pdf.startswith(b"%PDF"), kind)


class CsvComponentTests(unittest.TestCase):
    TEXT = (
        "student_id,name,class_name,subject,ca_score,exam_score,"
        "ca_max,exam_max,term,session,credit_units,"
        "component:Quiz 1,component:Assignment\n"
        "S1,Ada,JSS 2,Mathematics,30,45,40,60,Term 1,2026/2027,3,8,\n"
        "S1,Ada,JSS 2,English,25,40,40,60,Term 1,2026/2027,,,\n"
    )

    def test_import_component_and_credit_columns(self):
        (student,) = import_students_csv(self.TEXT)
        maths, english = student.scores
        self.assertEqual(maths.component_scores, (("Quiz 1", 8.0),))
        self.assertEqual(maths.credit_units, 3.0)
        self.assertEqual(english.component_scores, ())
        self.assertIsNone(english.credit_units)

    def test_export_round_trip(self):
        students = import_students_csv(self.TEXT)
        exported = export_students_csv(students)
        header = exported.splitlines()[0]
        self.assertIn("credit_units", header)
        self.assertIn("component:Quiz 1", header)
        (again,) = import_students_csv(exported)
        self.assertEqual(
            again.scores[0].component_scores, (("Quiz 1", 8.0),)
        )
        self.assertEqual(again.scores[0].credit_units, 3.0)

    def test_export_without_components_unchanged_header(self):
        student = Student(
            "S1", "Ada", "JSS 2",
            [SubjectScore("Mathematics", 30, 45)],
            term="Term 1", session="2026/2027",
        )
        header = export_students_csv([student]).splitlines()[0]
        self.assertEqual(
            header,
            "student_id,name,class_name,subject,ca_score,exam_score,"
            "ca_max,exam_max,term,session",
        )


class VersionTests(unittest.TestCase):
    def test_version_and_exports(self):
        self.assertEqual(eduassess.__version__, "1.8.0")
        self.assertEqual(eduassess_django.__version__, "1.8.0")
        for name in (
            "AssessmentComponent", "derive_ca_total", "semester_gpa",
            "cumulative_gpa", "flag_interventions",
            "render_class_list_html", "EXAMPLE_GRADE_POINT_SCALE",
            "EXAMPLE_INTERVENTION_RULES",
        ):
            self.assertIn(name, eduassess.__all__)


if __name__ == "__main__":
    unittest.main()
