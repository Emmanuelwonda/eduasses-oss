"""v1.6 core: exam timetable clashes/rendering and student ID cards.

Synthetic data only (invented names, classes and venues for tests);
nothing here describes a real school or student.
"""
import datetime
import re
import unittest
from types import SimpleNamespace

from eduassess.branding import SchoolBranding
from eduassess.id_cards import (
    IdCard, id_card_code, render_id_card_sheet_html, render_id_cards_pdf,
)
from eduassess.timetable import (
    ExamSlotInfo, TimetableClash, detect_clashes, render_timetable_html,
    render_timetable_pdf, slot_end_time,
)

DAY = datetime.date(2026, 12, 21)


def slot(**overrides):
    defaults = dict(
        class_name="JSS 2", subject="Mathematics", exam_date=DAY,
        start_time="09:00", duration_minutes=60,
    )
    defaults.update(overrides)
    return ExamSlotInfo(**defaults)


class ExamSlotInfoTests(unittest.TestCase):
    def test_defaults_and_normalisation(self):
        exam = slot(start_time="9:05", class_name="  JSS 2 ",
                    subject=" Mathematics ", venue=" Hall A ")
        self.assertIsNone(exam.id)
        self.assertEqual(exam.venue, "Hall A")
        self.assertEqual(exam.invigilator, "")
        self.assertEqual(exam.start_time, "09:05")
        self.assertEqual(exam.class_name, "JSS 2")
        self.assertEqual(exam.subject, "Mathematics")
        self.assertEqual(exam.exam_date, DAY)

    def test_iso_string_date_normalised(self):
        exam = slot(exam_date="2026-12-21")
        self.assertEqual(exam.exam_date, DAY)
        self.assertIsInstance(exam.exam_date, datetime.date)

    def test_id_any_hashable(self):
        self.assertEqual(slot(id=42).id, 42)
        self.assertEqual(slot(id=("term", 1)).id, ("term", 1))
        with self.assertRaises(ValueError):
            slot(id=["unhashable"])

    def test_validation_errors(self):
        for overrides in (
            {"duration_minutes": 0},
            {"duration_minutes": -30},
            {"duration_minutes": True},
            {"duration_minutes": 1.5},
            {"start_time": "25:00"},
            {"start_time": "09:60"},
            {"start_time": "nine"},
            {"start_time": ""},
            {"start_time": None},
            {"class_name": ""},
            {"class_name": "   "},
            {"subject": ""},
            {"subject": None},
            {"exam_date": "21/12/2026"},
            {"exam_date": "2026-13-01"},
            {"exam_date": None},
        ):
            with self.assertRaises(ValueError, msg=str(overrides)):
                slot(**overrides)

    def test_frozen(self):
        with self.assertRaises(Exception):
            slot().subject = "English"


class SlotEndTimeTests(unittest.TestCase):
    def test_end_time(self):
        self.assertEqual(slot_end_time(slot()), "10:00")
        self.assertEqual(
            slot_end_time(slot(start_time="09:45", duration_minutes=90)),
            "11:15",
        )

    def test_end_time_past_midnight_does_not_wrap(self):
        late = slot(start_time="23:30", duration_minutes=60)
        self.assertEqual(slot_end_time(late), "24:30")


