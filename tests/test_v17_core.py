"""v1.7 core: question bank, paper assembly, MCQ marking, result SMS.

Synthetic data only (invented questions, names and codes for tests);
nothing here describes a real school, student or exam board, and no
question content ships with the package.
"""
import csv
import io
import unittest

import eduassess
from eduassess.question_bank import (
    QUESTION_DIFFICULTIES, QUESTION_TYPES, BankQuestion,
    InsufficientQuestionsError, Paper, assemble_paper,
    export_questions_csv, mark_mcq, normalise_answer_key,
    parse_questions_csv, render_marking_scheme_html,
    render_marking_scheme_pdf, render_question_paper_html,
    render_question_paper_pdf, validate_question,
)
from eduassess.sms_text import (
    SmsText, format_result_sms, gsm_septets, result_sms_csv,
    sms_segments,
)

HEADER = (
    "subject,topic,difficulty,type,question,options,answer,marks,"
    "explanation"
)


def mcq(**overrides):
    defaults = dict(
        subject="Mathematics", topic="Fractions", difficulty="easy",
        qtype="mcq", text="What is one half of 10?",
        options=("3", "5", "10", "20"), answer_key="B", marks=2.0,
        explanation="Half of 10 is 5.",
    )
    defaults.update(overrides)
    return BankQuestion(**defaults)


def pool(count=10, **overrides):
    return [
        mcq(text=f"Synthetic question {i}?", id=i, **overrides)
        for i in range(count)
    ]


class ValidateQuestionTests(unittest.TestCase):
    def test_valid_mcq_short_and_essay(self):
        self.assertEqual(validate_question(mcq()), [])
        self.assertEqual(validate_question(mcq(
            qtype="short", options=(), answer_key="Five.",
        )), [])
        # Essay marking notes are optional; options are not allowed.
        self.assertEqual(validate_question(mcq(
            qtype="essay", options=(), answer_key="",
        )), [])
        self.assertEqual(validate_question(mcq(
            qtype="essay", options=(),
            answer_key="Award marks for a clear argument.",
        )), [])

    def test_mcq_answer_by_letter_and_exact_text(self):
        self.assertEqual(validate_question(mcq(answer_key="b")), [])
        self.assertEqual(validate_question(mcq(answer_key=" B ")), [])
        self.assertEqual(validate_question(mcq(answer_key="5")), [])

    def test_mcq_option_rules(self):
        errors = validate_question(mcq(options=("5",), answer_key="A"))
        self.assertTrue(any("at least 2 options" in e for e in errors))
        errors = validate_question(mcq(options=("5", " ", "10")))
        self.assertTrue(any("must not be empty" in e for e in errors))
        errors = validate_question(mcq(options=("5", "5", "10")))
        self.assertTrue(any("must be distinct" in e for e in errors))
        errors = validate_question(mcq(options=(), answer_key=""))
        self.assertTrue(any("at least 2 options" in e for e in errors))

    def test_mcq_answer_must_match_an_option(self):
        for bad in ("", "E", "Z", "six", "B. 5"):
            errors = validate_question(mcq(answer_key=bad))
            self.assertTrue(
                any("MCQ answer" in e for e in errors), msg=bad,
            )

    def test_short_needs_model_answer(self):
        errors = validate_question(mcq(
            qtype="short", options=(), answer_key="  ",
        ))
        self.assertTrue(any("model answer" in e for e in errors))

    def test_short_and_essay_forbid_options(self):
        for qtype in ("short", "essay"):
            errors = validate_question(mcq(
                qtype=qtype, answer_key="Model answer.",
            ))
            self.assertTrue(
                any("must not have options" in e for e in errors),
                msg=qtype,
            )

    def test_required_fields_marks_difficulty_and_type(self):
        errors = validate_question(mcq(
            subject=" ", topic="", text="", difficulty="trivial",
            qtype="true-false", marks=0,
        ))
        joined = "; ".join(errors)
        for fragment in (
            "subject is required", "topic is required",
            "question text is required", "difficulty must be one of",
            "type must be one of", "marks must be positive",
        ):
            self.assertIn(fragment, joined)

    def test_marks_must_be_positive_number(self):
        for bad in (0, -1, "two", None):
            errors = validate_question(mcq(marks=bad))
            self.assertTrue(
                any("marks must be positive" in e for e in errors),
                msg=repr(bad),
            )
        self.assertEqual(validate_question(mcq(marks=0.5)), [])

    def test_constants(self):
        self.assertEqual(QUESTION_TYPES, ("mcq", "short", "essay"))
        self.assertEqual(
            QUESTION_DIFFICULTIES, ("easy", "medium", "hard"),
        )

    def test_options_coerced_to_tuple_and_frozen(self):
        question = mcq(options=["3", "5"])
        self.assertEqual(question.options, ("3", "5"))
        with self.assertRaises(Exception):
            question.text = "Changed?"


