"""v0.9 core: security helpers, CSV injection guards, bulk ZIP caps."""
import csv
import io
import logging
import threading
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from eduassess.ai import CommentWorkflow, MockProvider
from eduassess.broadsheet import export_broadsheet_csv
from eduassess.bulk import BulkEntry, build_bulk_report_zip
from eduassess.csv_io import (
    export_results_csv,
    export_students_csv,
    import_students_csv,
)
from eduassess.gradebook import StudentResult, SubjectResult
from eduassess.models import Student, SubjectScore
from eduassess.security import (
    DEFAULT_MAX_BULK_PDFS,
    DEFAULT_MAX_BULK_TOTAL_BYTES,
    DEFAULT_MAX_UPLOAD_BYTES,
    DEFAULT_MAX_ZIP_ENTRIES,
    DEFAULT_MAX_ZIP_ENTRY_BYTES,
    DEFAULT_MAX_ZIP_RATIO,
    DEFAULT_MAX_ZIP_TOTAL_BYTES,
    FixedWindowRateLimiter,
    RateLimiter,
    RedactingFilter,
    check_upload_size,
    escape_csv_cell,
    escape_csv_row,
    redact_text,
    retention_cutoff,
    safe_filename,
    validate_zip_entries,
)
from eduassess.transcript import build_transcript, export_transcript_csv


def make_result(student_id="SYN-001", name="Synthetic Student",
                subject="Mathematics", grade="A", **kwargs):
    kwargs.setdefault("term", "Term 1")
    kwargs.setdefault("session", "2026/2027")
    return StudentResult(
        student_id, name, kwargs.pop("class_name", "JSS 2"),
        (SubjectResult(subject, 82.0, grade),), 82.0, position=1, **kwargs)


def approved_entry(result):
    workflow = CommentWorkflow(result)
    workflow.suggest(MockProvider())
    workflow.approve("Mrs Synthetic")
    return BulkEntry(result, workflow)


def csv_rows(text):
    return list(csv.reader(io.StringIO(text)))


class EscapeCsvCellTests(unittest.TestCase):
    def test_every_trigger_escaped(self):
        for trigger in "=+-@|%":
            with self.subTest(trigger=trigger):
                self.assertEqual(escape_csv_cell(trigger + "SUM(A1:A9)"),
                                 "'" + trigger + "SUM(A1:A9)")

    def test_leading_whitespace_and_control_before_trigger(self):
        for value in ("  =2+2", "\t=2+2", "\r=2+2", "\r\n@SUM(A1)",
                      " \t\r\n+2+2", "\ufeff=2+2"):
            with self.subTest(value=repr(value)):
                self.assertEqual(escape_csv_cell(value), "'" + value)

    def test_ordinary_values_unchanged(self):
        for value in ("Ada Lovelace", "Mathematics", "JSS 2", "A",
                      "Term 1", "2026/2027", "Mary-Jane", "O'Brien",
                      "Score: 82", "", "   ", "'=already quoted",
                      "\tIndented name", "a=b", "x@y.example"):
            with self.subTest(value=value):
                self.assertEqual(escape_csv_cell(value), value)

    def test_non_strings_returned_as_is(self):
        for value in (0, -5, 82.5, None, True, Decimal("-5")):
            with self.subTest(value=repr(value)):
                self.assertIs(escape_csv_cell(value), value)

    def test_string_number_escaped_but_number_not(self):
        # Documented trade-off: pass numbers as numbers to keep them
        # numeric; a string "-5" looks like a formula to a spreadsheet.
        self.assertEqual(escape_csv_cell("-5"), "'-5")
        self.assertEqual(escape_csv_cell(-5), -5)

    def test_escape_csv_row(self):
        self.assertEqual(escape_csv_row(["Ada", "=2+2", 82, None]),
                         ["Ada", "'=2+2", 82, None])