class DetectClashesTests(unittest.TestCase):
    def test_class_clash_overlapping(self):
        clashes = detect_clashes([
            slot(id=1),
            slot(id=2, subject="English", start_time="09:30"),
        ])
        self.assertEqual(len(clashes), 1)
        clash = clashes[0]
        self.assertIsInstance(clash, TimetableClash)
        self.assertEqual(clash.kind, "class")
        self.assertEqual((clash.first_id, clash.second_id), (1, 2))
        self.assertIn("Mathematics", clash.message)
        self.assertIn("English", clash.message)
        self.assertIn("09:00", clash.message)
        self.assertIn("09:30", clash.message)
        self.assertIn("2026-12-21", clash.message)

    def test_touching_end_to_start_is_not_a_clash(self):
        # 09:00-10:00 then 10:00-11:00, same class/venue/invigilator.
        clashes = detect_clashes([
            slot(id=1, venue="Hall A", invigilator="Ms Synthetic"),
            slot(id=2, subject="English", start_time="10:00",
                 venue="Hall A", invigilator="Ms Synthetic"),
        ])
        self.assertEqual(clashes, [])

    def test_one_minute_overlap_clashes(self):
        clashes = detect_clashes([
            slot(id=1),
            slot(id=2, subject="English", start_time="09:59"),
        ])
        self.assertEqual([c.kind for c in clashes], ["class"])

    def test_different_dates_never_clash(self):
        clashes = detect_clashes([
            slot(id=1, venue="Hall A", invigilator="Ms Synthetic"),
            slot(id=2, exam_date=datetime.date(2026, 12, 22),
                 venue="Hall A", invigilator="Ms Synthetic"),
        ])
        self.assertEqual(clashes, [])

    def test_venue_and_invigilator_clashes_across_classes(self):
        clashes = detect_clashes([
            slot(id=1, venue="Hall A", invigilator="Ms Synthetic"),
            slot(id=2, class_name="SS 1", subject="Physics",
                 start_time="09:15", venue="hall a",
                 invigilator="MS SYNTHETIC"),
        ])
        self.assertEqual([c.kind for c in clashes],
                         ["venue", "invigilator"])
        self.assertIn("Hall A", clashes[0].message)
        self.assertIn("Ms Synthetic", clashes[1].message)

    def test_empty_venue_and_invigilator_never_clash(self):
        clashes = detect_clashes([
            slot(id=1, venue="", invigilator=""),
            slot(id=2, class_name="SS 1", subject="Physics",
                 start_time="09:15", venue="  ", invigilator=""),
        ])
        self.assertEqual(clashes, [])

    def test_multi_kind_pair_reports_each_kind_in_order(self):
        clashes = detect_clashes([
            slot(id=1, venue="Hall A", invigilator="Ms Synthetic"),
            slot(id=2, class_name="jss 2", subject="English",
                 start_time="09:30", venue="Hall A",
                 invigilator="Ms Synthetic"),
        ])
        self.assertEqual([c.kind for c in clashes],
                         ["class", "venue", "invigilator"])
        self.assertTrue(all(
            (c.first_id, c.second_id) == (1, 2) for c in clashes
        ))

    def test_deterministic_pair_order_and_no_self_clash(self):
        slots = [
            slot(id="a"),
            slot(id="b", subject="English", start_time="09:30"),
            slot(id="c", subject="Biology", start_time="09:45"),
        ]
        clashes = detect_clashes(slots)
        self.assertEqual(
            [(c.first_id, c.second_id) for c in clashes],
            [("a", "b"), ("a", "c"), ("b", "c")],
        )
        self.assertEqual(detect_clashes(slots), clashes)
        self.assertEqual(detect_clashes([slot(id=1)]), [])
        self.assertEqual(detect_clashes([]), [])

    def test_clash_kind_validation(self):
        with self.assertRaises(ValueError):
            TimetableClash("room", 1, 2, "message")


