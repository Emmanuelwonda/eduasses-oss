"""v0.3 core: term/session, broadsheet, analytics, progress, bulk ZIP, CLI.

All students/comments here are synthetic; the AI provider is the mock.
"""
import contextlib
import csv
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from eduassess import (
    BulkEntry,
    broadsheet,
    build_bulk_report_zip,
    export_broadsheet_csv,
    render_broadsheet_html,
    student_progress,
    subject_analytics,
)
from eduassess.ai import CommentWorkflow, MockProvider
from eduassess.cli import main
from eduassess.csv_io import (
    export_results_csv,
    export_students_csv,
    import_students_csv,
)
from eduassess.gradebook import StudentResult, SubjectResult, rank_students
from eduassess.models import GradeBand, GradingConfig, Student, SubjectScore


def make_student(sid, name, scores, term="", session="", class_name="Demo"):
    return Student(sid, name, class_name,
                   [SubjectScore(s, ca, ex) for s, ca, ex in scores],
                   term=term, session=session)


def make_result(sid, name, totals, average=None, position=None,
                term="", session=""):
    subjects = tuple(SubjectResult(s, t, "A" if t >= 70 else "F")
                     for s, t in totals)
    if average is None:
        average = round(sum(t for _, t in totals) / len(totals), 2) if totals else 0.0
    return StudentResult(sid, name, "Demo", subjects, average, position,
                         term=term, session=session)


def approved_workflow(result, text="Teacher approved synthetic comment."):
    workflow = CommentWorkflow(result)
    workflow.suggest(MockProvider())
    workflow.approve("Synthetic Teacher", edited_text=text)
    return workflow


class TermSessionModelTests(unittest.TestCase):
    def test_defaults_empty_and_positional_construction_unchanged(self):
        student = Student("S1", "Synthetic One", "Demo",
                          [SubjectScore("Maths", 30, 40)])
        self.assertEqual(student.term, "")
        self.assertEqual(student.session, "")

    def test_term_session_keyword(self):
        student = make_student("S1", "Synthetic One", [],
                               term="First Term", session="2026/2027")
        self.assertEqual((student.term, student.session),
                         ("First Term", "2026/2027"))

    def test_result_carries_term_session_through_ranking(self):
        ranked = rank_students(
            [make_student("S1", "Synthetic One", [("Maths", 30, 40)],
                          term="First Term", session="2026/2027")],
            GradingConfig())
        self.assertEqual((ranked[0].term, ranked[0].session),
                         ("First Term", "2026/2027"))


