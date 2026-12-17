import re
import unittest

from eduassess.ai import CommentWorkflow, MockProvider
from eduassess.gradebook import StudentResult, SubjectResult, rank_students
from eduassess.models import GradingConfig, Student, SubjectScore
from eduassess.pdf_report import render_report_card_pdf


def make_student(subjects=None):
    scores = subjects if subjects is not None else [
        SubjectScore("Mathematics", 34, 48),
        SubjectScore("English", 30, 44),
        SubjectScore("Science", 36, 50),
    ]
    student = Student("SYN-PDF", "Synthetic Pdf Student", "Demo Class", scores)
    return student, rank_students([student], GradingConfig())[0]


def approved_workflow(result, text=None):
    workflow = CommentWorkflow(result)
    workflow.suggest(MockProvider())
    workflow.approve("Demo Teacher", edited_text=text)
    return workflow


class PdfStructureTests(unittest.TestCase):
    def test_header_eof_xref_and_trailer(self):
        student, result = make_student()
        pdf = render_report_card_pdf(
            result, approved_workflow(result),
            school_name="Demo School", term="First Term", scores=student.scores,
        )
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        self.assertIn(b"xref", pdf)
        self.assertIn(b"trailer", pdf)
        self.assertIn(b"/Type /Catalog", pdf)
        self.assertIn(b"/BaseFont /Helvetica", pdf)
        self.assertIn(b"/MediaBox [0 0 595 842]", pdf)

    def test_xref_offsets_point_at_objects(self):
        _, result = make_student()
        pdf = render_report_card_pdf(result, approved_workflow(result))
        startxref = int(re.search(rb"startxref\s+(\d+)", pdf).group(1))
        self.assertTrue(pdf[startxref:].startswith(b"xref"))
        entries = re.findall(rb"^(\d{10}) 00000 n", pdf, flags=re.MULTILINE)
        self.assertGreaterEqual(len(entries), 6)
        for number, offset in enumerate(entries, start=1):
            at = int(offset)
            self.assertTrue(
                pdf[at:].startswith(f"{number} 0 obj".encode()),
                f"xref offset for object {number} is wrong",
            )

    def test_deterministic_output(self):
        student, result = make_student()
        kwargs = dict(school_name="Demo School", term="First Term",
                      scores=student.scores)
        first = render_report_card_pdf(result, approved_workflow(result), **kwargs)
        second = render_report_card_pdf(result, approved_workflow(result), **kwargs)
        self.assertEqual(first, second)


class PdfContentTests(unittest.TestCase):
    def test_student_subjects_scores_and_comment_present(self):
        student, result = make_student()
        pdf = render_report_card_pdf(
            result, approved_workflow(result),
            school_name="Demo School", term="First Term", scores=student.scores,
        )
        for expected in (b"Demo School", b"Report Card - First Term",
                         b"Synthetic Pdf Student", b"SYN-PDF", b"Demo Class",
                         b"Mathematics", b"34/40", b"48/60", b"82",
                         b"English", b"Science",
                         b"Average:", b"Position: 1",
                         b"Teacher's comment", b"Strongest work in Science"):
            self.assertIn(expected, pdf)

    def test_ca_exam_cells_dash_without_raw_scores(self):
        _, result = make_student()
        pdf = render_report_card_pdf(result, approved_workflow(result))
        self.assertIn(b"(-) Tj", pdf)  # never invent CA/exam marks
        self.assertNotIn(b"34/40", pdf)

    def test_parentheses_and_backslash_escaped(self):
        _, result = make_student()
        workflow = approved_workflow(
            result, text=r"Good work (really) \ keep going (term 2)")
        pdf = render_report_card_pdf(result, workflow)
        self.assertIn(rb"Good work \(really\) \\ keep going \(term 2\)", pdf)

    def test_no_comment_renders_without_comment_section(self):
        _, result = make_student()
        pdf = render_report_card_pdf(result)
        self.assertNotIn(b"Teacher's comment", pdf)
        self.assertIn(b"Mathematics", pdf)

    def test_long_comment_wraps_and_survives(self):
        _, result = make_student()
        text = " ".join(["steady progress"] * 60) + " finalword"
        pdf = render_report_card_pdf(result, approved_workflow(result, text=text))
        self.assertIn(b"finalword", pdf)
        self.assertGreater(pdf.count(b"Tj"), 15)

    def test_non_latin1_replaced_not_fatal(self):
        result = StudentResult(
            "SYN-X", "Synthetic \u20a6 Student \U0001f600", "Demo Class",
            (SubjectResult("Fran\u00e7ais", 80.0, "A"),), 80.0, 1)
        pdf = render_report_card_pdf(result)
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertIn(b"Synthetic ? Student ?", pdf)  # naira sign / emoji
        self.assertIn("Fran\u00e7ais".encode("latin-1"), pdf)  # latin-1 kept


class PdfGateTests(unittest.TestCase):
    def test_pending_comment_raises(self):
        _, result = make_student()
        workflow = CommentWorkflow(result)
        workflow.suggest(MockProvider())  # pending, not approved
        with self.assertRaises(RuntimeError):
            render_report_card_pdf(result, workflow)

    def test_rejected_and_unconfigured_comments_raise(self):
        _, result = make_student()
        rejected = CommentWorkflow(result)
        rejected.suggest(MockProvider())
        rejected.reject("Demo Teacher")
        with self.assertRaises(RuntimeError):
            render_report_card_pdf(result, rejected)
        with self.assertRaises(RuntimeError):
            render_report_card_pdf(result, CommentWorkflow(result))

    def test_plain_string_comment_rejected(self):
        _, result = make_student()
        with self.assertRaises(TypeError):
            render_report_card_pdf(result, "unapproved free text")


class PdfPaginationTests(unittest.TestCase):
    def test_many_subjects_paginate(self):
        # Letter-coded names: numbered names would (correctly) trip the
        # AI validator's invented-number check via the mock comment.
        names = [f"Subject {a}{b}" for a in "ABCD" for b in
                 "ABCDEFGHIJKLMNOPQRSTUVWXYZ"][:80]
        subjects = [SubjectScore(name, 20, 30) for name in names]
        student, result = make_student(subjects)
        pdf = render_report_card_pdf(
            result, approved_workflow(result), scores=student.scores)
        page_count = len(re.findall(rb"/Type /Page[^s]", pdf))
        self.assertGreater(page_count, 1)
        self.assertIn(f"/Count {page_count}".encode(), pdf)
        self.assertIn(b"Subject AA", pdf)
        self.assertIn(b"Subject DB", pdf)  # 80th row not dropped
        self.assertIn(b"Teacher's comment", pdf)

    def test_empty_subjects_edge_case(self):
        result = StudentResult("SYN-EMPTY", "Synthetic Empty", "Demo Class",
                               (), 0.0, None)
        pdf = render_report_card_pdf(result)
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        self.assertTrue(pdf.rstrip().endswith(b"%%EOF"))
        self.assertIn(rb"\(No subjects recorded\)", pdf)
        self.assertIn(b"Position: -", pdf)
        self.assertEqual(len(re.findall(rb"/Type /Page[^s]", pdf)), 1)


if __name__ == "__main__":
    unittest.main()