class NormaliseAnswerKeyTests(unittest.TestCase):
    OPTIONS = ("3", "5", "10", "20")

    def test_letter_case_and_space_tolerant(self):
        self.assertEqual(
            normalise_answer_key("mcq", "b", self.OPTIONS), "B",
        )
        self.assertEqual(
            normalise_answer_key("mcq", " c ", self.OPTIONS), "C",
        )

    def test_exact_option_text_becomes_letter(self):
        self.assertEqual(
            normalise_answer_key("mcq", "10", self.OPTIONS), "C",
        )
        self.assertEqual(
            normalise_answer_key("mcq", " 20 ", self.OPTIONS), "D",
        )

    def test_unusable_mcq_keys_are_empty(self):
        for bad in ("", None, "E", "Z", "six", "AB", "5.0"):
            self.assertEqual(
                normalise_answer_key("mcq", bad, self.OPTIONS), "",
                msg=repr(bad),
            )
        self.assertEqual(normalise_answer_key("mcq", "A", ()), "")

    def test_short_and_essay_keys_are_stripped_text(self):
        self.assertEqual(
            normalise_answer_key("short", "  Five. "), "Five.",
        )
        self.assertEqual(normalise_answer_key("essay", None), "")


class ParseQuestionsCsvTests(unittest.TestCase):
    def test_valid_import_all_types(self):
        text = "\n".join([
            HEADER,
            "Mathematics,Fractions,easy,mcq,What is half of 10?,"
            "3 | 5 | 10 | 20,B,2,Half of 10 is 5.",
            "English,Comprehension,medium,short,"
            "Why did Ada smile?,,She passed.,3,",
            "English,Essay writing,hard,essay,"
            "Discuss kindness.,,Award clear arguments.,10,",
        ])
        questions, errors = parse_questions_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(len(questions), 3)
        self.assertEqual(questions[0].options, ("3", "5", "10", "20"))
        self.assertEqual(questions[0].answer_key, "B")
        self.assertEqual(questions[0].marks, 2.0)
        self.assertEqual(questions[0].explanation, "Half of 10 is 5.")
        self.assertEqual(questions[1].options, ())
        self.assertEqual(questions[1].answer_key, "She passed.")
        self.assertEqual(questions[2].qtype, "essay")

    def test_options_pipe_parsing_and_answer_by_exact_text(self):
        text = "\n".join([
            HEADER,
            "Mathematics,Fractions,EASY,MCQ,Half of 10?,"
            "3|5|10,5,1,",
        ])
        questions, errors = parse_questions_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(questions[0].options, ("3", "5", "10"))
        self.assertEqual(questions[0].answer_key, "B")
        self.assertEqual(questions[0].difficulty, "easy")
        self.assertEqual(questions[0].qtype, "mcq")

    def test_explanation_column_may_be_omitted(self):
        text = (
            "subject,topic,difficulty,type,question,options,answer,"
            "marks\n"
            "Mathematics,Fractions,easy,mcq,Half of 10?,3 | 5,A,1\n"
        )
        questions, errors = parse_questions_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(questions[0].explanation, "")

    def test_per_line_errors_valid_rows_still_import(self):
        text = "\n".join([
            HEADER,
            "Mathematics,Fractions,easy,mcq,Half of 10?,3 | 5,B,1,",
            "Mathematics,Fractions,easy,mcq,Bad key?,3 | 5,Z,1,",
            "Mathematics,Fractions,easy,mcq,Bad marks?,3 | 5,B,two,",
            ",Fractions,easy,mcq,No subject?,3 | 5,B,1,",
            "English,Comprehension,medium,short,Why?,,,3,",
        ])
        questions, errors = parse_questions_csv(text)
        self.assertEqual(len(questions), 1)
        self.assertEqual(len(errors), 4)
        self.assertTrue(errors[0].startswith("line 3:"), errors)
        self.assertIn("MCQ answer", errors[0])
        self.assertTrue(errors[1].startswith("line 4:"), errors)
        self.assertIn("marks must be a number", errors[1])
        self.assertTrue(errors[2].startswith("line 5:"), errors)
        self.assertIn("subject is required", errors[2])
        self.assertTrue(errors[3].startswith("line 6:"), errors)
        self.assertIn("model answer", errors[3])

    def test_missing_columns(self):
        questions, errors = parse_questions_csv(
            "subject,topic,question\nMathematics,Fractions,Half?\n"
        )
        self.assertEqual(questions, [])
        self.assertEqual(len(errors), 1)
        self.assertIn("missing column(s)", errors[0])
        self.assertIn("difficulty", errors[0])
        self.assertIn("answer", errors[0])

    def test_empty_file(self):
        for text in ("", "   \n  ", None):
            questions, errors = parse_questions_csv(text)
            self.assertEqual(questions, [])
            self.assertEqual(errors, ["line 1: file is empty"])

    def test_blank_lines_skipped_and_marks_default(self):
        text = "\n".join([
            HEADER,
            "",
            "Mathematics,Fractions,easy,mcq,Half of 10?,3 | 5,B,,",
            "   ",
        ])
        questions, errors = parse_questions_csv(text)
        self.assertEqual(errors, [])
        self.assertEqual(len(questions), 1)
        self.assertEqual(questions[0].marks, 1.0)