class TermSessionCsvTests(unittest.TestCase):
    def test_round_trip_preserves_term_session(self):
        students = [
            make_student("S1", "Synthetic One",
                         [("Maths", 30, 40), ("English", 20, 30)],
                         term="First Term", session="2026/2027"),
            make_student("S1", "Synthetic One", [("Maths", 35, 45)],
                         term="Second Term", session="2026/2027"),
        ]
        text = export_students_csv(students)
        self.assertIn("term,session", text.splitlines()[0])
        imported = import_students_csv(text)
        self.assertEqual(len(imported), 2)
        self.assertEqual([(s.term, s.session) for s in imported],
                         [("First Term", "2026/2027"),
                          ("Second Term", "2026/2027")])
        self.assertEqual(len(imported[0].scores), 2)

    def test_old_format_without_term_session_still_imports(self):
        text = ("student_id,name,class_name,subject,ca_score,exam_score\n"
                "S1,Synthetic One,Demo,Maths,30,40\n")
        imported = import_students_csv(text)
        self.assertEqual(len(imported), 1)
        self.assertEqual((imported[0].term, imported[0].session), ("", ""))

    def test_same_student_different_term_and_session_are_separate(self):
        text = (
            "student_id,name,class_name,subject,ca_score,exam_score,term,session\n"
            "S1,Synthetic One,JSS 1,Maths,30,40,First Term,2025/2026\n"
            "S1,Synthetic One,JSS 1,Maths,32,42,Second Term,2025/2026\n"
            "S1,Synthetic One,JSS 2,Maths,34,44,First Term,2026/2027\n"
        )
        imported = import_students_csv(text)
        self.assertEqual(len(imported), 3)
        self.assertEqual([s.class_name for s in imported],
                         ["JSS 1", "JSS 1", "JSS 2"])

    def test_conflicting_name_same_term_raises_with_line(self):
        text = (
            "student_id,name,class_name,subject,ca_score,exam_score,term,session\n"
            "S1,Synthetic One,Demo,Maths,30,40,First Term,2026/2027\n"
            "S1,Different Name,Demo,English,20,30,First Term,2026/2027\n"
        )
        with self.assertRaises(ValueError) as ctx:
            import_students_csv(text)
        self.assertIn("line 3", str(ctx.exception))

    def test_conflicting_class_same_term_raises_with_line(self):
        text = (
            "student_id,name,class_name,subject,ca_score,exam_score\n"
            "S1,Synthetic One,Demo A,Maths,30,40\n"
            "S1,Synthetic One,Demo B,English,20,30\n"
        )
        with self.assertRaises(ValueError) as ctx:
            import_students_csv(text)
        self.assertIn("line 3", str(ctx.exception))

    def test_results_csv_gains_term_session_columns(self):
        ranked = rank_students(
            [make_student("S1", "Synthetic One", [("Maths", 30, 40)],
                          term="First Term", session="2026/2027")],
            GradingConfig())
        rows = list(csv.DictReader(io.StringIO(export_results_csv(ranked))))
        self.assertEqual(rows[0]["term"], "First Term")
        self.assertEqual(rows[0]["session"], "2026/2027")
        self.assertEqual(rows[0]["position"], "1")


class BroadsheetTests(unittest.TestCase):
    def setUp(self):
        self.results = [
            make_result("S2", "Synthetic Two",
                        [("Maths", 50.0), ("English", 60.0)],
                        position=2, term="First Term", session="2026/2027"),
            make_result("S1", "Synthetic One",
                        [("Maths", 80.0), ("Science", 90.0)],
                        position=1, term="First Term", session="2026/2027"),
        ]

    def test_matrix_subjects_rows_and_missing_subject_absent(self):
        sheet = broadsheet(self.results)
        self.assertEqual(sheet["subjects"], ["English", "Maths", "Science"])
        self.assertEqual([r["student_id"] for r in sheet["rows"]],
                         ["S1", "S2"])  # position order, not input order
        top, second = sheet["rows"]
        self.assertEqual(top["scores"], {"Maths": 80.0, "Science": 90.0})
        self.assertNotIn("English", top["scores"])  # absent, not 0
        self.assertEqual(top["total"], 170.0)
        self.assertEqual(top["average"], 85.0)
        self.assertEqual(top["position"], 1)
        self.assertEqual((top["term"], top["session"]),
                         ("First Term", "2026/2027"))
        self.assertEqual(second["grades"]["Maths"], "F")

    def test_csv_blank_for_missing_subject(self):
        rows = list(csv.reader(io.StringIO(export_broadsheet_csv(self.results))))
        self.assertEqual(rows[0], ["student_id", "name", "class_name",
                                   "term", "session", "English", "Maths",
                                   "Science", "total", "average", "position"])
        self.assertEqual(rows[1][5], "")      # S1 did not take English
        self.assertEqual(rows[1][6], "80.0")
        self.assertEqual(rows[2][7], "")      # S2 did not take Science
        self.assertEqual(rows[1][-1], "1")    # position

    def test_html_escapes_and_blanks_missing(self):
        results = [make_result("S<1>", "<script>alert(1)</script>",
                               [("Maths & <Science>", 80.0)], position=1),
                   make_result("S2", "Synthetic Two",
                               [("English", 60.0)], position=2)]
        page = render_broadsheet_html(results, title="Broadsheet <b>x</b>")
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("Maths &amp; &lt;Science&gt;", page)
        self.assertIn("Broadsheet &lt;b&gt;x&lt;/b&gt;", page)
        self.assertIn("<td></td>", page)

    def test_empty_broadsheet(self):
        self.assertEqual(broadsheet([]), {"subjects": [], "rows": []})
        self.assertEqual(len(export_broadsheet_csv([]).splitlines()), 1)


