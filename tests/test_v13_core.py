"""v1.3 core: awards, grade/weight simulator, certificates.

Synthetic data only -- every student below is invented for testing
and labelled SYN-*. Covers tie handling at cutoffs, exclusions
(missing terms, non-positive improvement, excused/unmarked days),
simulator distribution and pass-rate math plus validation, and
certificate HTML escaping/branding/code and PDF output.
"""
import unittest

from eduassess import (
    AssessmentWeights, AttendanceRecord, Award, SimulationResult,
    StudentAverage, SubjectAwardEntry, most_improved, overall_top,
    perfect_attendance, render_certificate_html, render_certificate_pdf,
    simulate_grade_boundaries, simulate_weights, subject_best,
)
from eduassess.awards import AWARD_KINDS
from eduassess.branding import SchoolBranding
from eduassess.gradebook import StudentResult
from eduassess.models import EXAMPLE_BANDS, GradeBand, GradingConfig

# Synthetic averages: SYN-002 and SYN-003 tie; SYN-004/SYN-005 tie lower.
AVERAGES = {
    "SYN-001": 92.0,
    "SYN-002": 88.5,
    "SYN-003": 88.5,
    "SYN-004": 80.0,
    "SYN-005": 80.0,
    "SYN-006": 61.25,
}


class OverallTopTests(unittest.TestCase):
    def test_top_n_without_cutoff_tie(self):
        awards = overall_top(AVERAGES, 1)
        self.assertEqual([a.student_id for a in awards], ["SYN-001"])
        self.assertEqual(awards[0].rank, 1)
        self.assertEqual(awards[0].value, 92.0)
        self.assertEqual(awards[0].kind, "overall_top")
        self.assertEqual(awards[0].label, "Overall Top 1")
        self.assertIn("of 6 student(s)", awards[0].criteria)

    def test_tie_at_cutoff_includes_everyone_tied(self):
        # Cutoff position 2 has value 88.5; SYN-003 ties there.
        awards = overall_top(AVERAGES, 2)
        self.assertEqual(
            [a.student_id for a in awards],
            ["SYN-001", "SYN-002", "SYN-003"],
        )
        self.assertEqual([a.rank for a in awards], [1, 2, 2])

    def test_tie_above_cutoff_shares_rank_and_skips_next(self):
        awards = overall_top(AVERAGES, 4)
        self.assertEqual(
            [a.student_id for a in awards],
            ["SYN-001", "SYN-002", "SYN-003", "SYN-004", "SYN-005"],
        )
        self.assertEqual([a.rank for a in awards], [1, 2, 2, 4, 4])

    def test_order_is_average_desc_then_student_id(self):
        shuffled = dict(reversed(list(AVERAGES.items())))
        awards = overall_top(shuffled, 6)
        self.assertEqual(
            [a.student_id for a in awards],
            ["SYN-001", "SYN-002", "SYN-003",
             "SYN-004", "SYN-005", "SYN-006"],
        )

    def test_n_larger_than_class_returns_everyone(self):
        self.assertEqual(len(overall_top(AVERAGES, 99)), 6)

    def test_empty_input(self):
        self.assertEqual(overall_top({}, 3), [])
        self.assertEqual(overall_top([], 3), [])

    def test_accepts_dataclass_dict_tuple_and_result_shapes(self):
        self.assertEqual(
            overall_top([StudentAverage("SYN-001", 92.0)], 1)[0].student_id,
            "SYN-001",
        )
        self.assertEqual(
            overall_top([{"student_id": "SYN-001", "average": 92.0}], 1)
            [0].value, 92.0,
        )
        self.assertEqual(
            overall_top([("SYN-001", 92.0)], 1)[0].value, 92.0,
        )
        result = StudentResult("SYN-001", "Synthetic Student", "JSS 2",
                               (), 92.0)
        self.assertEqual(overall_top([result], 1)[0].student_id, "SYN-001")

    def test_none_average_is_missing_not_zero(self):
        awards = overall_top({"SYN-001": None, "SYN-002": 50.0}, 2)
        self.assertEqual([a.student_id for a in awards], ["SYN-002"])
        self.assertIn("of 1 student(s)", awards[0].criteria)

    def test_invalid_inputs_raise(self):
        for bad_n in (0, -1, 2.5, True, "3"):
            with self.assertRaises(ValueError):
                overall_top(AVERAGES, bad_n)
        with self.assertRaises(ValueError):  # duplicate id
            overall_top([("SYN-001", 90.0), ("SYN-001", 80.0)], 1)
        with self.assertRaises(ValueError):  # average out of range
            overall_top({"SYN-001": 100.01}, 1)
        with self.assertRaises(ValueError):  # bool is not a score
            overall_top({"SYN-001": True}, 1)
        with self.assertRaises(ValueError):  # NaN
            overall_top({"SYN-001": float("nan")}, 1)
        with self.assertRaises(TypeError):
            overall_top(None, 1)