class TimetableHtmlTests(unittest.TestCase):
    SLOTS = [
        slot(id=2, subject="English", start_time="11:00",
             duration_minutes=90, venue="Hall B",
             invigilator="Mr Synthetic"),
        slot(id=1, subject="Mathematics", start_time="09:00",
             venue="Hall A", invigilator="Ms Synthetic"),
        slot(id=3, subject="Biology",
             exam_date=datetime.date(2026, 12, 22), start_time="08:00"),
    ]

    def test_sorted_table_with_all_columns(self):
        page = render_timetable_html(self.SLOTS, class_name="JSS 2")
        for heading in ("Date", "Subject", "Start", "End", "Duration",
                        "Venue", "Invigilator"):
            self.assertIn(f">{heading}</th>", page)
        self.assertLess(page.index("Mathematics"), page.index("English"))
        self.assertLess(page.index("English"), page.index("Biology"))
        self.assertIn("2026-12-21", page)
        self.assertIn("09:00", page)
        self.assertIn("10:00", page)      # Mathematics end
        self.assertIn("12:30", page)      # English 11:00 + 90 min
        self.assertIn("90 min", page)
        self.assertIn("Hall A", page)
        self.assertIn("Ms Synthetic", page)
        self.assertIn("JSS 2", page)
        self.assertIn("@media print", page)
        self.assertIn("@page", page)

    def test_branding_school_branding_dict_and_namespace(self):
        for branding in (
            SchoolBranding(name="Synthetic School", motto="Learn well",
                           primary_colour="#14532d"),
            {"name": "Synthetic School", "motto": "Learn well",
             "primary_colour": "#14532D"},
            SimpleNamespace(name="Synthetic School", motto="Learn well",
                            primary_colour="#14532d"),
        ):
            page = render_timetable_html(
                self.SLOTS, class_name="JSS 2", branding=branding)
            self.assertIn("Synthetic School", page)
            self.assertIn("Learn well", page)
            self.assertIn("#14532d", page)

    def test_invalid_branding_colour_cannot_break_css(self):
        page = render_timetable_html(
            self.SLOTS,
            branding={"name": "Synthetic School",
                      "primary_colour": "red}</style><script>"},
        )
        self.assertNotIn("<script>", page)
        self.assertIn("#1a5276", page)  # default colour fallback

    def test_escaping(self):
        page = render_timetable_html(
            [slot(subject="<script>alert(1)</script>",
                  venue="<b>Hall</b>", invigilator="A & B")],
            class_name="<script>JSS</script>",
            branding={"name": "<script>School</script>",
                      "motto": "<em>motto</em>"},
        )
        self.assertNotIn("<script>alert", page)
        self.assertNotIn("<script>School", page)
        self.assertNotIn("<script>JSS", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("A &amp; B", page)

    def test_empty_state(self):
        page = render_timetable_html([], class_name="JSS 2")
        self.assertIn("No exams scheduled.", page)
        self.assertNotIn("<table>", page)


class TimetablePdfTests(unittest.TestCase):
    def test_pdf_magic_and_content(self):
        pdf = render_timetable_pdf(
            TimetableHtmlTests.SLOTS, class_name="JSS 2",
            branding=SchoolBranding(name="Synthetic School",
                                    motto="Learn well"),
        )
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"Synthetic School", pdf)
        self.assertIn(b"Mathematics", pdf)
        self.assertIn(b"Hall A", pdf)
        # Deterministic: identical input, identical bytes.
        self.assertEqual(pdf, render_timetable_pdf(
            TimetableHtmlTests.SLOTS, class_name="JSS 2",
            branding=SchoolBranding(name="Synthetic School",
                                    motto="Learn well"),
        ))

    def test_empty_pdf(self):
        pdf = render_timetable_pdf([])
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"No exams scheduled.", pdf)


class IdCardCodeTests(unittest.TestCase):
    def test_format(self):
        code = id_card_code("SYN-001", "JSS 2")
        self.assertRegex(code, r"^EA-ID-[0-9A-Z]{6}$")
        # No easily misread symbols.
        self.assertFalse(set(code[6:]) & set("ILOU"))

    def test_deterministic_across_calls(self):
        self.assertEqual(id_card_code("SYN-001", "JSS 2"),
                         id_card_code("SYN-001", "JSS 2"))
        self.assertEqual(id_card_code("SYN-001"), id_card_code("SYN-001"))

    def test_different_ids_different_codes(self):
        codes = {id_card_code(f"SYN-{n:03d}", "JSS 2") for n in range(50)}
        self.assertEqual(len(codes), 50)

    def test_class_name_binds_but_case_and_spacing_do_not(self):
        self.assertEqual(id_card_code("SYN-001", "JSS 2"),
                         id_card_code("SYN-001", "jss  2"))
        self.assertNotEqual(id_card_code("SYN-001", "JSS 2"),
                            id_card_code("SYN-001", "SS 1"))
        self.assertNotEqual(id_card_code("SYN-001", "JSS 2"),
                            id_card_code("SYN-001"))

    def test_student_id_stripped_but_case_sensitive(self):
        self.assertEqual(id_card_code(" SYN-001 "), id_card_code("SYN-001"))
        self.assertNotEqual(id_card_code("SYN-001"),
                            id_card_code("syn-001"))

    def test_empty_student_id_rejected(self):
        for bad in ("", "   ", None):
            with self.assertRaises(ValueError):
                id_card_code(bad)


