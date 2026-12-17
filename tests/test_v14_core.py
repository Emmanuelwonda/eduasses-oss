"""v1.4 core: comment-quality analytics (plus source-level view checks).

Synthetic comment texts only; no student names anywhere -- the core
API does not accept or return identifiers, and one test proves a
record carrying a name-like extra key does not leak it into the
result. Live Django view tests need Django installed (not available
in every environment), so the Django layer is covered here by
source-level assertions, the pattern of ``test_v13_django``; the
coordinator's Django suite should smoke-test the wired
``comment-analytics/`` page live.
"""
import pathlib
import unittest

import eduassess
import eduassess_django
from eduassess import edit_similarity, summarise_comment_quality
from eduassess.comment_analytics import SMALL_SAMPLE_THRESHOLD

ROOT = pathlib.Path(__file__).resolve().parent.parent


def record(source="ai", status="approved", draft="Good work.",
           final="Good work.", **extra):
    row = {
        "source": source,
        "status": status,
        "draft_text": draft,
        "final_text": final,
    }
    row.update(extra)
    return row


class EditSimilarityTests(unittest.TestCase):
    def test_identical_is_one(self):
        self.assertEqual(edit_similarity("Good work.", "Good work."), 1.0)

    def test_both_empty_is_one(self):
        self.assertEqual(edit_similarity("", ""), 1.0)
        self.assertEqual(edit_similarity(None, None), 1.0)
        self.assertEqual(edit_similarity("   ", "\n\t"), 1.0)
        self.assertEqual(edit_similarity(None, "  "), 1.0)

    def test_one_empty_is_zero(self):
        self.assertEqual(edit_similarity("", "Good work."), 0.0)
        self.assertEqual(edit_similarity("Good work.", ""), 0.0)
        self.assertEqual(edit_similarity(None, "Good work."), 0.0)
        self.assertEqual(edit_similarity("Good work.", None), 0.0)

    def test_whitespace_is_normalised(self):
        # Re-wrapping / extra spaces / tabs are not edits.
        self.assertEqual(
            edit_similarity("Good   work\nthis\tterm.",
                            "  Good work this term.  "),
            1.0,
        )

    def test_case_and_punctuation_count(self):
        self.assertLess(edit_similarity("good work", "Good work"), 1.0)
        self.assertLess(edit_similarity("Good work", "Good work!"), 1.0)

    def test_partial_edit_between_zero_and_one(self):
        value = edit_similarity(
            "Good work this term.", "Good work this term, well done."
        )
        self.assertGreater(value, 0.0)
        self.assertLess(value, 1.0)

    def test_no_common_text_is_low(self):
        self.assertLess(edit_similarity("aaaa bbbb", "xxxx yyyy"), 0.5)

    def test_symmetric(self):
        self.assertAlmostEqual(
            edit_similarity("Good work.", "Great work, well done."),
            edit_similarity("Great work, well done.", "Good work."),
        )

    def test_non_string_raises_type_error(self):
        with self.assertRaises(TypeError):
            edit_similarity(42, "Good work.")
        with self.assertRaises(TypeError):
            edit_similarity("Good work.", ["Good work."])


class SummariseEmptyTests(unittest.TestCase):
    def test_empty_input(self):
        summary = summarise_comment_quality([])
        self.assertEqual(set(summary), {"overall", "by_source"})
        # ai/template buckets always present; no "other" when unused.
        self.assertEqual(set(summary["by_source"]), {"ai", "template"})
        for bucket in [summary["overall"],
                       summary["by_source"]["ai"],
                       summary["by_source"]["template"]]:
            self.assertEqual(bucket["total"], 0)
            self.assertEqual(bucket["pending"], 0)
            self.assertEqual(bucket["decided"], 0)
            self.assertEqual(bucket["rate_denominator"], 0)
            # No data is None, never an invented 0%.
            self.assertIsNone(bucket["approval_rate"])
            self.assertIsNone(bucket["edit_rate"])
            self.assertIsNone(bucket["reject_rate"])
            self.assertIsNone(bucket["median_similarity"])
            self.assertEqual(bucket["similarity_n"], 0)
            self.assertTrue(bucket["small_sample"])
            self.assertEqual(
                bucket["small_sample_threshold"], SMALL_SAMPLE_THRESHOLD
            )

    def test_pending_only_has_no_rates(self):
        summary = summarise_comment_quality(
            [record(status="pending", final=""),
             record(source="template", status="pending", final="")]
        )
        overall = summary["overall"]
        self.assertEqual(overall["total"], 2)
        self.assertEqual(overall["pending"], 2)
        self.assertEqual(overall["decided"], 0)
        self.assertIsNone(overall["approval_rate"])
        self.assertIsNone(overall["median_similarity"])
        self.assertEqual(overall["similarity_n"], 0)