class SubjectBestTests(unittest.TestCase):
    def test_best_per_subject_with_ties(self):
        result = subject_best({
            "Mathematics": [("SYN-001", 95.0), ("SYN-002", 95.0),
                            ("SYN-003", 70.0)],
            "English": [("SYN-002", 81.0), ("SYN-001", 79.0)],
        })
        self.assertEqual(sorted(result), ["English", "Mathematics"])
        maths = result["Mathematics"]
        self.assertEqual([a.student_id for a in maths],
                         ["SYN-001", "SYN-002"])
        self.assertTrue(all(a.rank == 1 for a in maths))
        self.assertTrue(all(a.subject == "Mathematics" for a in maths))
        self.assertEqual(maths[0].label, "Best in Mathematics")
        self.assertIn("among 3 recorded score(s)", maths[0].criteria)
        self.assertEqual([a.student_id for a in result["English"]],
                         ["SYN-002"])

    def test_flat_entry_shapes(self):
        result = subject_best([
            SubjectAwardEntry("SYN-001", "Mathematics", 95.0),
            {"student_id": "SYN-002", "subject": "Mathematics",
             "total": 90.0},
            ("SYN-003", "English", 88.0),
        ])
        self.assertEqual(result["Mathematics"][0].student_id, "SYN-001")
        self.assertEqual(result["English"][0].value, 88.0)

    def test_empty_inputs(self):
        self.assertEqual(subject_best({}), {})
        self.assertEqual(subject_best([]), {})
        self.assertEqual(subject_best({"Mathematics": []}),
                         {"Mathematics": []})

    def test_invalid_inputs_raise(self):
        with self.assertRaises(ValueError):  # duplicate in subject
            subject_best({"Mathematics": [("SYN-001", 90.0),
                                          ("SYN-001", 91.0)]})
        with self.assertRaises(ValueError):  # score out of range
            subject_best({"Mathematics": [("SYN-001", -1.0)]})
        with self.assertRaises(ValueError):  # blank subject
            subject_best({"  ": [("SYN-001", 90.0)]})
        with self.assertRaises(TypeError):
            subject_best(None)


class MostImprovedTests(unittest.TestCase):
    PREVIOUS = {"SYN-001": 60.0, "SYN-002": 70.0, "SYN-003": 55.0,
                "SYN-004": 80.0, "SYN-005": 50.0, "SYN-006": 65.0}
    CURRENT = {"SYN-001": 75.0, "SYN-002": 70.0, "SYN-003": 70.0,
               "SYN-004": 78.0, "SYN-006": 80.0, "SYN-007": 99.0}
    # Deltas: SYN-001 +15, SYN-003 +15, SYN-006 +15, SYN-002 0,
    # SYN-004 -2; SYN-005 missing current, SYN-007 missing previous.

    def test_only_positive_improvement_and_both_terms_required(self):
        awards = most_improved(self.PREVIOUS, self.CURRENT, 10)
        self.assertEqual([a.student_id for a in awards],
                         ["SYN-001", "SYN-003", "SYN-006"])
        self.assertTrue(all(a.value == 15.0 for a in awards))
        self.assertTrue(all(a.rank == 1 for a in awards))
        self.assertIn("among 5 student(s)", awards[0].criteria)
        self.assertIn("60.00 to 75.00", awards[0].criteria)

    def test_tie_at_cutoff_included(self):
        awards = most_improved(
            {"SYN-001": 50.0, "SYN-002": 50.0, "SYN-003": 50.0},
            {"SYN-001": 70.0, "SYN-002": 60.0, "SYN-003": 60.0},
            2,
        )
        self.assertEqual([a.student_id for a in awards],
                         ["SYN-001", "SYN-002", "SYN-003"])
        self.assertEqual([a.rank for a in awards], [1, 2, 2])
        self.assertEqual([a.value for a in awards], [20.0, 10.0, 10.0])

    def test_none_average_excluded(self):
        awards = most_improved(
            {"SYN-001": None, "SYN-002": 50.0},
            {"SYN-001": 90.0, "SYN-002": 55.0},
            3,
        )
        self.assertEqual([a.student_id for a in awards], ["SYN-002"])

    def test_empty_and_no_improvement(self):
        self.assertEqual(most_improved({}, {}, 3), [])
        self.assertEqual(
            most_improved({"SYN-001": 80.0}, {"SYN-001": 80.0}, 3), [])
        self.assertEqual(
            most_improved({"SYN-001": 80.0}, {"SYN-001": 79.99}, 3), [])

    def test_invalid_n_raises(self):
        with self.assertRaises(ValueError):
            most_improved(self.PREVIOUS, self.CURRENT, 0)