class ExportQuestionsCsvTests(unittest.TestCase):
    def test_round_trip(self):
        original = [
            mcq(),
            mcq(
                subject="English", topic="Comprehension",
                difficulty="medium", qtype="short",
                text="Why did Ada smile?", options=(),
                answer_key="She passed, with honours.", marks=3.5,
                explanation="",
            ),
            mcq(
                subject="English", topic="Essay writing",
                difficulty="hard", qtype="essay",
                text="Discuss kindness.", options=(),
                answer_key="Award clear arguments.", marks=10,
                explanation="",
            ),
        ]
        exported = export_questions_csv(original)
        self.assertTrue(exported.startswith(HEADER))
        questions, errors = parse_questions_csv(exported)
        self.assertEqual(errors, [])
        self.assertEqual(len(questions), len(original))
        for got, want in zip(questions, original):
            self.assertEqual(got.subject, want.subject)
            self.assertEqual(got.topic, want.topic)
            self.assertEqual(got.difficulty, want.difficulty)
            self.assertEqual(got.qtype, want.qtype)
            self.assertEqual(got.text, want.text)
            self.assertEqual(got.options, want.options)
            self.assertEqual(got.answer_key, want.answer_key)
            self.assertEqual(got.marks, float(want.marks))
            self.assertEqual(got.explanation, want.explanation)

    def test_formula_injection_escaping(self):
        exported = export_questions_csv([mcq(
            subject="@SUM(A1:A9)", text="=2+5+cmd|'calc'",
            explanation="+danger",
        )])
        rows = list(csv.reader(io.StringIO(exported)))
        self.assertEqual(rows[1][0], "'@SUM(A1:A9)")
        self.assertEqual(rows[1][4], "'=2+5+cmd|'calc'")
        self.assertEqual(rows[1][8], "'+danger")
        # Ordinary cells are untouched.
        self.assertEqual(rows[1][1], "Fractions")