class SummariseRatesTests(unittest.TestCase):
    def setUp(self):
        # ai: 2 approved, 1 edited, 1 rejected, 1 pending (decided=4)
        # template: 1 approved (decided=1)
        self.records = [
            record(status="approved"),
            record(status="approved"),
            record(status="edited", final="Good work, well done."),
            record(status="rejected", final=""),
            record(status="pending", final=""),
            record(source="template", status="approved",
                   draft="Steady progress.", final="Steady progress."),
        ]
        self.summary = summarise_comment_quality(self.records)

    def test_counts_and_denominators(self):
        ai = self.summary["by_source"]["ai"]
        self.assertEqual(
            (ai["total"], ai["pending"], ai["approved"],
             ai["edited"], ai["rejected"], ai["decided"],
             ai["rate_denominator"]),
            (5, 1, 2, 1, 1, 4, 4),
        )
        overall = self.summary["overall"]
        self.assertEqual(
            (overall["total"], overall["pending"], overall["approved"],
             overall["edited"], overall["rejected"], overall["decided"]),
            (6, 1, 3, 1, 1, 5),
        )

    def test_rates_are_fractions_of_decided_not_total(self):
        ai = self.summary["by_source"]["ai"]
        self.assertEqual(ai["approval_rate"], 0.5)   # 2/4, not 2/5
        self.assertEqual(ai["edit_rate"], 0.25)
        self.assertEqual(ai["reject_rate"], 0.25)
        self.assertAlmostEqual(
            ai["approval_rate"] + ai["edit_rate"] + ai["reject_rate"], 1.0
        )
        template = self.summary["by_source"]["template"]
        self.assertEqual(template["approval_rate"], 1.0)
        self.assertEqual(template["edit_rate"], 0.0)
        self.assertEqual(template["reject_rate"], 0.0)

    def test_overall_is_not_bucket_average(self):
        # Overall approval 3/5 = 0.6; averaging bucket rates would
        # give (0.5 + 1.0) / 2 = 0.75.
        self.assertEqual(self.summary["overall"]["approval_rate"], 0.6)

    def test_median_similarity_and_n(self):
        ai = self.summary["by_source"]["ai"]
        # approved x2 at 1.0, edited below 1.0; rejected/pending out.
        self.assertEqual(ai["similarity_n"], 3)
        self.assertEqual(ai["median_similarity"], 1.0)
        overall = self.summary["overall"]
        self.assertEqual(overall["similarity_n"], 4)
        self.assertEqual(overall["median_similarity"], 1.0)

    def test_small_sample_flag(self):
        self.assertTrue(self.summary["by_source"]["ai"]["small_sample"])
        self.assertTrue(self.summary["overall"]["small_sample"])


class SummariseMedianTests(unittest.TestCase):
    def test_median_even_count_averages_middle_two(self):
        records = [
            record(status="approved", draft="aaaa", final="aaaa"),  # 1.0
            record(status="edited", draft="aaaa", final="aaab"),
            record(status="edited", draft="aaaa", final="aabb"),
            record(status="edited", draft="aaaa", final="bbbb"),
        ]
        bucket = summarise_comment_quality(records)["overall"]
        sims = sorted(
            edit_similarity(r["draft_text"], r["final_text"])
            for r in records
        )
        self.assertEqual(bucket["similarity_n"], 4)
        self.assertAlmostEqual(
            bucket["median_similarity"], (sims[1] + sims[2]) / 2
        )

    def test_blank_final_text_excluded_from_median(self):
        records = [
            record(status="approved", final=""),
            record(status="edited", final="   "),
            record(status="approved", draft="Good work.",
                   final="Good work."),
        ]
        bucket = summarise_comment_quality(records)["overall"]
        self.assertEqual(bucket["decided"], 3)
        self.assertEqual(bucket["similarity_n"], 1)
        self.assertEqual(bucket["median_similarity"], 1.0)

    def test_empty_draft_with_final_counts_as_zero_similarity(self):
        records = [record(status="edited", draft="", final="Good work.")]
        bucket = summarise_comment_quality(records)["overall"]
        self.assertEqual(bucket["similarity_n"], 1)
        self.assertEqual(bucket["median_similarity"], 0.0)

    def test_rejected_never_enters_median(self):
        records = [
            record(status="rejected", draft="Good work.",
                   final="Good work."),
        ]
        bucket = summarise_comment_quality(records)["overall"]
        self.assertEqual(bucket["similarity_n"], 0)
        self.assertIsNone(bucket["median_similarity"])
        self.assertEqual(bucket["reject_rate"], 1.0)