class PerfectAttendanceTests(unittest.TestCase):
    def test_perfect_with_late_flagged_not_broken(self):
        awards = perfect_attendance([
            AttendanceRecord("SYN-001", present=58, late=2),
            {"student_id": "SYN-002", "present": 60},
        ])
        self.assertEqual([a.student_id for a in awards],
                         ["SYN-001", "SYN-002"])
        late_award = awards[0]
        self.assertEqual(late_award.value, 100.0)
        self.assertEqual(late_award.rank, 1)
        self.assertIn("2 late arrival(s)", late_award.note)
        self.assertIn("all 60 of 60", late_award.criteria)
        self.assertEqual(awards[1].note, "")

    def test_absent_or_excused_breaks_perfect(self):
        awards = perfect_attendance([
            {"student_id": "SYN-001", "present": 59, "absent": 1},
            {"student_id": "SYN-002", "present": 59, "excused": 1},
            {"student_id": "SYN-003", "present": 60},
        ])
        self.assertEqual([a.student_id for a in awards], ["SYN-003"])

    def test_zero_total_and_unmarked_days_excluded(self):
        awards = perfect_attendance([
            {"student_id": "SYN-001"},  # no days recorded
            {"student_id": "SYN-002", "present": 58, "total_days": 60},
            {"student_id": "SYN-003", "present": 60, "total_days": 60},
        ])
        self.assertEqual([a.student_id for a in awards], ["SYN-003"])

    def test_daily_statuses(self):
        awards = perfect_attendance([
            {"student_id": "SYN-001",
             "statuses": ["present", "Late", "P", "present"]},
            {"student_id": "SYN-002",
             "daily_statuses": ["present", "absent"]},
            {"student_id": "SYN-003", "statuses": []},
        ])
        self.assertEqual([a.student_id for a in awards], ["SYN-001"])
        self.assertIn("all 4 of 4", awards[0].criteria)

    def test_alias_keys_and_order(self):
        awards = perfect_attendance([
            {"student_id": "SYN-002", "days_present": 60,
             "days_absent": 0, "total_days": 60},
            {"student_id": "SYN-001", "days_present": 60,
             "days_absent": 0, "total_days": 60},
        ])
        self.assertEqual([a.student_id for a in awards],
                         ["SYN-001", "SYN-002"])

    def test_empty_input(self):
        self.assertEqual(perfect_attendance([]), [])

    def test_invalid_inputs_raise(self):
        with self.assertRaises(ValueError):  # unknown status
            perfect_attendance([{"student_id": "SYN-001",
                                 "statuses": ["present", "sick"]}])
        with self.assertRaises(ValueError):  # counts and statuses
            perfect_attendance([{"student_id": "SYN-001", "present": 3,
                                 "statuses": ["present"]}])
        with self.assertRaises(ValueError):  # negative count
            perfect_attendance([{"student_id": "SYN-001", "present": -1}])
        with self.assertRaises(ValueError):  # total below recorded
            perfect_attendance([{"student_id": "SYN-001", "present": 61,
                                 "total": 60}])
        with self.assertRaises(ValueError):  # duplicate student
            perfect_attendance([
                {"student_id": "SYN-001", "present": 60},
                {"student_id": "SYN-001", "present": 60},
            ])
        with self.assertRaises(TypeError):
            perfect_attendance(None)