class AssemblePaperTests(unittest.TestCase):
    def test_deterministic_same_seed(self):
        bank = pool(12)
        spec = [("Fractions", "easy", 4)]
        first = assemble_paper(bank, spec, seed=7, subject="Mathematics")
        second = assemble_paper(
            list(reversed(bank)), spec, seed=7, subject="Mathematics",
        )
        self.assertEqual(
            [q.id for q in first.questions],
            [q.id for q in second.questions],
        )
        self.assertEqual(first.seed, 7)
        self.assertEqual(first.question_count, 4)
        self.assertEqual(first.total_marks, 8.0)

    def test_different_seed_can_differ(self):
        bank = pool(20)
        spec = [("Fractions", "easy", 5)]
        picks = {
            tuple(q.id for q in assemble_paper(bank, spec, seed=s).questions)
            for s in range(10)
        }
        self.assertGreater(len(picks), 1)

    def test_bucket_topic_difficulty_subject_filtering(self):
        bank = (
            pool(3, topic="Fractions", difficulty="easy")
            + pool(3, topic="Decimals", difficulty="easy")
            + pool(3, topic="Fractions", difficulty="hard")
            + pool(3, topic="Fractions", difficulty="easy",
                   subject="English")
        )
        # Re-id so every question is distinguishable.
        bank = [
            BankQuestion(**{**q.__dict__, "id": i})
            for i, q in enumerate(bank)
        ]
        paper = assemble_paper(
            bank,
            [("fractions", "easy", 3), ("Decimals", "easy", 2)],
            seed=1, subject="mathematics",
        )
        self.assertEqual(len(paper.sections), 2)
        self.assertEqual(paper.sections[0].topic, "fractions")
        for question in paper.sections[0].questions:
            self.assertEqual(question.topic, "Fractions")
            self.assertEqual(question.difficulty, "easy")
            self.assertEqual(question.subject, "Mathematics")
        for question in paper.sections[1].questions:
            self.assertEqual(question.topic, "Decimals")
        self.assertIsInstance(paper, Paper)

    def test_no_duplicates_across_buckets(self):
        bank = pool(6)
        paper = assemble_paper(
            bank,
            [("Fractions", "easy", 3), ("Fractions", "easy", 3)],
            seed=3,
        )
        ids = [q.id for q in paper.questions]
        self.assertEqual(len(ids), 6)
        self.assertEqual(len(set(ids)), 6)

    def test_dict_spec_entries(self):
        paper = assemble_paper(
            pool(4),
            [{"topic": "Fractions", "difficulty": "EASY", "count": 2}],
            seed=0,
        )
        self.assertEqual(paper.question_count, 2)
        self.assertEqual(paper.sections[0].difficulty, "easy")

    def test_insufficient_questions_lists_every_shortfall(self):
        bank = pool(2) + pool(1, topic="Decimals", difficulty="hard")
        with self.assertRaises(InsufficientQuestionsError) as caught:
            assemble_paper(bank, [
                ("Fractions", "easy", 5),
                ("Decimals", "hard", 3),
                ("Geometry", "medium", 1),
            ])
        shortfalls = caught.exception.shortfalls
        self.assertEqual(len(shortfalls), 3)
        self.assertEqual(shortfalls[0], {
            "topic": "Fractions", "difficulty": "easy",
            "requested": 5, "available": 2,
        })
        self.assertEqual(shortfalls[1]["available"], 1)
        self.assertEqual(shortfalls[2]["available"], 0)
        message = str(caught.exception)
        self.assertIn("Fractions (easy): requested 5, available 2",
                      message)
        self.assertIn("Geometry (medium)", message)
        # It is a ValueError, so generic handlers still catch it.
        self.assertIsInstance(caught.exception, ValueError)

    def test_malformed_spec(self):
        bank = pool(4)
        for spec in (
            [],
            [("", "easy", 1)],
            [("  ", "easy", 1)],
            [("Fractions", "trivial", 1)],
            [("Fractions", "easy", 0)],
            [("Fractions", "easy", -2)],
            [("Fractions", "easy", 1.5)],
            [("Fractions", "easy", True)],
            [("Fractions", "easy", "2")],
            [{"topic": "Fractions", "difficulty": "easy"}],
        ):
            with self.assertRaises(ValueError, msg=repr(spec)):
                assemble_paper(bank, spec)


