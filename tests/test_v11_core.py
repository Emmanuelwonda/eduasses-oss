"""v1.1 core: template comments and report verification codes.

Synthetic data only. Covers the deterministic template provider
(bands, safe placeholders, no PII, honest labelling), the
EA-XXXX-XXXX-XXXX verification code (format, normalisation,
tamper detection, secreted HMAC, position invariance), and the
verification line in the HTML/PDF/bulk renderers.
"""
import io
import re
import unittest
import zipfile
from dataclasses import FrozenInstanceError, replace

from eduassess.ai import CommentWorkflow, MockProvider
from eduassess.bulk import BulkEntry, build_bulk_report_zip
from eduassess.comment_templates import (
    DEFAULT_COMMENT_TEMPLATES, MAX_TEMPLATE_LENGTH, TEMPLATE_PROVIDER,
    TEMPLATE_VERSION, CommentTemplates, TemplateComment,
    generate_template_comment,
)
from eduassess.gradebook import StudentResult, SubjectResult
from eduassess.pdf_report import render_report_card_pdf
from eduassess.report import render_report_card_html
from eduassess.verification import (
    normalize_verification_code, verification_code_for_result,
    verify_report_code,
)

CODE_RE = re.compile(
    r"^EA-[0-9ABCDEFGHJKMNPQRSTVWXYZ]{4}"
    r"-[0-9ABCDEFGHJKMNPQRSTVWXYZ]{4}"
    r"-[0-9ABCDEFGHJKMNPQRSTVWXYZ]{4}$"
)


def result_for(subjects=(("Mathematics", 82.0, "A"), ("English", 74.0, "B")),
               average=78.0, **kwargs):
    kwargs.setdefault("term", "Term 1")
    kwargs.setdefault("session", "2026/2027")
    return StudentResult(
        "SYN-001", "Synthetic Student", "JSS 2",
        tuple(SubjectResult(*s) for s in subjects),
        average, **kwargs,
    )


def single(average):
    return result_for((("Mathematics", average, "A"),), average)


class TemplateBandTests(unittest.TestCase):
    def test_band_boundaries(self):
        cases = [
            (100.0, "excellent"), (75.0, "excellent"),
            (74.99, "good"), (60.0, "good"),
            (59.99, "developing"), (45.0, "developing"),
            (44.99, "needs_support"), (0.0, "needs_support"),
        ]
        for average, band in cases:
            with self.subTest(average=average):
                self.assertEqual(
                    generate_template_comment(single(average)).band, band
                )

    def test_band_uses_result_average_not_recomputed(self):
        # Subjects average 90 but the stored average says 50: the
        # stored average is the printed fact, so it picks the band.
        result = result_for((("Mathematics", 90.0, "A"),), 50.0)
        self.assertEqual(generate_template_comment(result).band,
                         "developing")

    def test_defaults_and_partial_override(self):
        self.assertEqual(DEFAULT_COMMENT_TEMPLATES, CommentTemplates())
        custom = CommentTemplates(excellent="Superb: {average}.")
        self.assertEqual(custom.excellent, "Superb: {average}.")
        self.assertEqual(custom.good, DEFAULT_COMMENT_TEMPLATES.good)
        comment = generate_template_comment(single(80.0), custom)
        self.assertTrue(comment.comment.endswith("Superb: 80."))
        # Other bands still use the default wording.
        self.assertIn("Good progress",
                      generate_template_comment(single(65.0), custom).comment)

    def test_frozen(self):
        with self.assertRaises(FrozenInstanceError):
            DEFAULT_COMMENT_TEMPLATES.excellent = "Other"
        comment = generate_template_comment(result_for())
        with self.assertRaises(FrozenInstanceError):
            comment.band = "good"


