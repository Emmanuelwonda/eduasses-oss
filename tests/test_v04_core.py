"""v0.4 core: attendance, domains, remarks, promotion, transcript, dry run."""
import io
import json
import unittest
import zipfile

from eduassess.ai import CommentWorkflow, MockProvider
from eduassess.bulk import BulkEntry, build_bulk_report_zip
from eduassess.cli import main as cli_main
from eduassess.csv_io import validate_students_csv
from eduassess.domains import (
    AttendanceSummary, DomainConfig, DomainRating, PromotionRules,
    Remark, ReportCardExtras, evaluate_promotion, validate_domain_ratings,
)
from eduassess.gradebook import GradingConfig, rank_students, student_result
from eduassess.models import Student, SubjectScore
from eduassess.pdf_report import render_report_card_pdf
from eduassess.report import render_report_card_html
from eduassess.transcript import (
    build_transcript, export_transcript_csv, render_transcript_html,
    render_transcript_pdf,
)


def make_student(sid="S1", scores=(("Mathematics", 34, 48), ("English", 30, 42)),
                 term="Term 1", session="2026/2027"):
    return Student(
        sid, f"Synthetic {sid}", "JSS 2",
        [SubjectScore(name, ca, exam) for name, ca, exam in scores],
        term=term, session=session,
    )


def result_for(scores=(("Mathematics", 34, 48), ("English", 30, 42)), **kw):
    return student_result(make_student(scores=scores, **kw), GradingConfig())


def full_extras(result=None):
    return ReportCardExtras(
        attendance=AttendanceSummary(57, 3),
        domain_ratings=(
            DomainRating("psychomotor", "Handwriting", 4, rated_by="Mrs T"),
            DomainRating("affective", "Punctuality", 5, rated_by="Mrs T"),
        ),
        remarks=(
            Remark("class_teacher", "Focused and kind.", "Mrs T"),
            Remark("principal", "Keep it up.", "Dr P"),
        ),
        promotion=evaluate_promotion(
            result or result_for(),
            PromotionRules(core_subjects=("Mathematics", "English")),
        ),
    )


class AttendanceTests(unittest.TestCase):
    def test_percentage_and_total_default(self):
        a = AttendanceSummary(57, 3)
        self.assertEqual(a.total_days, 60)
        self.assertEqual(a.percentage, 95.0)

    def test_total_may_exceed_present_plus_absent(self):
        a = AttendanceSummary(50, 5, total_days=60)
        self.assertEqual(a.percentage, 83.33)

    def test_invalid_attendance_rejected(self):
        for args in [(-1, 0), (0, -1), (10, 5, 12), (0, 0), (1.5, 2), (True, 2)]:
            with self.assertRaises(ValueError, msg=str(args)):
                AttendanceSummary(*args)


class DomainRatingTests(unittest.TestCase):
    def test_rating_scale_validation(self):
        for bad in (0, 6, 3.5, "4", True):
            with self.assertRaises(ValueError):
                DomainRating("affective", "Punctuality", bad)

    def test_unknown_domain_and_trait_rejected(self):
        with self.assertRaises(ValueError):
            DomainRating("cognitive", "Punctuality", 4)
        with self.assertRaises(ValueError):
            validate_domain_ratings(
                [DomainRating("affective", "Teleportation", 4)]
            )

    def test_duplicate_trait_rejected(self):
        with self.assertRaises(ValueError):
            validate_domain_ratings([
                DomainRating("affective", "Punctuality", 4),
                DomainRating("affective", "Punctuality", 5),
            ])

    def test_school_configured_traits(self):
        config = DomainConfig(affective_traits=("Respect",),
                              psychomotor_traits=("Football",))
        ratings = validate_domain_ratings(
            [DomainRating("affective", "Respect", 3)], config
        )
        self.assertEqual(ratings[0].trait, "Respect")
        with self.assertRaises(ValueError):
            validate_domain_ratings(
                [DomainRating("affective", "Punctuality", 3)], config
            )