class MarkMcqTests(unittest.TestCase):
    def setUp(self):
        self.questions = [
            mcq(id="q1", answer_key="B", marks=2.0),
            mcq(id="q2", answer_key="A", marks=3.0,
                text="Another question?"),
            mcq(id="q3", answer_key="D", marks=5.0,
                text="Third question?"),
        ]

    def test_correct_wrong_missing_and_weighting(self):
        score, max_score, detail = mark_mcq(
            self.questions, {"q1": "b", "q2": "C"},
        )
        self.assertEqual(score, 2.0)
        self.assertEqual(max_score, 10.0)
        self.assertEqual(detail["q1"]["earned"], 2.0)
        self.assertEqual(detail["q1"]["given"], "B")
        self.assertEqual(detail["q1"]["correct"], "B")
        self.assertEqual(detail["q2"]["earned"], 0.0)
        # Missing answer: recorded as blank, scores nothing.
        self.assertEqual(detail["q3"]["given"], "")
        self.assertEqual(detail["q3"]["earned"], 0.0)
        self.assertEqual(detail["q3"]["marks"], 5.0)

    def test_invalid_letter_scores_zero(self):
        score, _max, detail = mark_mcq(
            self.questions, {"q1": "Z", "q2": "maybe", "q3": None},
        )
        self.assertEqual(score, 0.0)
        self.assertEqual(detail["q1"]["given"], "")

    def test_answer_by_exact_option_text(self):
        score, _max, _detail = mark_mcq(
            self.questions, {"q1": "5", "q2": "3", "q3": "20"},
        )
        self.assertEqual(score, 10.0)

    def test_non_mcq_ignored_never_auto_marked(self):
        questions = self.questions + [
            mcq(id="s1", qtype="short", options=(),
                answer_key="Five.", marks=10.0),
            mcq(id="e1", qtype="essay", options=(),
                answer_key="Notes.", marks=10.0),
        ]
        score, max_score, detail = mark_mcq(
            questions, {"q1": "B", "s1": "Five.", "e1": "anything"},
        )
        self.assertEqual(max_score, 10.0)
        self.assertEqual(score, 2.0)
        self.assertNotIn("s1", detail)
        self.assertNotIn("e1", detail)

    def test_index_keys_when_id_is_none_and_no_answers(self):
        questions = [mcq(answer_key="B"), mcq(answer_key="A")]
        score, max_score, detail = mark_mcq(questions, {0: "B"})
        self.assertEqual((score, max_score), (2.0, 4.0))
        self.assertEqual(set(detail), {0, 1})
        score, max_score, _detail = mark_mcq(questions, None)
        self.assertEqual((score, max_score), (0.0, 4.0))