class CsvExportEscapingTests(unittest.TestCase):
    def test_students_export_escapes_string_fields(self):
        student = Student(
            "=SYN-001", "@Synthetic Student", "+JSS 2",
            [SubjectScore("=Mathematics", 30, 52)],
            term="-Term 1", session="2026/2027")
        rows = csv_rows(export_students_csv([student]))
        self.assertEqual(rows[1][0], "'=SYN-001")
        self.assertEqual(rows[1][1], "'@Synthetic Student")
        self.assertEqual(rows[1][2], "'+JSS 2")
        self.assertEqual(rows[1][3], "'=Mathematics")
        self.assertEqual(rows[1][4], "30")  # numbers stay numeric
        self.assertEqual(rows[1][8], "'-Term 1")
        self.assertEqual(rows[1][9], "2026/2027")

    def test_normal_students_export_round_trips_exactly(self):
        student = Student(
            "SYN-001", "Synthetic Student", "JSS 2",
            [SubjectScore("Mathematics", 30, 52)],
            term="Term 1", session="2026/2027")
        exported = export_students_csv([student])
        self.assertNotIn("'", exported)
        (reimported,) = import_students_csv(exported)
        self.assertEqual(reimported.name, "Synthetic Student")
        self.assertEqual(reimported.scores[0].subject, "Mathematics")

    def test_results_export_escapes(self):
        result = make_result(name="=Synthetic", subject="@Maths",
                             grade="+A")
        rows = csv_rows(export_results_csv([result]))
        self.assertEqual(rows[1][1], "'=Synthetic")
        self.assertEqual(rows[1][3], "'@Maths")
        self.assertEqual(rows[1][5], "'+A")
        self.assertEqual(rows[1][4], "82.0")

    def test_broadsheet_export_escapes_header_and_rows(self):
        result = make_result(name="=Synthetic", subject="=Mathematics")
        rows = csv_rows(export_broadsheet_csv([result]))
        self.assertIn("'=Mathematics", rows[0])  # subject header cell
        self.assertEqual(rows[1][1], "'=Synthetic")

    def test_transcript_export_escapes(self):
        result = make_result(name="@Synthetic", subject="|Maths")
        rows = csv_rows(export_transcript_csv(build_transcript([result])))
        self.assertEqual(rows[1][1], "'@Synthetic")
        self.assertEqual(rows[1][5], "'|Maths")


class SafeFilenameTests(unittest.TestCase):
    def test_traversal_and_separators_flattened(self):
        self.assertEqual(safe_filename("../../etc/passwd.pdf"),
                         "etc_passwd.pdf")
        self.assertEqual(safe_filename("..\\..\\evil.sh"), "evil.sh")
        self.assertEqual(safe_filename("a/b\\c.txt"), "a_b_c.txt")
        for name in ("../../x", "/etc/passwd", "a/b", "..", "."):
            result = safe_filename(name, fallback="student.pdf")
            self.assertNotIn("/", result)
            self.assertNotIn("\\", result)
            self.assertFalse(result.startswith("."))

    def test_punctuation_whitespace_and_case(self):
        self.assertEqual(safe_filename("my report (final).PDF"),
                         "my_report_final.pdf")
        self.assertEqual(safe_filename("  spaced   name .pdf "),
                         "spaced_name.pdf")
        self.assertEqual(safe_filename("report..pdf"), "report.pdf")
        self.assertEqual(safe_filename("archive.tar.gz"), "archive.tar.gz")
        self.assertEqual(safe_filename("SYN-001.pdf"), "SYN-001.pdf")

    def test_hidden_and_reserved_names(self):
        self.assertEqual(safe_filename(".hidden"), "hidden")
        self.assertEqual(safe_filename("CON.txt"), "_CON.txt")
        self.assertEqual(safe_filename("nul"), "_nul")
        self.assertEqual(safe_filename("com1.pdf"), "_com1.pdf")
        self.assertEqual(safe_filename("console.txt"), "console.txt")

    def test_control_and_format_characters_dropped(self):
        self.assertEqual(safe_filename("rep\x00ort\x1f.pdf"), "report.pdf")
        # Bidi override disguising the extension.
        self.assertEqual(safe_filename("report\u202egnp.exe"),
                         "reportgnp.exe")

    def test_unicode_letters_kept(self):
        self.assertEqual(safe_filename("José report.pdf"), "José_report.pdf")

    def test_fallbacks(self):
        self.assertEqual(safe_filename("!!!", fallback="student.pdf"),
                         "student.pdf")
        self.assertEqual(safe_filename("", fallback="student.pdf"),
                         "student.pdf")
        self.assertEqual(safe_filename(None), "file")
        self.assertEqual(safe_filename(".pdf", fallback="student.pdf"),
                         "student.pdf")
        self.assertEqual(safe_filename("!!!.pdf", fallback="student.pdf"),
                         "student.pdf")
        self.assertEqual(safe_filename("!!!", fallback="???"), "file")
        self.assertEqual(safe_filename(12345), "12345")

    def test_max_length_preserves_extension(self):
        result = safe_filename("x" * 200 + ".pdf", max_length=20)
        self.assertEqual(result, "x" * 16 + ".pdf")
        self.assertEqual(len(safe_filename("y" * 200, max_length=20)), 20)
        long_fallback = safe_filename("!!!", fallback="z" * 200 + ".pdf",
                                      max_length=20)
        self.assertTrue(long_fallback.endswith(".pdf"))
        self.assertLessEqual(len(long_fallback), 20)

    def test_invalid_max_length(self):
        for bad in (0, 7, -1, "20", None, True, 20.5):
            with self.assertRaises(ValueError, msg=repr(bad)):
                safe_filename("report.pdf", max_length=bad)