class AwardDataclassTests(unittest.TestCase):
    def test_to_dict_round_trip_fields(self):
        award = overall_top(AVERAGES, 1)[0]
        data = award.to_dict()
        self.assertEqual(data["kind"], "overall_top")
        self.assertEqual(Award(**data), award)
        self.assertIn(data["kind"], AWARD_KINDS)

    def test_invalid_award_raises(self):
        with self.assertRaises(ValueError):
            Award("unknown", "SYN-001", "Label", 90.0, 1, "Criteria.")
        with self.assertRaises(ValueError):
            Award("overall_top", "SYN-001", "Label", 90.0, 0, "Criteria.")
        with self.assertRaises(ValueError):
            Award("overall_top", " ", "Label", 90.0, 1, "Criteria.")


# Synthetic totals graded under EXAMPLE_BANDS:
# A: 92, 85, 70 | B: 65, 60 | C: 55 | D: 47 | E: 42 | F: 39, 10
TOTALS = [92.0, 85.0, 70.0, 65.0, 60.0, 55.0, 47.0, 42.0, 39.0, 10.0]
# Proposed: A from 75, B from 65, C from 55, D from 45, E from 35.
PROPOSED_BANDS = (
    GradeBand("A", 75, 100), GradeBand("B", 65, 74.99),
    GradeBand("C", 55, 64.99), GradeBand("D", 45, 54.99),
    GradeBand("E", 35, 44.99), GradeBand("F", 0, 34.99),
)


class SimulateBoundariesTests(unittest.TestCase):
    def test_distribution_and_pass_rate_math(self):
        result = simulate_grade_boundaries(
            TOTALS, EXAMPLE_BANDS, PROPOSED_BANDS)
        self.assertIsInstance(result, SimulationResult)
        self.assertEqual(result.total_students, 10)
        self.assertEqual(
            result.current_distribution,
            {"A": 3, "B": 2, "C": 1, "D": 1, "E": 1, "F": 2},
        )
        # Proposed: A 92,85 | B 70,65 | C 60,55 | D 47 | E 42,39 | F 10
        self.assertEqual(
            result.proposed_distribution,
            {"A": 2, "B": 2, "C": 2, "D": 1, "E": 2, "F": 1},
        )
        # Pass = not lowest band (F): current 8/10, proposed 9/10.
        self.assertEqual(result.current_pass_count, 8)
        self.assertEqual(result.proposed_pass_count, 9)
        self.assertEqual(result.current_pass_rate, 80.0)
        self.assertEqual(result.proposed_pass_rate, 90.0)
        self.assertEqual(result.pass_rate_delta, 10.0)
        # Changed labels: 70 A->B, 60 B->C, 39 F->E.
        self.assertEqual(result.changed_count, 3)
        self.assertEqual(result.current_mean, result.proposed_mean)
        self.assertEqual(result.current_totals, tuple(TOTALS))
        self.assertIsNone(result.pass_mark)

    def test_explicit_pass_mark_overrides_lowest_band_rule(self):
        result = simulate_grade_boundaries(
            TOTALS, EXAMPLE_BANDS, PROPOSED_BANDS, pass_mark=50.0)
        # Totals >= 50: 92, 85, 70, 65, 60, 55 on both sides.
        self.assertEqual(result.current_pass_count, 6)
        self.assertEqual(result.proposed_pass_count, 6)
        self.assertEqual(result.pass_rate_delta, 0.0)
        self.assertEqual(result.pass_mark, 50.0)

    def test_identical_bands_change_nothing(self):
        result = simulate_grade_boundaries(TOTALS, EXAMPLE_BANDS,
                                           EXAMPLE_BANDS)
        self.assertEqual(result.changed_count, 0)
        self.assertEqual(result.pass_rate_delta, 0.0)
        self.assertEqual(result.current_distribution,
                         result.proposed_distribution)

    def test_empty_totals(self):
        result = simulate_grade_boundaries([], EXAMPLE_BANDS,
                                           PROPOSED_BANDS)
        self.assertEqual(result.total_students, 0)
        self.assertEqual(result.current_pass_rate, 0.0)
        self.assertEqual(result.proposed_pass_rate, 0.0)
        self.assertEqual(sum(result.current_distribution.values()), 0)
        self.assertEqual(set(result.current_distribution),
                         {"A", "B", "C", "D", "E", "F"})

    def test_band_input_shapes_and_order_independence(self):
        as_dicts = [{"label": b.label, "minimum": b.minimum,
                     "maximum": b.maximum}
                    for b in reversed(EXAMPLE_BANDS)]
        as_tuples = [(b.label, b.minimum, b.maximum)
                     for b in PROPOSED_BANDS]
        result = simulate_grade_boundaries(TOTALS, as_dicts, as_tuples)
        self.assertEqual(list(result.current_distribution),
                         ["A", "B", "C", "D", "E", "F"])
        self.assertEqual(result.current_distribution["A"], 3)

    def test_validation_errors(self):
        overlapping = (GradeBand("A", 70, 100), GradeBand("B", 60, 75))
        with self.assertRaises(ValueError):
            simulate_grade_boundaries(TOTALS, overlapping, EXAMPLE_BANDS)
        with self.assertRaises(ValueError):  # duplicate labels
            simulate_grade_boundaries(
                TOTALS,
                (GradeBand("A", 70, 100), GradeBand("A", 0, 69.99)),
                EXAMPLE_BANDS)
        with self.assertRaises(ValueError):  # fewer than two bands
            simulate_grade_boundaries(
                TOTALS, (GradeBand("A", 0, 100),), EXAMPLE_BANDS)
        with self.assertRaises(ValueError):  # total in a gap
            simulate_grade_boundaries(
                [65.0],
                (GradeBand("A", 70, 100), GradeBand("F", 0, 59.99)),
                EXAMPLE_BANDS)
        with self.assertRaises(ValueError):  # total out of range
            simulate_grade_boundaries([101.0], EXAMPLE_BANDS,
                                      EXAMPLE_BANDS)
        with self.assertRaises(ValueError):  # pass_mark out of range
            simulate_grade_boundaries(TOTALS, EXAMPLE_BANDS,
                                      EXAMPLE_BANDS, pass_mark=101.0)
        with self.assertRaises(TypeError):
            simulate_grade_boundaries(None, EXAMPLE_BANDS, EXAMPLE_BANDS)

    def test_to_dict(self):
        data = simulate_grade_boundaries(
            TOTALS, EXAMPLE_BANDS, PROPOSED_BANDS).to_dict()
        self.assertEqual(data["total_students"], 10)
        self.assertEqual(data["current_totals"], TOTALS)