class PaperRenderingTests(unittest.TestCase):
    def setUp(self):
        self.paper = assemble_paper(
            [
                mcq(id=1),
                mcq(
                    id=2, qtype="short", options=(),
                    text="Explain halving in your own words.",
                    answer_key="SECRET-MODEL-ANSWER",
                    explanation="SECRET-EXPLANATION",
                ),
            ],
            [("Fractions", "easy", 2)],
            seed=0, subject="Mathematics",
        )
        self.branding = {"name": "Synthetic School",
                         "motto": "Learn well"}

    def test_paper_html_has_questions_but_no_answers(self):
        html = render_question_paper_html(
            self.paper, title="Fractions Test", branding=self.branding,
            instructions="Answer all questions.",
        )
        self.assertIn("Synthetic School", html)
        self.assertIn("What is one half of 10?", html)
        self.assertIn("Explain halving in your own words.", html)
        for option in ("3", "5", "10", "20"):
            self.assertIn(f"<li>{option}</li>", html)
        self.assertIn("Answer all questions.", html)
        self.assertNotIn("Answer:", html)
        self.assertNotIn("SECRET-MODEL-ANSWER", html)
        self.assertNotIn("SECRET-EXPLANATION", html)
        self.assertNotIn("Half of 10 is 5.", html)
        self.assertNotIn("STAFF ONLY", html)

    def test_scheme_html_has_answers_and_staff_only(self):
        html = render_marking_scheme_html(
            self.paper, title="Fractions Test", branding=self.branding,
        )
        self.assertIn("STAFF ONLY", html)
        self.assertIn("Marking Scheme", html)
        self.assertIn("Answer: B. 5", html)
        self.assertIn("Answer: SECRET-MODEL-ANSWER", html)
        self.assertIn("SECRET-EXPLANATION", html)
        self.assertIn("Half of 10 is 5.", html)

    def test_paper_pdf_has_questions_but_no_answers(self):
        pdf = render_question_paper_pdf(
            self.paper, title="Fractions Test", branding=self.branding,
        )
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"What is one half of 10?", pdf)
        self.assertIn(b"B. 5", pdf)  # the option itself, unmarked
        self.assertNotIn(b"Answer:", pdf)
        self.assertNotIn(b"SECRET-MODEL-ANSWER", pdf)
        self.assertNotIn(b"SECRET-EXPLANATION", pdf)
        self.assertNotIn(b"STAFF ONLY", pdf)
        self.assertEqual(pdf, render_question_paper_pdf(
            self.paper, title="Fractions Test", branding=self.branding,
        ))

    def test_scheme_pdf_has_answers_and_staff_only(self):
        pdf = render_marking_scheme_pdf(
            self.paper, title="Fractions Test", branding=self.branding,
        )
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"STAFF ONLY", pdf)
        self.assertIn(b"Answer: B. 5", pdf)
        self.assertIn(b"SECRET-MODEL-ANSWER", pdf)
        self.assertIn(b"SECRET-EXPLANATION", pdf)

    def test_html_escaping_of_question_text(self):
        paper = assemble_paper(
            [mcq(id=1, text="<script>alert(1)</script> & <b>bold</b>?",
                 options=("<5", "5 & 6"), answer_key="B",
                 explanation="<i>secret</i>")],
            [("Fractions", "easy", 1)], seed=0,
        )
        html = render_question_paper_html(paper)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", html)
        self.assertIn("&amp;", html)
        self.assertNotIn("<script>alert", html)
        scheme = render_marking_scheme_html(paper)
        self.assertIn("&lt;i&gt;secret&lt;/i&gt;", scheme)
        self.assertNotIn("<i>secret</i>", scheme)


class GsmSeptetTests(unittest.TestCase):
    def test_basic_characters_cost_one(self):
        self.assertEqual(gsm_septets(""), 0)
        self.assertEqual(gsm_septets("Hello, Ada! 123"), 15)
        self.assertEqual(gsm_septets("café £5"), 7)

    def test_extension_characters_cost_two(self):
        self.assertEqual(gsm_septets("€"), 2)
        self.assertEqual(gsm_septets("["), 2)
        self.assertEqual(gsm_septets("a€b[c]"), 9)
        self.assertEqual(gsm_septets("^{}\\[~]|€"), 18)

    def test_non_gsm_returns_none(self):
        self.assertIsNone(gsm_septets("₦500"))
        self.assertIsNone(gsm_septets("Ada 🙂"))
        self.assertIsNone(gsm_septets("Ọkafor"))