class AnalyticsTests(unittest.TestCase):
    def setUp(self):
        self.results = [
            make_result(f"S{i}", f"Synthetic {i}", [("Maths", total)])
            for i, total in enumerate([80.0, 60.0, 40.0, 20.0], start=1)
        ] + [make_result("S5", "Synthetic Five", [("English", 90.0)])]

    def test_mean_median_pass_rate_distribution(self):
        maths = subject_analytics(self.results)["Maths"]
        self.assertEqual(maths["count"], 4)
        self.assertEqual(maths["mean"], 50.0)
        self.assertEqual(maths["median"], 50.0)
        self.assertEqual(maths["minimum"], 20.0)
        self.assertEqual(maths["maximum"], 80.0)
        self.assertEqual(maths["pass_rate"], 75.0)  # 40 counts as pass
        self.assertEqual(maths["distribution"],
                         {"A": 1, "B": 1, "C": 0, "D": 0, "E": 1, "F": 1})

    def test_count_only_students_who_took_subject(self):
        self.assertEqual(subject_analytics(self.results)["English"]["count"], 1)

    def test_custom_pass_mark_and_bands(self):
        config = GradingConfig(bands=(GradeBand("Pass", 50, 100),
                                      GradeBand("Fail", 0, 49.99)))
        maths = subject_analytics(self.results, config=config,
                                  pass_mark=50.0)["Maths"]
        self.assertEqual(maths["pass_rate"], 50.0)
        self.assertEqual(maths["distribution"], {"Pass": 2, "Fail": 2})

    def test_empty_results(self):
        self.assertEqual(subject_analytics([]), {})


class ProgressTests(unittest.TestCase):
    def test_improving_with_deltas(self):
        progress = student_progress([
            ("First Term", make_result("S1", "Synthetic One", [], 50.0, 5)),
            ("Second Term", make_result("S1", "Synthetic One", [], 55.5, 3)),
            ("Third Term", make_result("S1", "Synthetic One", [], 60.0, 2)),
        ])
        self.assertEqual([t["term"] for t in progress["terms"]],
                         ["First Term", "Second Term", "Third Term"])
        self.assertEqual(progress["deltas"], [5.5, 4.5])
        self.assertEqual(progress["overall_delta"], 10.0)
        self.assertEqual(progress["trend"], "improving")

    def test_declining_and_steady_threshold(self):
        declining = student_progress([
            ("First", make_result("S1", "Synthetic One", [], 60.0)),
            ("Second", make_result("S1", "Synthetic One", [], 55.0)),
        ])
        self.assertEqual(declining["trend"], "declining")
        self.assertEqual(declining["overall_delta"], -5.0)
        # Exactly +1.0 overall is within the steady band.
        steady = student_progress([
            ("First", make_result("S1", "Synthetic One", [], 50.0)),
            ("Second", make_result("S1", "Synthetic One", [], 51.0)),
        ])
        self.assertEqual(steady["trend"], "steady")

    def test_single_and_no_terms_insufficient_data(self):
        single = student_progress(
            [("First", make_result("S1", "Synthetic One", [], 50.0, 1))])
        self.assertEqual(single["trend"], "insufficient_data")
        self.assertIsNone(single["overall_delta"])
        self.assertEqual(single["deltas"], [])
        empty = student_progress([])
        self.assertEqual(empty["trend"], "insufficient_data")
        self.assertEqual(empty["terms"], [])