class UploadSizeTests(unittest.TestCase):
    def test_within_limit_returns_size(self):
        self.assertEqual(check_upload_size(0), 0)
        self.assertEqual(check_upload_size(DEFAULT_MAX_UPLOAD_BYTES),
                         DEFAULT_MAX_UPLOAD_BYTES)
        self.assertEqual(check_upload_size(10, max_bytes=10, label="CSV"), 10)

    def test_over_limit_clear_message(self):
        with self.assertRaises(ValueError) as ctx:
            check_upload_size(11, max_bytes=10, label="CSV upload")
        self.assertIn("CSV upload is too large", str(ctx.exception))
        self.assertIn("11 bytes", str(ctx.exception))
        self.assertIn("10 bytes", str(ctx.exception))

    def test_invalid_inputs(self):
        for kwargs in ({"size": -1}, {"size": "10"}, {"size": True},
                       {"size": 1.5}, {"size": 1, "max_bytes": 0},
                       {"size": 1, "max_bytes": -5},
                       {"size": 1, "max_bytes": None},
                       {"size": 1, "label": ""}, {"size": 1, "label": None}):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                check_upload_size(**kwargs)

    def test_default_constants_sane(self):
        self.assertEqual(DEFAULT_MAX_UPLOAD_BYTES, 5 * 1024 * 1024)
        self.assertGreater(DEFAULT_MAX_ZIP_TOTAL_BYTES,
                           DEFAULT_MAX_ZIP_ENTRY_BYTES)
        self.assertGreater(DEFAULT_MAX_ZIP_ENTRIES, 0)
        self.assertGreater(DEFAULT_MAX_ZIP_RATIO, 1)
        self.assertGreater(DEFAULT_MAX_BULK_PDFS, 0)
        self.assertGreater(DEFAULT_MAX_BULK_TOTAL_BYTES, 0)