class SmsSegmentTests(unittest.TestCase):
    def test_gsm_boundaries(self):
        self.assertEqual(sms_segments("a" * 160), (1, "gsm"))
        self.assertEqual(sms_segments("a" * 161), (2, "gsm"))
        self.assertEqual(sms_segments("a" * 306), (2, "gsm"))
        self.assertEqual(sms_segments("a" * 307), (3, "gsm"))

    def test_gsm_extension_boundary(self):
        # 80 euro signs = 160 septets; one more spills over.
        self.assertEqual(sms_segments("€" * 80), (1, "gsm"))
        self.assertEqual(sms_segments("€" * 81), (2, "gsm"))

    def test_unicode_boundaries(self):
        self.assertEqual(sms_segments("₦" * 70), (1, "unicode"))
        self.assertEqual(sms_segments("₦" * 71), (2, "unicode"))
        self.assertEqual(sms_segments("₦" * 134), (2, "unicode"))
        self.assertEqual(sms_segments("₦" * 135), (3, "unicode"))


class FormatResultSmsTests(unittest.TestCase):
    def test_basic_message_fits_two_segments(self):
        sms = format_result_sms(
            "Ada Synthetic", 72.5, position=3, class_size=30,
            term="First Term", school_name="Synthetic School",
            verification_code="EA-TEST-123",
        )
        self.assertIsInstance(sms, SmsText)
        self.assertLessEqual(sms.segments, 2)
        self.assertEqual(sms.encoding, "gsm")
        self.assertEqual(sms.warnings, ())
        self.assertIn("Synthetic School:", sms.text)
        self.assertIn("Ada Synthetic", sms.text)
        self.assertIn("(First Term)", sms.text)
        self.assertIn("average 72.5%", sms.text)
        self.assertIn("position 3 of 30", sms.text)
        self.assertIn("Verify: EA-TEST-123", sms.text)

    def test_position_without_class_size(self):
        sms = format_result_sms("Ada Synthetic", 60, position=1)
        self.assertIn("position 1.", sms.text)
        self.assertIn("average 60.0%", sms.text)

    def test_position_dropped_when_tight_code_kept(self):
        name = "A" * 250
        sms = format_result_sms(
            name, 72.5, position=3, class_size=30, term="First Term",
            school_name="Synthetic School",
            verification_code="EA-TEST-123",
        )
        self.assertLessEqual(sms.segments, 2)
        self.assertNotIn("position", sms.text)
        self.assertNotIn("Synthetic School", sms.text)
        self.assertIn(name, sms.text)
        self.assertIn("Verify: EA-TEST-123", sms.text)

    def test_naira_and_curly_punctuation_transliterated_to_gsm(self):
        sms = format_result_sms(
            "Ada O’Synthetic", 80.0, school_name="₦ Academy",
            term="First – Term",
        )
        self.assertEqual(sms.encoding, "gsm")
        self.assertEqual(sms.warnings, ())
        self.assertIn("NGN Academy:", sms.text)
        self.assertIn("O'Synthetic", sms.text)
        self.assertNotIn("₦", sms.text)
        self.assertIsNotNone(gsm_septets(sms.text))

    def test_unicode_name_warns_and_uses_unicode(self):
        sms = format_result_sms("Chiamaka Ọkafor", 65.0)
        self.assertEqual(sms.encoding, "unicode")
        self.assertEqual(sms.segments, 1)
        self.assertTrue(
            any("non-GSM" in w for w in sms.warnings), sms.warnings,
        )
        self.assertIn("Ọkafor", sms.text)

    def test_truncation_warning(self):
        sms = format_result_sms("A" * 400, 50.0)
        self.assertLessEqual(sms.segments, 2)
        self.assertTrue(
            any("truncated" in w for w in sms.warnings), sms.warnings,
        )
        self.assertLessEqual(gsm_septets(sms.text), 306)

    def test_max_segments_one(self):
        sms = format_result_sms(
            "Ada Synthetic", 72.5, position=3, class_size=30,
            term="First Term", school_name="Synthetic School",
            verification_code="EA-TEST-123", max_segments=1,
        )
        self.assertEqual(sms.segments, 1)
        self.assertIn("Verify: EA-TEST-123", sms.text)
        long_sms = format_result_sms(
            "B" * 200, 50.0, position=3, class_size=30,
            max_segments=1,
        )
        self.assertEqual(long_sms.segments, 1)
        self.assertTrue(
            any("truncated" in w for w in long_sms.warnings),
            long_sms.warnings,
        )

    def test_max_segments_must_be_at_least_one(self):
        with self.assertRaises(ValueError):
            format_result_sms("Ada Synthetic", 50.0, max_segments=0)