class IdCardTests(unittest.TestCase):
    CARDS = [
        IdCard("Ada Synthetic", "JSS 2", "SYN-001"),
        IdCard("Bola Synthetic", "JSS 2", "SYN-002", code="EA-ID-CUSTOM"),
    ]

    def test_printed_code_computed_or_explicit(self):
        self.assertEqual(self.CARDS[0].printed_code,
                         id_card_code("SYN-001", "JSS 2"))
        self.assertEqual(self.CARDS[1].printed_code, "EA-ID-CUSTOM")

    def test_fields_normalised(self):
        card = IdCard("  Ada   Synthetic ", " JSS 2 ", " SYN-001 ")
        self.assertEqual(card.name, "Ada Synthetic")
        self.assertEqual(card.class_name, "JSS 2")
        self.assertEqual(card.student_id, "SYN-001")

    def test_sheet_html(self):
        page = render_id_card_sheet_html(
            self.CARDS,
            branding=SchoolBranding(name="Synthetic School",
                                    motto="Learn well",
                                    primary_colour="#14532d"),
        )
        self.assertIn("Synthetic School", page)
        self.assertIn("Learn well", page)
        self.assertIn("#14532d", page)
        self.assertIn("Ada Synthetic", page)
        self.assertIn("Class: JSS 2", page)
        self.assertIn("Student ID: SYN-001", page)
        self.assertIn(id_card_code("SYN-001", "JSS 2"), page)
        self.assertIn("EA-ID-CUSTOM", page)
        # Photo placeholder box, and no image/upload of any kind.
        self.assertEqual(page.count(">Photo</div>"), 2)
        self.assertNotIn("<img", page)
        self.assertNotIn("src=", page)
        self.assertIn("@media print", page)
        self.assertIn("break-inside:avoid", page)

    def test_sheet_html_without_branding_and_dict_branding(self):
        page = render_id_card_sheet_html(self.CARDS)
        self.assertIn("Student ID Card", page)
        page = render_id_card_sheet_html(
            self.CARDS, branding={"name": "Synthetic School",
                                  "primary_colour": "#7d1a1a"})
        self.assertIn("Synthetic School", page)
        self.assertIn("#7d1a1a", page)

    def test_sheet_html_escaping_and_bad_colour(self):
        page = render_id_card_sheet_html(
            [IdCard("<script>Ada</script>", "<b>JSS</b>", "SYN-<1>")],
            branding={"name": "<script>School</script>",
                      "primary_colour": "red}</style><script>"},
        )
        self.assertNotIn("<script>Ada", page)
        self.assertNotIn("<script>School", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("#1a5276", page)

    def test_empty_sheet(self):
        page = render_id_card_sheet_html([])
        self.assertIn("No ID cards to print.", page)
        self.assertNotIn('class="id-card"', page)

    def test_pdf(self):
        pdf = render_id_cards_pdf(
            self.CARDS,
            branding=SchoolBranding(name="Synthetic School"),
        )
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"Synthetic School", pdf)
        self.assertIn(b"Ada Synthetic", pdf)
        self.assertIn(b"Student ID: SYN-001", pdf)
        self.assertIn(id_card_code("SYN-001", "JSS 2").encode(), pdf)
        self.assertIn(b"EA-ID-CUSTOM", pdf)
        self.assertEqual(pdf, render_id_cards_pdf(
            self.CARDS,
            branding=SchoolBranding(name="Synthetic School"),
        ))

    def test_empty_pdf(self):
        pdf = render_id_cards_pdf([])
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"No ID cards to print.", pdf)


if __name__ == "__main__":
    unittest.main()