class RemarkTests(unittest.TestCase):
    def test_author_required(self):
        with self.assertRaises(ValueError):
            Remark("principal", "Well done.", "  ")

    def test_role_and_text_validated(self):
        with self.assertRaises(ValueError):
            Remark("parent", "Well done.", "Mrs T")
        with self.assertRaises(ValueError):
            Remark("principal", " ", "Dr P")

    def test_one_remark_per_role(self):
        with self.assertRaises(ValueError):
            ReportCardExtras(remarks=(
                Remark("principal", "One.", "Dr P"),
                Remark("principal", "Two.", "Dr P"),
            ))


class PromotionTests(unittest.TestCase):
    def test_promoted_with_reasons_citing_numbers(self):
        decision = evaluate_promotion(
            result_for(), PromotionRules(core_subjects=("Mathematics",))
        )
        self.assertEqual(decision.decision, "promoted")
        self.assertTrue(any("Average" in r for r in decision.reasons))
        self.assertTrue(any("Mathematics" in r for r in decision.reasons))

    def test_not_promoted_low_average_and_failures(self):
        result = result_for(scores=(
            ("Mathematics", 5, 5), ("English", 5, 5), ("Biology", 5, 5),
        ))
        decision = evaluate_promotion(result, PromotionRules())
        self.assertEqual(decision.decision, "not_promoted")
        self.assertEqual(len(decision.failed_subjects), 3)

    def test_core_subject_failure_blocks_promotion(self):
        result = result_for(scores=(
            ("Mathematics", 5, 5), ("English", 38, 58),
        ))
        decision = evaluate_promotion(
            result, PromotionRules(min_average=30, core_subjects=("Mathematics",))
        )
        self.assertEqual(decision.decision, "not_promoted")

    def test_missing_core_subject_is_review(self):
        decision = evaluate_promotion(
            result_for(), PromotionRules(core_subjects=("Chemistry",))
        )
        self.assertEqual(decision.decision, "review")
        self.assertTrue(any("Chemistry" in r for r in decision.reasons))

    def test_no_subjects_is_review(self):
        result = student_result(make_student(scores=()), GradingConfig())
        decision = evaluate_promotion(result)
        self.assertEqual(decision.decision, "review")
        self.assertIsNone(decision.average)

    def test_rules_validation(self):
        with self.assertRaises(ValueError):
            PromotionRules(min_average=101)
        with self.assertRaises(ValueError):
            PromotionRules(max_failed_subjects=-1)


class ReportExtrasRenderingTests(unittest.TestCase):
    def test_html_includes_extras_and_escapes(self):
        result = result_for()
        extras = ReportCardExtras(
            attendance=AttendanceSummary(57, 3),
            domain_ratings=(DomainRating("affective", "Punctuality", 5),),
            remarks=(Remark("principal", "<script>alert(1)</script>", "Dr P"),),
            promotion=evaluate_promotion(result),
        )
        html = render_report_card_html(result, extras=extras)
        self.assertIn("Attendance: 95.0%", html)
        self.assertIn("Punctuality", html)
        self.assertIn("5 / 5", html)
        self.assertIn("Principal&#x27;s remark", html)
        self.assertNotIn("<script>alert(1)</script>", html)
        self.assertIn("Promoted", html)

    def test_html_omits_absent_sections(self):
        html = render_report_card_html(result_for())
        self.assertNotIn("Attendance", html)
        self.assertNotIn("domain</h2>", html)
        self.assertNotIn("remark</h2>", html)

    def test_pdf_includes_extras(self):
        result = result_for()
        pdf = render_report_card_pdf(result, extras=full_extras(result))
        self.assertTrue(pdf.startswith(b"%PDF"))
        for text in (b"Attendance", b"95", b"Punctuality", b"Handwriting",
                     b"Focused and kind", b"Mrs T", b"Promoted"):
            self.assertIn(text, pdf)

    def test_pdf_omits_absent_sections(self):
        pdf = render_report_card_pdf(result_for())
        self.assertNotIn(b"Attendance", pdf)
        self.assertNotIn(b"Promoted", pdf)

    def test_bulk_zip_carries_extras(self):
        result = rank_students([make_student()], GradingConfig())[0]
        workflow = CommentWorkflow(result)
        workflow.suggest(MockProvider())
        workflow.approve("Mrs T")
        zip_bytes, manifest = build_bulk_report_zip([
            BulkEntry(result, workflow, extras=full_extras(result)),
        ])
        self.assertEqual(len(manifest["included"]), 1)
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            pdf = archive.read(manifest["included"][0]["file"])
        self.assertIn(b"Punctuality", pdf)
        self.assertIn(b"Attendance", pdf)