class TemplateValidationTests(unittest.TestCase):
    def test_empty_and_length_cap(self):
        CommentTemplates(excellent="x" * MAX_TEMPLATE_LENGTH)
        for bad in ("", "   ", "x" * (MAX_TEMPLATE_LENGTH + 1),
                    None, 42, ["text"]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                CommentTemplates(excellent=bad)
        # Every band is validated, not just the one being generated.
        with self.assertRaises(ValueError):
            CommentTemplates(needs_support="")

    def test_all_safe_placeholders_render(self):
        templates = CommentTemplates(
            good=(
                "avg={average} best={best_subject}:{best_total} "
                "weak={weakest_subject}:{weakest_total} "
                "count={subject_count} s=[{strengths}] w=[{weaknesses}]"
            )
        )
        result = result_for(
            (("Mathematics", 82.5, "A"), ("English", 74.0, "B"),
             ("Art", 40.0, "E")),
            65.5,
        )
        comment = generate_template_comment(result, templates)
        self.assertIn(
            "avg=65.5 best=Mathematics:82.5 weak=Art:40 count=3 "
            "s=[Mathematics, English] w=[Art]",
            comment.comment,
        )

    def test_unsafe_placeholders_rejected(self):
        unsafe = [
            "{name}", "{student_id}", "{class_name}", "{position}",
            "{unknown}", "{}", "{0}", "{average.real}",
            "{strengths[0]}", "{average!r}", "{average!s}",
            "{average:.2f}", "{average:>10}", "{ average}",
            "{average }", "{average", "average}", "{{average}}",
            "100% {average} }", "{average:{subject_count}}",
        ]
        for text in unsafe:
            with self.subTest(template=text):
                with self.assertRaises(ValueError):
                    CommentTemplates(good=text)

    def test_wrong_templates_type(self):
        for bad in ("text", {"good": "x"}, 42):
            with self.assertRaises(TypeError):
                generate_template_comment(result_for(), bad)


class TemplateGenerationTests(unittest.TestCase):
    def test_label_provider_and_version(self):
        comment = generate_template_comment(result_for())
        self.assertTrue(
            comment.comment.startswith(
                "Template-generated comment (not AI): "
            )
        )
        self.assertEqual(comment.provider, TEMPLATE_PROVIDER)
        self.assertEqual(comment.provider, "template")
        self.assertEqual(comment.template_version, TEMPLATE_VERSION)
        self.assertEqual(comment.template_version,
                         "eduassess-template-comment/v1")
        self.assertIsInstance(comment, TemplateComment)
        self.assertIsInstance(comment.strengths, tuple)
        self.assertIsInstance(comment.next_steps, tuple)

    def test_no_student_pii(self):
        result = StudentResult(
            "SECRET-ID-99", "Zainab Distinctive-Name", "Class-XYZ-7",
            (SubjectResult("Mathematics", 82.0, "A"),
             SubjectResult("English", 40.0, "E")),
            61.0, position=3, term="Term 1", session="2026/2027",
        )
        comment = generate_template_comment(result)
        haystack = " ".join(
            [comment.comment, *comment.strengths, *comment.next_steps]
        )
        for pii in ("SECRET-ID-99", "Zainab", "Distinctive-Name",
                    "Class-XYZ-7"):
            self.assertNotIn(pii, haystack)

    def test_empty_subjects_raise(self):
        with self.assertRaises(ValueError):
            generate_template_comment(result_for((), 0.0))

    def test_deterministic_and_ties_by_subject_name(self):
        subjects = (
            ("Biology", 80.0, "A"), ("Art", 80.0, "A"),
            ("Drama", 50.0, "C"), ("Chemistry", 50.0, "C"),
        )
        forward = generate_template_comment(result_for(subjects, 65.0))
        reversed_input = generate_template_comment(
            result_for(tuple(reversed(subjects)), 65.0)
        )
        self.assertEqual(forward, reversed_input)
        self.assertEqual(forward, generate_template_comment(
            result_for(subjects, 65.0)))
        # Best tie -> Art (name order); strengths strongest-first,
        # ties by name; no subject below 50, so the weakest (tie ->
        # Chemistry) is the single next step.
        self.assertEqual(forward.strengths, ("Art", "Biology"))
        self.assertEqual(forward.next_steps,
                         ("Regular practice in Chemistry",))
        templates = CommentTemplates(
            good="best={best_subject} weak={weakest_subject}")
        self.assertIn(
            "best=Art weak=Chemistry",
            generate_template_comment(result_for(subjects, 65.0),
                                      templates).comment,
        )

    def test_strengths_threshold_and_fallback(self):
        # Every subject >= 70 is a strength, strongest first.
        comment = generate_template_comment(result_for(
            (("English", 70.0, "A"), ("Mathematics", 95.0, "A"),
             ("Art", 69.99, "B")),
            78.33,
        ))
        self.assertEqual(comment.strengths, ("Mathematics", "English"))
        # None >= 70: fall back to the single best subject (relative
        # strength), documented in the module docstring.
        comment = generate_template_comment(result_for(
            (("English", 55.0, "C"), ("Mathematics", 65.0, "B")),
            60.0,
        ))
        self.assertEqual(comment.strengths, ("Mathematics",))

    def test_weaknesses_threshold_and_fallback(self):
        # Every subject < 50 is a weakness, weakest first.
        comment = generate_template_comment(result_for(
            (("English", 49.99, "D"), ("Mathematics", 30.0, "F"),
             ("Art", 50.0, "C"), ("Music", 90.0, "A")),
            54.99,
        ))
        self.assertEqual(
            comment.next_steps,
            ("Regular practice in Mathematics",
             "Regular practice in English"),
        )
        # None < 50: fall back to the single weakest subject.
        comment = generate_template_comment(result_for(
            (("English", 55.0, "C"), ("Mathematics", 65.0, "B")),
            60.0,
        ))
        self.assertEqual(comment.next_steps,
                         ("Regular practice in English",))

    def test_numbers_come_from_result(self):
        comment = generate_template_comment(result_for(
            (("Mathematics", 82.50, "A"), ("English", 74.25, "B")),
            78.38,
        ))
        self.assertIn("average of 78.38", comment.comment)
        self.assertIn("Mathematics (82.5)", comment.comment)
        self.assertIn("English (74.25)", comment.comment)


class VerificationCodeTests(unittest.TestCase):
    def test_format_and_alphabet(self):
        for average in (0.0, 50.0, 78.0, 100.0):
            code = verification_code_for_result(single(average))
            self.assertRegex(code, CODE_RE)
            for excluded in "ILOU":
                self.assertNotIn(excluded, code[3:])

    def test_deterministic_and_order_independent(self):
        result = result_for()
        self.assertEqual(verification_code_for_result(result),
                         verification_code_for_result(result_for()))
        shuffled = result_for(tuple(reversed(
            (("Mathematics", 82.0, "A"), ("English", 74.0, "B")))))
        self.assertEqual(verification_code_for_result(result),
                         verification_code_for_result(shuffled))
        # 82 and 82.0 are the same printed score.
        self.assertEqual(
            verification_code_for_result(single(82)),
            verification_code_for_result(single(82.0)),
        )

    def test_name_class_position_do_not_change_code(self):
        result = result_for(position=2)
        code = verification_code_for_result(result)
        for changed in (
            replace(result, name="Completely Different Name"),
            replace(result, class_name="Other Class"),
            replace(result, position=1),
            replace(result, position=None),
        ):
            self.assertEqual(verification_code_for_result(changed), code)
            self.assertTrue(verify_report_code(changed, code))

    def test_tampering_changes_code(self):
        result = result_for()
        code = verification_code_for_result(result)
        tampered = [
            replace(result, student_id="SYN-002"),
            replace(result, term="Term 2"),
            replace(result, session="2027/2028"),
            replace(result, average=78.01),
            replace(result, subjects=(
                SubjectResult("Mathematics", 83.0, "A"),
                SubjectResult("English", 74.0, "B"))),
            replace(result, subjects=(
                SubjectResult("Mathematics", 82.0, "B"),
                SubjectResult("English", 74.0, "B"))),
            replace(result, subjects=(
                SubjectResult("Mathematics", 82.0, "A"),
                SubjectResult("French", 74.0, "B"))),
            replace(result, subjects=result.subjects[:1]),
        ]
        for changed in tampered:
            with self.subTest(changed=changed):
                self.assertNotEqual(
                    verification_code_for_result(changed), code)
                self.assertFalse(verify_report_code(changed, code))

    def test_term_session_arguments(self):
        result = result_for()
        # Explicit arguments equal to the stored values: same code.
        self.assertEqual(
            verification_code_for_result(result, term="Term 1",
                                         session="2026/2027"),
            verification_code_for_result(result),
        )
        # A different printed term mints a different code, and
        # verification needs the same term.
        other = verification_code_for_result(result, term="Term 2")
        self.assertNotEqual(other, verification_code_for_result(result))
        self.assertTrue(verify_report_code(result, other, term="Term 2"))
        self.assertFalse(verify_report_code(result, other))
        # An explicit empty term overrides the stored one.
        self.assertEqual(
            verification_code_for_result(result, term=""),
            verification_code_for_result(replace(result, term="")),
        )

    def test_secret_changes_code_and_verifies(self):
        result = result_for()
        plain = verification_code_for_result(result)
        secreted = verification_code_for_result(
            result, secret="synthetic-school-secret")
        self.assertRegex(secreted, CODE_RE)
        self.assertNotEqual(secreted, plain)
        self.assertTrue(verify_report_code(
            result, secreted, secret="synthetic-school-secret"))
        # str and bytes forms of the same secret agree.
        self.assertEqual(
            secreted,
            verification_code_for_result(
                result, secret=b"synthetic-school-secret"),
        )
        self.assertFalse(verify_report_code(result, secreted))
        self.assertFalse(verify_report_code(
            result, secreted, secret="wrong-secret"))
        self.assertFalse(verify_report_code(
            result, plain, secret="synthetic-school-secret"))

    def test_empty_or_wrong_type_secret_rejected(self):
        result = result_for()
        for bad in ("", b""):
            with self.assertRaises(ValueError):
                verification_code_for_result(result, secret=bad)
        with self.assertRaises(TypeError):
            verification_code_for_result(result, secret=42)


class NormalizeAndVerifyTests(unittest.TestCase):
    def setUp(self):
        self.result = result_for()
        self.code = verification_code_for_result(self.result)
        self.groups = self.code[3:].split("-")

    def test_accepted_forms(self):
        a, b, c = self.groups
        forms = [
            self.code,
            self.code.lower(),
            f"  {self.code}  ",
            f"EA {a} {b} {c}",
            f"ea-{a.lower()}-{b.lower()}-{c.lower()}",
            f"{a}-{b}-{c}",
            f"{a}{b}{c}",
            f"EA{a}{b}{c}",
            f"{a} {b} {c}",
        ]
        for form in forms:
            with self.subTest(form=form):
                self.assertEqual(normalize_verification_code(form),
                                 self.code)
                self.assertTrue(verify_report_code(self.result, form))

    def test_malformed_forms(self):
        a, b, c = self.groups
        malformed = [
            "", "   ", "EA-", "EA-XXXX", f"EA-{a}-{b}",
            f"EA-{a}-{b}-{c}-DDDD", f"EA-{a}-{b}-{c}D",
            f"EB-{a}-{b}-{c}", f"EA-{a}-{b}-{c}!",
            "EA-IOIO-IOIO-IOIO",  # excluded alphabet letters
            "EA-UUUU-UUUU-UUUU",
            f"EA_{a}_{b}_{c}", None, 42, b"EA-XXXX-XXXX-XXXX",
            [self.code],
        ]
        for form in malformed:
            with self.subTest(form=repr(form)):
                self.assertIsNone(normalize_verification_code(form))
                self.assertFalse(verify_report_code(self.result, form))

    def test_well_formed_but_wrong_code(self):
        wrong = "EA-0000-0000-0000"
        if wrong == self.code:  # pragma: no cover - cannot happen here
            wrong = "EA-0000-0000-0001"
        self.assertEqual(normalize_verification_code(wrong), wrong)
        self.assertFalse(verify_report_code(self.result, wrong))


class HtmlVerificationTests(unittest.TestCase):
    def test_auto_code_printed(self):
        result = result_for()
        html = render_report_card_html(result)
        self.assertIn(
            f"<p>Verification code: "
            f"{verification_code_for_result(result)}</p>",
            html,
        )

    def test_explicit_code_printed_and_escaped(self):
        html = render_report_card_html(
            result_for(), verification_code="EA-AAAA-BBBB-CCCC")
        self.assertIn("Verification code: EA-AAAA-BBBB-CCCC", html)
        html = render_report_card_html(
            result_for(), verification_code="<script>x</script>")
        self.assertNotIn("<script>x", html)
        self.assertIn("&lt;script&gt;", html)

    def test_disable_restores_historical_output(self):
        result = result_for()
        disabled = render_report_card_html(result, verification_code="")
        self.assertNotIn("Verification code", disabled)
        self.assertEqual(
            disabled,
            render_report_card_html(result, verification_code=False),
        )
        self.assertIn("<body><h1>School</h1>", disabled)
        self.assertNotEqual(disabled, render_report_card_html(result))

    def test_invalid_verification_code_type(self):
        for bad in (True, 42, ["EA-AAAA-BBBB-CCCC"]):
            with self.assertRaises(TypeError):
                render_report_card_html(result_for(),
                                        verification_code=bad)


class PdfVerificationTests(unittest.TestCase):
    def test_auto_code_printed(self):
        result = result_for()
        pdf = render_report_card_pdf(result)
        self.assertIn(
            f"Verification code: "
            f"{verification_code_for_result(result)}".encode(),
            pdf,
        )

    def test_auto_code_binds_printed_term(self):
        result = result_for()
        pdf = render_report_card_pdf(result, term="Term 2")
        self.assertIn(
            verification_code_for_result(result, term="Term 2").encode(),
            pdf,
        )
        self.assertNotIn(
            verification_code_for_result(result).encode(), pdf)

    def test_explicit_and_disable(self):
        result = result_for()
        pdf = render_report_card_pdf(
            result, verification_code="EA-AAAA-BBBB-CCCC")
        self.assertIn(b"Verification code: EA-AAAA-BBBB-CCCC", pdf)
        # Parentheses in an explicit code are PDF-escaped.
        pdf = render_report_card_pdf(
            result, verification_code="EA-(AAAA)-BBBB")
        self.assertIn(b"EA-\\(AAAA\\)-BBBB", pdf)

        disabled = render_report_card_pdf(result, verification_code="")
        self.assertNotIn(b"Verification code", disabled)
        self.assertEqual(
            disabled,
            render_report_card_pdf(result, verification_code=False),
        )
        self.assertNotEqual(disabled, render_report_card_pdf(result))
        # Deterministic with the code line too.
        self.assertEqual(render_report_card_pdf(result),
                         render_report_card_pdf(result))

    def test_invalid_verification_code_type(self):
        for bad in (True, 42):
            with self.assertRaises(TypeError):
                render_report_card_pdf(result_for(),
                                       verification_code=bad)


class BulkVerificationTests(unittest.TestCase):
    def approved_entry(self, result=None, **kwargs):
        result = result or result_for()
        workflow = CommentWorkflow(result)
        workflow.suggest(MockProvider())
        workflow.approve("Mrs T")
        return BulkEntry(result, workflow, **kwargs)

    def pdf_from(self, zip_bytes, manifest):
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            self.assertIn("manifest.json", archive.namelist())
            return archive.read(manifest["included"][0]["file"])

    def test_default_unsecreted_code_and_manifest_shape(self):
        result = result_for()
        zip_bytes, manifest = build_bulk_report_zip(
            [self.approved_entry(result)], term="Term 1")
        self.assertEqual(set(manifest),
                         {"included", "skipped", "school_name", "term"})
        self.assertEqual(manifest["included"],
                         [{"student_id": "SYN-001", "file": "SYN-001.pdf"}])
        self.assertEqual(manifest["skipped"], [])
        pdf = self.pdf_from(zip_bytes, manifest)
        self.assertIn(
            f"Verification code: "
            f"{verification_code_for_result(result)}".encode(),
            pdf,
        )

    def test_secret_mints_secreted_codes(self):
        result = result_for()
        zip_bytes, manifest = build_bulk_report_zip(
            [self.approved_entry(result)], term="Term 1",
            verification_secret="synthetic-school-secret")
        pdf = self.pdf_from(zip_bytes, manifest)
        secreted = verification_code_for_result(
            result, term="Term 1", secret="synthetic-school-secret")
        self.assertIn(f"Verification code: {secreted}".encode(), pdf)
        self.assertNotIn(
            verification_code_for_result(result).encode(), pdf)
        # The secret itself is nowhere in the ZIP.
        self.assertNotIn(b"synthetic-school-secret", zip_bytes)

    def test_entry_explicit_wins_over_secret(self):
        zip_bytes, manifest = build_bulk_report_zip(
            [self.approved_entry(
                verification_code="EA-AAAA-BBBB-CCCC")],
            verification_secret="synthetic-school-secret")
        pdf = self.pdf_from(zip_bytes, manifest)
        self.assertIn(b"Verification code: EA-AAAA-BBBB-CCCC", pdf)

    def test_entry_disable_wins_over_secret(self):
        for disabled in (False, ""):
            with self.subTest(disabled=repr(disabled)):
                zip_bytes, manifest = build_bulk_report_zip(
                    [self.approved_entry(verification_code=disabled)],
                    verification_secret="synthetic-school-secret")
                pdf = self.pdf_from(zip_bytes, manifest)
                self.assertNotIn(b"Verification code", pdf)
                self.assertEqual(
                    set(manifest),
                    {"included", "skipped", "school_name", "term"})

    def test_invalid_secret_rejected(self):
        with self.assertRaises(ValueError):
            build_bulk_report_zip([self.approved_entry()],
                                  verification_secret="")
        with self.assertRaises(TypeError):
            build_bulk_report_zip([self.approved_entry()],
                                  verification_secret=42)


if __name__ == "__main__":
    unittest.main()