class BulkZipTests(unittest.TestCase):
    def setUp(self):
        self.approved = make_result("S1", "Synthetic One",
                                    [("Maths", 80.0)], position=1)
        self.pending = make_result("S2", "Synthetic Two",
                                   [("Maths", 60.0)], position=2)
        self.none = make_result("S3", "Synthetic Three",
                                [("Maths", 50.0)], position=3)

    def test_only_approved_get_pdf_and_manifest_matches(self):
        pending_workflow = CommentWorkflow(self.pending)
        pending_workflow.suggest(MockProvider())  # pending, never approved
        entries = [
            BulkEntry(self.approved, approved_workflow(self.approved)),
            BulkEntry(self.pending, pending_workflow),
            BulkEntry(self.none, None),
        ]
        zip_bytes, manifest = build_bulk_report_zip(
            entries, school_name="Demo School", term="First Term")
        self.assertEqual(manifest["included"],
                         [{"student_id": "S1", "file": "S1.pdf"}])
        self.assertEqual([s["student_id"] for s in manifest["skipped"]],
                         ["S2", "S3"])
        self.assertIn("not teacher-approved", manifest["skipped"][0]["reason"])
        self.assertEqual((manifest["school_name"], manifest["term"]),
                         ("Demo School", "First Term"))
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            self.assertEqual(sorted(archive.namelist()),
                             ["S1.pdf", "manifest.json"])
            self.assertEqual(json.loads(archive.read("manifest.json")),
                             manifest)
            pdf = archive.read("S1.pdf")
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"Teacher approved synthetic comment.", pdf)
        # The pending (unapproved) comment text is nowhere in the ZIP.
        self.assertNotIn(pending_workflow.suggestion.comment.encode(),
                         zip_bytes)

    def test_rejected_string_and_mismatched_workflows_skipped(self):
        rejected = CommentWorkflow(self.pending)
        rejected.suggest(MockProvider())
        rejected.reject("Synthetic Teacher")
        entries = [
            BulkEntry(self.pending, rejected),
            BulkEntry(self.none, "a plain string is not approval"),
            BulkEntry(self.none, approved_workflow(self.approved)),
        ]
        zip_bytes, manifest = build_bulk_report_zip(entries)
        self.assertEqual(manifest["included"], [])
        self.assertEqual(len(manifest["skipped"]), 3)
        self.assertIn("different student", manifest["skipped"][2]["reason"])
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            self.assertEqual(archive.namelist(), ["manifest.json"])

    def test_filename_sanitization_and_duplicates(self):
        weird = make_result("../../etc/passwd", "Synthetic Weird",
                            [("Maths", 80.0)])
        symbols = make_result("!!!", "Synthetic Symbols", [("Maths", 80.0)])
        dupe_a = make_result("S1", "Synthetic One", [("Maths", 80.0)],
                             term="First Term")
        dupe_b = make_result("S1", "Synthetic One", [("Maths", 85.0)],
                             term="Second Term")
        entries = [BulkEntry(r, approved_workflow(r))
                   for r in (weird, symbols, dupe_a, dupe_b)]
        _, manifest = build_bulk_report_zip(entries)
        files = [item["file"] for item in manifest["included"]]
        self.assertEqual(files, ["etc_passwd.pdf", "student.pdf",
                                 "S1.pdf", "S1-2.pdf"])
        for name in files:
            self.assertNotIn("/", name)
            self.assertFalse(name.startswith("."))

    def test_empty_entries_still_has_manifest(self):
        zip_bytes, manifest = build_bulk_report_zip([])
        self.assertEqual(manifest["included"], [])
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            self.assertEqual(archive.namelist(), ["manifest.json"])