class SimulateWeightsTests(unittest.TestCase):
    # Synthetic percentages: CA strong / exam weak and vice versa.
    CA = [100.0, 0.0, 50.0]
    EXAM = [0.0, 100.0, 50.0]

    def test_weight_shift_recomputes_totals(self):
        result = simulate_weights(
            self.CA, self.EXAM, (40.0, 60.0), (60.0, 40.0),
            EXAMPLE_BANDS)
        self.assertEqual(result.current_totals, (40.0, 60.0, 50.0))
        self.assertEqual(result.proposed_totals, (60.0, 40.0, 50.0))
        self.assertEqual(result.current_distribution["E"], 1)   # 40
        self.assertEqual(result.current_distribution["B"], 1)   # 60
        self.assertEqual(result.current_distribution["C"], 1)   # 50
        self.assertEqual(result.proposed_distribution["B"], 1)
        self.assertEqual(result.proposed_distribution["E"], 1)
        self.assertEqual(result.changed_count, 2)
        # Nobody in F either side: pass rate unchanged.
        self.assertEqual(result.current_pass_rate, 100.0)
        self.assertEqual(result.pass_rate_delta, 0.0)
        self.assertEqual(result.current_mean, 50.0)

    def test_raw_marks_with_maximums(self):
        # CA 32/40 = 80%, exam 30/60 = 50%: 40/60 weights -> 62.
        result = simulate_weights(
            [32.0], [30.0], {"ca_weight": 40, "exam_weight": 60},
            AssessmentWeights(50.0, 50.0), EXAMPLE_BANDS,
            ca_max=40.0, exam_max=60.0)
        self.assertEqual(result.current_totals, (62.0,))
        self.assertEqual(result.proposed_totals, (65.0,))

    def test_grading_config_as_weights(self):
        result = simulate_weights(
            self.CA, self.EXAM, GradingConfig(40.0, 60.0),
            GradingConfig(60.0, 40.0), EXAMPLE_BANDS)
        self.assertEqual(result.current_totals, (40.0, 60.0, 50.0))

    def test_pass_mark_with_weights(self):
        result = simulate_weights(
            self.CA, self.EXAM, (40.0, 60.0), (100.0, 0.0),
            EXAMPLE_BANDS, pass_mark=50.0)
        # Current totals 40/60/50 -> 2 pass; proposed 100/0/50 -> 2.
        self.assertEqual(result.current_pass_count, 2)
        self.assertEqual(result.proposed_pass_count, 2)
        self.assertEqual(result.proposed_totals, (100.0, 0.0, 50.0))

    def test_empty_scores(self):
        result = simulate_weights([], [], (40.0, 60.0), (60.0, 40.0),
                                  EXAMPLE_BANDS)
        self.assertEqual(result.total_students, 0)
        self.assertEqual(result.current_pass_rate, 0.0)

    def test_validation_errors(self):
        with self.assertRaises(ValueError):  # weights do not sum to 100
            simulate_weights(self.CA, self.EXAM, (40.0, 50.0),
                             (60.0, 40.0), EXAMPLE_BANDS)
        with self.assertRaises(ValueError):  # negative weight
            AssessmentWeights(-10.0, 110.0)
        with self.assertRaises(ValueError):  # length mismatch
            simulate_weights([50.0], [50.0, 60.0], (40.0, 60.0),
                             (60.0, 40.0), EXAMPLE_BANDS)
        with self.assertRaises(ValueError):  # score above maximum
            simulate_weights([41.0], [30.0], (40.0, 60.0),
                             (60.0, 40.0), EXAMPLE_BANDS, ca_max=40.0)
        with self.assertRaises(ValueError):  # non-positive maximum
            simulate_weights(self.CA, self.EXAM, (40.0, 60.0),
                             (60.0, 40.0), EXAMPLE_BANDS, ca_max=0)
        with self.assertRaises(TypeError):  # nonsense weights
            simulate_weights(self.CA, self.EXAM, "40/60",
                             (60.0, 40.0), EXAMPLE_BANDS)