class SummariseSourceTests(unittest.TestCase):
    def test_unknown_source_bucketed_as_other(self):
        records = [
            record(source="human", status="approved"),
            record(source="", status="rejected", final=""),
            record(source=None, status="pending", final=""),
            {"status": "approved", "draft_text": "Good work.",
             "final_text": "Good work."},  # source missing entirely
            record(source="ai", status="approved"),
        ]
        summary = summarise_comment_quality(records)
        self.assertEqual(
            set(summary["by_source"]), {"ai", "template", "other"}
        )
        other = summary["by_source"]["other"]
        self.assertEqual(other["total"], 4)
        self.assertEqual(other["decided"], 3)
        # Unknown sources never inflate the ai/template rows.
        self.assertEqual(summary["by_source"]["ai"]["total"], 1)
        self.assertEqual(summary["by_source"]["template"]["total"], 0)
        self.assertEqual(summary["overall"]["total"], 5)

    def test_source_case_and_whitespace_normalised(self):
        records = [
            record(source=" AI ", status="approved"),
            record(source="Template", status="approved"),
        ]
        summary = summarise_comment_quality(records)
        self.assertEqual(set(summary["by_source"]), {"ai", "template"})
        self.assertEqual(summary["by_source"]["ai"]["total"], 1)
        self.assertEqual(summary["by_source"]["template"]["total"], 1)

    def test_by_source_order_ai_template_other(self):
        records = [record(source="???"), record(source="template"),
                   record(source="ai")]
        summary = summarise_comment_quality(records)
        self.assertEqual(
            list(summary["by_source"]), ["ai", "template", "other"]
        )

    def test_small_sample_boundary(self):
        nine = [record(status="approved") for _ in range(9)]
        ten = [record(status="approved") for _ in range(10)]
        self.assertTrue(
            summarise_comment_quality(nine)["overall"]["small_sample"]
        )
        bucket = summarise_comment_quality(ten)["overall"]
        self.assertFalse(bucket["small_sample"])
        self.assertEqual(bucket["decided"], 10)
        self.assertEqual(bucket["approval_rate"], 1.0)

    def test_accepts_any_iterable(self):
        summary = summarise_comment_quality(iter([record()]))
        self.assertEqual(summary["overall"]["total"], 1)

    def test_extra_keys_ignored_and_never_returned(self):
        # A name-like extra key must not leak into the result.
        records = [record(student_name="SYNTHETIC-NAME-XYZ")]
        summary = summarise_comment_quality(records)
        self.assertNotIn("SYNTHETIC-NAME-XYZ", repr(summary))
        self.assertNotIn("student_name", repr(summary))


class SummariseValidationTests(unittest.TestCase):
    def test_unknown_status_raises(self):
        with self.assertRaises(ValueError):
            summarise_comment_quality([record(status="maybe")])

    def test_missing_status_raises(self):
        with self.assertRaises(ValueError):
            summarise_comment_quality(
                [{"source": "ai", "draft_text": "x", "final_text": "x"}]
            )

    def test_non_mapping_record_raises(self):
        with self.assertRaises(TypeError):
            summarise_comment_quality([("ai", "approved")])

    def test_missing_text_keys_treated_as_empty(self):
        summary = summarise_comment_quality(
            [{"source": "ai", "status": "approved"}]
        )
        bucket = summary["overall"]
        self.assertEqual(bucket["approved"], 1)
        self.assertEqual(bucket["similarity_n"], 0)
        self.assertIsNone(bucket["median_similarity"])


class VersionAndExportTests(unittest.TestCase):
    def test_version_1_4_0(self):
        self.assertEqual(eduassess.__version__, "1.7.0")
        self.assertEqual(eduassess_django.__version__, "1.7.0")

    def test_exports_in_all(self):
        self.assertIn("edit_similarity", eduassess.__all__)
        self.assertIn("summarise_comment_quality", eduassess.__all__)
        self.assertIs(eduassess.edit_similarity, edit_similarity)
        self.assertIs(
            eduassess.summarise_comment_quality, summarise_comment_quality
        )


class DjangoSourceWiringTests(unittest.TestCase):
    """Source-level checks; live view tests need Django installed."""

    def read(self, *parts):
        return ROOT.joinpath(*parts).read_text(encoding="utf-8")

    def test_view_is_staff_only_and_reads_no_student_names(self):
        source = self.read(
            "eduassess_django", "comment_analytics_views.py"
        )
        self.assertIn("from .views import staff_required", source)
        self.assertIn("@staff_required", source)
        self.assertIn("def comment_quality_page", source)
        self.assertIn("summarise_comment_quality", source)
        # Source split: template only for provider == "template"
        # (mock therefore counts under "ai", as the page states).
        self.assertIn('provider == "template"', source)
        self.assertIn('"suggestion_text"', source)
        self.assertIn('"approved_text"', source)
        # Aggregates only: no student join/name access in the view.
        self.assertNotIn("student__", source)
        self.assertNotIn(".student", source)
        self.assertNotIn("full_name", source)

    def test_template_extends_base_and_shows_denominators(self):
        template = self.read(
            "eduassess_django", "templates", "eduassess_django",
            "comment_analytics.html",
        )
        self.assertIn(
            '{% extends "eduassess_django/base.html" %}', template
        )
        self.assertIn("small sample", template.lower())
        self.assertIn("mock", template.lower())
        self.assertIn("not AI quality", template)
        self.assertIn("No student names", template)
        self.assertIn("rate_denominator", template)


if __name__ == "__main__":
    unittest.main()