class TranscriptTests(unittest.TestCase):
    def setUp(self):
        config = GradingConfig()
        self.results = [
            student_result(make_student(
                scores=(("Mathematics", 20, 30),), term="Term 1"), config),
            student_result(make_student(
                scores=(("Mathematics", 40, 60), ("English", 40, 60)),
                term="Term 2"), config),
        ]

    def test_cumulative_average_weighted_by_subjects(self):
        transcript = build_transcript(self.results)
        # (50 + 100 + 100) / 3 subjects = 83.33
        self.assertEqual(transcript.cumulative_average, 83.33)
        self.assertEqual([e.term for e in transcript.entries],
                         ["Term 1", "Term 2"])

    def test_mixed_students_and_duplicates_rejected(self):
        other = student_result(make_student(sid="S2"), GradingConfig())
        with self.assertRaises(ValueError):
            build_transcript([self.results[0], other])
        with self.assertRaises(ValueError):
            build_transcript([self.results[0], self.results[0]])
        with self.assertRaises(ValueError):
            build_transcript([])

    def test_empty_term_contributes_nothing(self):
        empty = student_result(
            make_student(scores=(), term="Term 3"), GradingConfig()
        )
        transcript = build_transcript([*self.results, empty])
        self.assertEqual(transcript.cumulative_average, 83.33)
        self.assertIsNone(transcript.entries[-1].average)
        self.assertIn("No scores recorded", render_transcript_html(transcript))

    def test_csv_html_pdf_render(self):
        transcript = build_transcript(self.results)
        csv_text = export_transcript_csv(transcript)
        self.assertIn("cumulative_average", csv_text.splitlines()[0])
        self.assertIn("83.33", csv_text)
        html = render_transcript_html(transcript, school_name="Demo <School>")
        self.assertIn("Cumulative average: 83.33", html)
        self.assertNotIn("<School>", html)
        pdf = render_transcript_pdf(transcript)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"Cumulative average: 83.33", pdf)
        self.assertEqual(json.loads(json.dumps(transcript.to_dict()))
                         ["cumulative_average"], 83.33)


class CsvDryRunTests(unittest.TestCase):
    BAD = (
        "student_id,name,class_name,subject,ca_score,exam_score\n"
        "S1,Ada,JSS 2,Mathematics,99,40\n"
        "S2,,JSS 2,English,20,30\n"
        "S1,Ada,JSS 2,Mathematics,30,40\n"
        "S1,Ada,JSS 2,Mathematics,31,41\n"
        "S3,Bola,JSS 2,Biology,abc,30\n"
    )

    def test_dry_run_reports_every_row_error(self):
        report = validate_students_csv(self.BAD)
        self.assertFalse(report["valid"])
        self.assertEqual(report["rows"], 5)
        self.assertEqual([e["line"] for e in report["errors"]], [2, 3, 5, 6])
        self.assertEqual(report["students"], 1)
        self.assertEqual(report["scores"], 1)

    def test_dry_run_valid_file(self):
        report = validate_students_csv(
            "student_id,name,subject,ca_score,exam_score\n"
            "S1,Ada,Mathematics,30,40\n"
        )
        self.assertTrue(report["valid"])
        self.assertEqual(report["errors"], [])

    def test_dry_run_missing_columns_and_empty(self):
        self.assertFalse(validate_students_csv("student_id,name\nS1,Ada\n")["valid"])
        self.assertFalse(validate_students_csv("")["valid"])

    def test_cli_validate_csv_exit_codes(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as tmp:
            bad = os.path.join(tmp, "bad.csv")
            good = os.path.join(tmp, "good.csv")
            with open(bad, "w") as fh:
                fh.write(self.BAD)
            with open(good, "w") as fh:
                fh.write("student_id,name,subject,ca_score,exam_score\n"
                         "S1,Ada,Mathematics,30,40\n")
            self.assertEqual(cli_main(["validate-csv", "--input", bad]), 1)
            self.assertEqual(cli_main(["validate-csv", "--input", good]), 0)
            self.assertEqual(
                cli_main(["validate-csv", "--input", good, "--json"]), 0
            )


if __name__ == "__main__":
    unittest.main()