def sample_award(**overrides):
    fields = {
        "kind": "overall_top", "student_id": "SYN-001",
        "label": "Overall Top 3", "value": 92.0, "rank": 1,
        "criteria": "Ranked 1 of 6 student(s) by term average (92.00).",
    }
    fields.update(overrides)
    return Award(**fields)


class CertificateHtmlTests(unittest.TestCase):
    def test_basic_certificate(self):
        page = render_certificate_html(
            sample_award(), "Synthetic Student",
            school_name="Synthetic School", term="Term 1",
            session="2026/2027", verification_code="EA-AAAA-BBBB-CCCC")
        self.assertIn("Certificate of Achievement", page)
        self.assertIn("Synthetic Student", page)
        self.assertIn("Overall Top 3", page)
        self.assertIn("Ranked 1 of 6", page)
        self.assertIn("Synthetic School", page)
        self.assertIn("Term 1 · 2026/2027", page)
        self.assertIn("Verification code: EA-AAAA-BBBB-CCCC", page)
        self.assertIn("@page{size:A4 landscape", page)
        self.assertIn("@media print", page)

    def test_everything_is_escaped(self):
        page = render_certificate_html(
            sample_award(label="<script>alert(1)</script>",
                         criteria="5 < 6 & \"quoted\""),
            "<b>Synthetic</b> & Co",
            school_name="<School>",
            term="<Term>", verification_code="<code>")
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("&lt;b&gt;Synthetic&lt;/b&gt; &amp; Co", page)
        self.assertIn("5 &lt; 6 &amp;", page)
        self.assertIn("&lt;code&gt;", page)

    def test_branding_header_colour_and_logo(self):
        branding = SchoolBranding(
            name="Synthetic Academy", motto="Learn <well>",
            address="1 Synthetic Way", primary_colour="#123456",
            logo_url="https://example.invalid/logo.png")
        page = render_certificate_html(
            sample_award(), "Synthetic Student", branding=branding,
            school_name="Ignored Name")
        self.assertIn("Synthetic Academy", page)
        self.assertNotIn("Ignored Name", page)
        self.assertIn("#123456", page)
        self.assertIn("Learn &lt;well&gt;", page)
        self.assertIn("1 Synthetic Way", page)
        self.assertIn("https://example.invalid/logo.png", page)

    def test_branding_dict_accepted(self):
        page = render_certificate_html(
            sample_award(), "Synthetic Student",
            branding={"name": "Dict School", "primary_colour": "#abcdef"})
        self.assertIn("Dict School", page)
        self.assertIn("#abcdef", page)

    def test_optional_parts_omitted_cleanly(self):
        page = render_certificate_html(sample_award(), "Synthetic Student")
        self.assertNotIn("Verification code:", page)
        self.assertNotIn("Term", page)
        page = render_certificate_html(
            sample_award(), "Synthetic Student", verification_code=False)
        self.assertNotIn("Verification code:", page)
        page = render_certificate_html(
            sample_award(), "Synthetic Student", verification_code="  ")
        self.assertNotIn("Verification code:", page)

    def test_note_and_date_printed(self):
        award = perfect_attendance([
            {"student_id": "SYN-001", "present": 58, "late": 2}])[0]
        page = render_certificate_html(
            award, "Synthetic Student", date_text="17 December 2026")
        self.assertIn("Perfect Attendance", page)
        self.assertIn("2 late arrival(s)", page)
        self.assertIn("17 December 2026", page)

    def test_award_dict_accepted_and_bad_inputs_raise(self):
        page = render_certificate_html(
            sample_award().to_dict(), "Synthetic Student")
        self.assertIn("Overall Top 3", page)
        with self.assertRaises(ValueError):
            render_certificate_html(sample_award(), "  ")
        with self.assertRaises(TypeError):
            render_certificate_html("not an award", "Synthetic Student")
        with self.assertRaises(TypeError):
            render_certificate_html(sample_award(), "Synthetic Student",
                                    verification_code=True)