class ValidateZipEntriesTests(unittest.TestCase):
    def test_valid_entries_return_total(self):
        self.assertEqual(
            validate_zip_entries([("a.txt", 10), ("dir/b.txt", 20, 10),
                                  ("dir/", 0)]), 30)
        self.assertEqual(validate_zip_entries([]), 0)
        self.assertEqual(
            validate_zip_entries([{"name": "a.txt", "size": 3}]), 3)

    def test_real_zipfile_infolist(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("xl/workbook.xml", "<workbook/>")
            archive.writestr("[Content_Types].xml", "<Types/>")
        with zipfile.ZipFile(io.BytesIO(buffer.getvalue())) as archive:
            total = validate_zip_entries(archive.infolist())
        self.assertEqual(total, len("<workbook/>") + len("<Types/>"))

    def test_traversal_and_absolute_paths_rejected(self):
        for name in ("../evil.txt", "dir/../../evil.txt", "/etc/passwd",
                     "C:/windows/evil.txt", "C:\\evil.txt", "a\\b.txt",
                     "\\\\server\\share\\evil.txt", "", "bad\x00name.txt"):
            with self.assertRaises(ValueError, msg=repr(name)):
                validate_zip_entries([(name, 1)])

    def test_symlink_rejected(self):
        info = zipfile.ZipInfo("link.txt")
        info.file_size = 10
        info.compress_size = 10
        info.external_attr = 0o120777 << 16
        with self.assertRaises(ValueError) as ctx:
            validate_zip_entries([info])
        self.assertIn("symbolic link", str(ctx.exception))

    def test_duplicates_rejected_case_insensitively(self):
        with self.assertRaises(ValueError):
            validate_zip_entries([("a.txt", 1), ("A.TXT", 1)])
        with self.assertRaises(ValueError):
            validate_zip_entries([("./a.txt", 1), ("a.txt", 1)])

    def test_count_entry_and_total_limits(self):
        with self.assertRaises(ValueError) as ctx:
            validate_zip_entries([("a", 1), ("b", 1)], max_entries=1)
        self.assertIn("too many entries", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            validate_zip_entries([("a", 11)], max_entry=10)
        self.assertIn("per-entry limit", str(ctx.exception))
        with self.assertRaises(ValueError) as ctx:
            validate_zip_entries([("a", 6), ("b", 6)], max_total=10)
        self.assertIn("too large uncompressed", str(ctx.exception))
        # None disables a limit deliberately.
        self.assertEqual(
            validate_zip_entries([("a", 10 ** 9)], max_entries=None,
                                 max_total=None, max_entry=None), 10 ** 9)

    def test_compression_ratio_bomb_rejected(self):
        with self.assertRaises(ValueError) as ctx:
            validate_zip_entries([("bomb.bin", 10_000_000, 1_000)])
        self.assertIn("compression ratio", str(ctx.exception))
        with self.assertRaises(ValueError):
            validate_zip_entries([("bomb.bin", 10_000_000, 0)])
        # Small entries may legitimately compress extremely well.
        self.assertEqual(validate_zip_entries([("tiny.txt", 10_000, 10)]),
                         10_000)
        # No compressed size available: ratio check is skipped.
        self.assertEqual(validate_zip_entries([("a.bin", 10_000_000)]),
                         10_000_000)

    def test_invalid_sizes_and_limits(self):
        for entries in ([("a", -1)], [("a", "10")], [("a", True)],
                        [("a",)], ["not-an-entry"], [42]):
            with self.assertRaises(ValueError, msg=repr(entries)):
                validate_zip_entries(entries)
        for kwargs in ({"max_entries": 0}, {"max_total": -1},
                       {"max_entry": "10"}, {"max_ratio": 0}):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                validate_zip_entries([("a", 1)], **kwargs)


class RedactTextTests(unittest.TestCase):
    def test_known_key_formats(self):
        self.assertEqual(redact_text("key sk-abcdefgh12345678 end"),
                         "key sk-[REDACTED] end")
        self.assertEqual(redact_text("sk-proj-abcdefgh12345678"),
                         "sk-[REDACTED]")
        self.assertEqual(redact_text("eak_abcdefgh12345678"),
                         "eak_[REDACTED]")
        self.assertEqual(redact_text("gdl_abcdefgh12345678"),
                         "gdl_[REDACTED]")
        self.assertEqual(redact_text("ghp_abcdefgh1234567890abcd"),
                         "ghp_[REDACTED]")
        self.assertEqual(redact_text("AKIAIOSFODNN7EXAMPLE"),
                         "AKIA[REDACTED]")
        jwt = "eyJabcdefghij.klmnopqrstuv.wxyz0123456789"
        self.assertEqual(redact_text(f"jwt {jwt}"), "jwt [REDACTED]")

    def test_headers_and_bearer(self):
        self.assertEqual(
            redact_text("Authorization: Bearer abcdef123456"),
            "Authorization: Bearer [REDACTED]")
        self.assertEqual(
            redact_text("Authorization: Basic dXNlcjpwYXNz"),
            "Authorization: Basic [REDACTED]")
        self.assertEqual(redact_text("X-Api-Key: abcdef123456"),
                         "X-Api-Key: [REDACTED]")
        self.assertEqual(redact_text("sent Bearer abcdef123456 ok"),
                         "sent Bearer [REDACTED] ok")

    def test_assignments(self):
        self.assertEqual(redact_text("password=hunter2"), "password=[REDACTED]")
        self.assertEqual(redact_text("password=hunter2."),
                         "password=[REDACTED].")
        self.assertEqual(redact_text("token: abc123"), "token: [REDACTED]")
        self.assertEqual(redact_text("secret='shh'"), "secret='[REDACTED]'")
        self.assertEqual(redact_text('{"password": "hunter2", "n": 1}'),
                         '{"password": "[REDACTED]", "n": 1}')
        self.assertEqual(
            redact_text("https://example.com/cb?token=abc123&next=/home"),
            "https://example.com/cb?token=[REDACTED]&next=/home")
        self.assertEqual(redact_text("api_key=xyz,other=keep"),
                         "api_key=[REDACTED],other=keep")

    def test_urls_and_guardian_links(self):
        self.assertEqual(
            redact_text("https://user:p4ssw0rd@example.com/reports/"),
            "https://user:[REDACTED]@example.com/reports/")
        self.assertEqual(
            redact_text("https://example.com/guardian/"
                        "AbC123xYz9876543210tokenvalue/"),
            "https://example.com/guardian/[REDACTED]/")
        self.assertEqual(
            redact_text("guardian/AbC123xYz9876543210tokenvalue"),
            "guardian/[REDACTED]")
        long_segment = "Ab1" * 14
        self.assertEqual(
            redact_text(f"https://example.com/r/{long_segment}/"),
            "https://example.com/r/[REDACTED]/")

    def test_normal_text_not_over_redacted(self):
        for text in (
            "Ada Lovelace scored 82 in Mathematics.",
            "The token count is 5 and the password policy is strict.",
            "Bearer certificates were presented to the class.",
            "commit 0123456789abcdef0123456789abcdef01234567 merged",
            "https://example.com/reports/first-term-broadsheet-summary/",
            "Term 1 broadsheet for JSS 2: average 78.5, position 3.",
        ):
            with self.subTest(text=text):
                self.assertEqual(redact_text(text), text)

    def test_idempotent_and_non_string(self):
        text = "password=hunter2 Authorization: Bearer abcdef123456"
        self.assertEqual(redact_text(redact_text(text)), redact_text(text))
        self.assertIsNone(redact_text(None))
        self.assertEqual(redact_text(42), 42)


class RedactingFilterTests(unittest.TestCase):
    def make_record(self, msg, args=None):
        if isinstance(args, dict):
            args = (args,)  # LogRecord expects a tuple holding the dict
        return logging.LogRecord("test", logging.INFO, __file__, 1,
                                 msg, args, None)

    def test_message_and_tuple_args(self):
        record = self.make_record("login password=hunter2 for %s",
                                  ("Bearer abcdef123456",))
        self.assertTrue(RedactingFilter().filter(record))
        message = record.getMessage()
        self.assertNotIn("hunter2", message)
        self.assertNotIn("abcdef123456", message)
        self.assertIn("[REDACTED]", message)

    def test_dict_args_and_exc_text(self):
        record = self.make_record("key %(key)s", {"key": "sk-abcdefgh12345678"})
        record.exc_text = "failed with token=abc123"
        RedactingFilter().filter(record)
        self.assertEqual(record.getMessage(), "key sk-[REDACTED]")
        self.assertEqual(record.exc_text, "failed with token=[REDACTED]")

    def test_through_a_handler(self):
        stream = io.StringIO()
        handler = logging.StreamHandler(stream)
        handler.addFilter(RedactingFilter())
        logger = logging.getLogger("eduassess.test_v09")
        logger.handlers = [handler]
        logger.setLevel(logging.INFO)
        logger.propagate = False
        try:
            logger.info("guardian link guardian/%s issued",
                        "AbC123xYz9876543210tokenvalue")
        finally:
            logger.handlers = []
        output = stream.getvalue()
        self.assertNotIn("AbC123xYz", output)
        self.assertIn("guardian/[REDACTED]", output)


class FakeClock:
    def __init__(self, now=1_000.0):
        self.now = now

    def __call__(self):
        return self.now


class RateLimiterTests(unittest.TestCase):
    def test_allow_then_deny_with_retry_after(self):
        clock = FakeClock(1_000.0)
        limiter = FixedWindowRateLimiter(clock=clock)
        self.assertEqual(limiter.check("ip-1", 2, 60), (True, 0.0, 1))
        self.assertEqual(limiter.check("ip-1", 2, 60), (True, 0.0, 0))
        allowed, retry_after, remaining = limiter.check("ip-1", 2, 60)
        self.assertFalse(allowed)
        self.assertEqual(remaining, 0)
        # Window [960, 1020): at t=1000, 20s remain.
        self.assertEqual(retry_after, 20.0)
        # Denied attempts do not consume allowance or extend the wait.
        clock.now = 1_010.0
        self.assertEqual(limiter.check("ip-1", 2, 60), (False, 10.0, 0))

    def test_window_rollover_and_key_isolation(self):
        clock = FakeClock(1_000.0)
        limiter = FixedWindowRateLimiter(clock=clock)
        limiter.check("a", 1, 60)
        self.assertFalse(limiter.check("a", 1, 60).allowed)
        self.assertTrue(limiter.check("b", 1, 60).allowed)
        clock.now = 1_020.0  # exactly the next aligned window
        result = limiter.check("a", 1, 60)
        self.assertTrue(result.allowed)
        self.assertEqual(result.remaining, 0)

    def test_peek_reset_prune_and_len(self):
        clock = FakeClock(1_000.0)
        limiter = RateLimiter(clock=clock)
        self.assertEqual(limiter.peek("a", 2, 60), (True, 0.0, 2))
        limiter.check("a", 2, 60)
        self.assertEqual(limiter.peek("a", 2, 60), (True, 0.0, 1))
        self.assertEqual(len(limiter), 1)
        limiter.reset("a")
        self.assertEqual(len(limiter), 0)
        limiter.check("a", 2, 60)
        limiter.check("b", 2, 60)
        clock.now = 2_000.0
        self.assertEqual(limiter.prune(), 2)
        self.assertEqual(len(limiter), 0)
        self.assertEqual(limiter.prune(), 0)

    def test_datetime_clock(self):
        moment = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
        limiter = FixedWindowRateLimiter(clock=lambda: moment)
        self.assertTrue(limiter.check("a", 1, 60).allowed)
        self.assertFalse(limiter.check("a", 1, 60).allowed)

    def test_invalid_arguments(self):
        limiter = FixedWindowRateLimiter(clock=FakeClock())
        for args in (("", 1, 60), ("  ", 1, 60), ("a", 0, 60),
                     ("a", -1, 60), ("a", True, 60), ("a", 1, 0),
                     ("a", 1, -60), ("a", 1, float("inf")),
                     ("a", 1, "60")):
            with self.assertRaises(ValueError, msg=repr(args)):
                limiter.check(*args)
        with self.assertRaises(ValueError):
            FixedWindowRateLimiter(clock="not callable")
        broken = FixedWindowRateLimiter(clock=lambda: float("nan"))
        with self.assertRaises(ValueError):
            broken.check("a", 1, 60)

    def test_thread_safety_exact_limit(self):
        limiter = FixedWindowRateLimiter(clock=FakeClock())
        allowed = []
        lock = threading.Lock()

        def attempt():
            result = limiter.check("shared", 50, 60)
            with lock:
                allowed.append(result.allowed)

        threads = [threading.Thread(target=attempt) for _ in range(200)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(sum(allowed), 50)


class RetentionCutoffTests(unittest.TestCase):
    def test_cutoff_arithmetic(self):
        now = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
        self.assertEqual(retention_cutoff(30, now),
                         now - timedelta(days=30))
        self.assertEqual(retention_cutoff(0, now), now)
        self.assertEqual(retention_cutoff(365, now).year, 2025)

    def test_default_now_is_aware_utc(self):
        before = datetime.now(timezone.utc)
        cutoff = retention_cutoff(7)
        after = datetime.now(timezone.utc)
        self.assertLessEqual(before - timedelta(days=7), cutoff)
        self.assertLessEqual(cutoff, after - timedelta(days=7))
        self.assertIsNotNone(cutoff.tzinfo)

    def test_invalid_days_and_now(self):
        now = datetime(2026, 12, 17, tzinfo=timezone.utc)
        for days in (-1, 36_501, 1.5, "30", True, None):
            with self.assertRaises(ValueError, msg=repr(days)):
                retention_cutoff(days, now)
        with self.assertRaises(ValueError):  # naive datetime rejected
            retention_cutoff(30, datetime(2026, 12, 17))
        with self.assertRaises(ValueError):
            retention_cutoff(30, "2026-12-17")


class BulkZipGuardTests(unittest.TestCase):
    def test_max_pdfs_counts_only_approved(self):
        approved = approved_entry(make_result("SYN-001"))
        pending_result = make_result("SYN-002")
        pending = BulkEntry(pending_result, CommentWorkflow(pending_result))
        _zip_bytes, manifest = build_bulk_report_zip(
            [approved, pending], max_pdfs=1)
        self.assertEqual(len(manifest["included"]), 1)
        self.assertEqual(len(manifest["skipped"]), 1)

    def test_max_pdfs_exceeded_raises(self):
        entries = [approved_entry(make_result(f"SYN-{i:03d}"))
                   for i in range(3)]
        with self.assertRaises(ValueError) as ctx:
            build_bulk_report_zip(entries, max_pdfs=2)
        self.assertIn("3 PDFs", str(ctx.exception))
        self.assertIn("limit of 2", str(ctx.exception))

    def test_max_total_bytes_exceeded_raises(self):
        entries = [approved_entry(make_result())]
        with self.assertRaises(ValueError) as ctx:
            build_bulk_report_zip(entries, max_total_bytes=10)
        self.assertIn("exceeding the limit of 10 bytes", str(ctx.exception))
        # None disables the caps deliberately.
        zip_bytes, manifest = build_bulk_report_zip(
            entries, max_pdfs=None, max_total_bytes=None)
        self.assertEqual(len(manifest["included"]), 1)
        self.assertTrue(zip_bytes.startswith(b"PK"))

    def test_invalid_bulk_limits(self):
        for kwargs in ({"max_pdfs": 0}, {"max_pdfs": -1},
                       {"max_pdfs": "2"}, {"max_total_bytes": 0},
                       {"max_total_bytes": True}):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                build_bulk_report_zip([], **kwargs)

    def test_filenames_safe_reserved_and_bounded(self):
        entries = [
            approved_entry(make_result("../../etc/passwd")),
            approved_entry(make_result("CON")),
            approved_entry(make_result("X" * 200)),
            approved_entry(make_result("X" * 200)),
        ]
        _zip_bytes, manifest = build_bulk_report_zip(entries)
        files = [item["file"] for item in manifest["included"]]
        self.assertEqual(files[0], "etc_passwd.pdf")
        self.assertEqual(files[1], "_CON.pdf")
        self.assertTrue(all(len(name) <= 120 for name in files))
        self.assertTrue(all(name.endswith(".pdf") for name in files))
        self.assertEqual(len(set(files)), 4)  # duplicates still unique


if __name__ == "__main__":
    unittest.main()