STUDENTS_CSV = (
    "student_id,name,class_name,subject,ca_score,exam_score,ca_max,exam_max,term,session\n"
    "SYN-001,Synthetic Student One,Demo Class,Mathematics,34,48,40,60,First Term,2026/2027\n"
    "SYN-001,Synthetic Student One,Demo Class,English,30,44,40,60,First Term,2026/2027\n"
    "SYN-002,Synthetic Student Two,Demo Class,Mathematics,18,25,40,60,First Term,2026/2027\n"
    "SYN-001,Synthetic Student One,Demo Class,Mathematics,36,50,40,60,Second Term,2026/2027\n"
)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.input_path = Path(self.tmp.name) / "students.csv"
        self.input_path.write_text(STUDENTS_CSV, encoding="utf-8")

    def run_cli(self, argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(argv)
        return code, out.getvalue()

    def test_broadsheet_command_with_term_filter(self):
        code, out = self.run_cli(
            ["broadsheet", "--input", str(self.input_path),
             "--term", "First Term"])
        self.assertEqual(code, 0)
        rows = list(csv.DictReader(io.StringIO(out)))
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["student_id"], "SYN-001")
        self.assertEqual(rows[0]["Mathematics"], "82.0")
        self.assertEqual(rows[1]["English"], "")  # missing subject blank

    def test_analytics_command_prints_json(self):
        code, out = self.run_cli(
            ["analytics", "--input", str(self.input_path),
             "--term", "First Term"])
        self.assertEqual(code, 0)
        analytics = json.loads(out)
        self.assertEqual(analytics["Mathematics"]["count"], 2)
        self.assertEqual(analytics["Mathematics"]["mean"], 62.5)
        self.assertEqual(analytics["English"]["count"], 1)

    def test_bulk_reports_only_listed_students_get_pdfs(self):
        comments_path = Path(self.tmp.name) / "comments.json"
        comments_path.write_text(json.dumps({
            "SYN-001": {"approved_text": "Teacher-supplied synthetic text.",
                        "teacher": "Synthetic Teacher"},
        }), encoding="utf-8")
        output_path = Path(self.tmp.name) / "reports.zip"
        code, out = self.run_cli(
            ["bulk-reports", "--input", str(self.input_path),
             "--output", str(output_path),
             "--comments-json", str(comments_path),
             "--school", "Demo School", "--term", "First Term"])
        self.assertEqual(code, 0)
        self.assertIn("Teacher-supplied approved comments", out)
        self.assertIn("Included: 1", out)
        self.assertIn("Skipped: 1", out)
        with zipfile.ZipFile(output_path) as archive:
            self.assertEqual(sorted(archive.namelist()),
                             ["SYN-001.pdf", "manifest.json"])
            manifest = json.loads(archive.read("manifest.json"))
            pdf = archive.read("SYN-001.pdf")
        self.assertEqual(manifest["skipped"][0]["student_id"], "SYN-002")
        self.assertEqual(manifest["term"], "First Term")
        self.assertIn(b"Teacher-supplied synthetic text.", pdf)

    def test_bulk_reports_without_comments_includes_nobody(self):
        output_path = Path(self.tmp.name) / "reports.zip"
        code, out = self.run_cli(
            ["bulk-reports", "--input", str(self.input_path),
             "--output", str(output_path), "--term", "First Term"])
        self.assertEqual(code, 0)
        self.assertIn("Included: 0", out)
        self.assertIn("Skipped: 2", out)
        with zipfile.ZipFile(output_path) as archive:
            self.assertEqual(archive.namelist(), ["manifest.json"])

    def test_bulk_reports_rejects_unattributed_comment(self):
        comments_path = Path(self.tmp.name) / "comments.json"
        comments_path.write_text(json.dumps(
            {"SYN-001": {"approved_text": "No teacher named."}}),
            encoding="utf-8")
        err = io.StringIO()
        with contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(err):
            code = main(["bulk-reports", "--input", str(self.input_path),
                         "--output", str(Path(self.tmp.name) / "r.zip"),
                         "--comments-json", str(comments_path),
                         "--term", "First Term"])
        self.assertEqual(code, 2)
        self.assertIn("teacher", err.getvalue())

    def test_demo_and_eval_still_work(self):
        code, out = self.run_cli(["demo"])
        self.assertEqual(code, 0)
        self.assertIn("synthetic data, mock AI provider", out)
        self.assertIn("Broadsheet CSV rows (synthetic)", out)
        code, out = self.run_cli(["eval"])
        self.assertEqual(code, 0)
        self.assertIn("Cases passed: 24/24", out)


if __name__ == "__main__":
    unittest.main()