class CertificatePdfTests(unittest.TestCase):
    def test_pdf_bytes_contain_certificate_text(self):
        pdf = render_certificate_pdf(
            sample_award(), "Synthetic Student",
            school_name="Synthetic School", term="Term 1",
            session="2026/2027", verification_code="EA-AAAA-BBBB-CCCC")
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn(b"Certificate of Achievement", pdf)
        self.assertIn(b"Synthetic Student", pdf)
        self.assertIn(b"Overall Top 3", pdf)
        self.assertIn(b"Ranked 1 of 6", pdf)
        self.assertIn(b"Synthetic School", pdf)
        self.assertIn(b"EA-AAAA-BBBB-CCCC", pdf)
        self.assertIn(b"Term 1 - 2026/2027", pdf)

    def test_pdf_is_deterministic(self):
        args = (sample_award(), "Synthetic Student")
        self.assertEqual(render_certificate_pdf(*args),
                         render_certificate_pdf(*args))

    def test_pdf_branding_and_omitted_code(self):
        branding = SchoolBranding(name="Synthetic Academy",
                                  motto="Learn well",
                                  logo_url="https://example.invalid/l.png")
        pdf = render_certificate_pdf(sample_award(), "Synthetic Student",
                                     branding=branding)
        self.assertIn(b"Synthetic Academy", pdf)
        self.assertIn(b"Learn well", pdf)
        self.assertNotIn(b"example.invalid", pdf)  # logo never fetched
        self.assertNotIn(b"Verification code:", pdf)

    def test_pdf_latin1_safe(self):
        # Characters outside latin-1 become '?' instead of raising.
        pdf = render_certificate_pdf(
            sample_award(), "Synthetic ₦ Student 🎓",
            school_name="École Synthétique")
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn("École Synthétique".encode("latin-1"), pdf)
        self.assertIn(b"Synthetic ? Student ?", pdf)

    def test_pdf_escapes_parentheses(self):
        pdf = render_certificate_pdf(
            sample_award(label="Best (Overall) \\ Top"),
            "Synthetic Student")
        self.assertIn(br"Best \(Overall\) \\ Top", pdf)


if __name__ == "__main__":
    unittest.main()