class ResultSmsCsvTests(unittest.TestCase):
    def test_header_blank_phone_and_warnings_column(self):
        rows = [
            {
                "student_id": "SYN-001", "name": "Ada Synthetic",
                "sms": format_result_sms(
                    "Ada Synthetic", 72.5, position=3, class_size=30,
                    verification_code="EA-TEST-123",
                ),
            },
            {
                "student_id": "SYN-002", "name": "Chiamaka Ọkafor",
                "sms": format_result_sms("Chiamaka Ọkafor", 65.0),
            },
        ]
        parsed = list(csv.reader(io.StringIO(result_sms_csv(rows))))
        self.assertEqual(parsed[0], [
            "student_id", "name", "phone", "message", "segments",
            "encoding", "warnings",
        ])
        self.assertEqual(parsed[1][0], "SYN-001")
        # Phone is always blank: the school fills it from its records.
        self.assertEqual(parsed[1][2], "")
        self.assertEqual(parsed[2][2], "")
        self.assertIn("average 72.5%", parsed[1][3])
        self.assertEqual(parsed[1][5], "gsm")
        self.assertEqual(parsed[1][6], "")
        self.assertEqual(parsed[2][5], "unicode")
        self.assertIn("non-GSM", parsed[2][6])

    def test_escaping_and_plain_text_rows(self):
        exported = result_sms_csv([
            {"student_id": "SYN-003", "name": "=Ada, Synthetic",
             "text": "=formula, with comma"},
        ])
        parsed = list(csv.reader(io.StringIO(exported)))
        self.assertEqual(parsed[1][1], "'=Ada, Synthetic")
        self.assertEqual(parsed[1][3], "'=formula, with comma")
        self.assertEqual(parsed[1][2], "")
        self.assertEqual(parsed[1][4], "1")
        self.assertEqual(parsed[1][5], "gsm")

    def test_empty_rows_header_only(self):
        parsed = list(csv.reader(io.StringIO(result_sms_csv([]))))
        self.assertEqual(len(parsed), 1)


class PublicSurfaceTests(unittest.TestCase):
    def test_new_names_exported_from_package(self):
        for name in (
            "QUESTION_TYPES", "QUESTION_DIFFICULTIES", "BankQuestion",
            "Paper", "PaperSection", "InsufficientQuestionsError",
            "validate_question", "normalise_answer_key",
            "parse_questions_csv", "export_questions_csv",
            "assemble_paper", "mark_mcq",
            "render_question_paper_html", "render_question_paper_pdf",
            "render_marking_scheme_html", "render_marking_scheme_pdf",
            "SmsText", "gsm_septets", "sms_segments",
            "format_result_sms", "result_sms_csv",
        ):
            self.assertIn(name, eduassess.__all__, msg=name)
            self.assertTrue(hasattr(eduassess, name), msg=name)


if __name__ == "__main__":
    unittest.main()
