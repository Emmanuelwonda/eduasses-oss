"""v0.6 core: access helpers (tokens, pagination, search, templates, SVG).

Framework-free and offline: every token below is a fake test string,
clearly labelled, and no network or real credential is involved.
"""
import hashlib
import re
import unittest
from datetime import datetime, timedelta, timezone

from eduassess.access import (
    generate_token, hash_token, is_token_valid, paginate,
    render_notification_template, search_filter, svg_bar_chart,
    token_expiry, tokens_match,
)
from eduassess.models import Student

NOW = datetime(2026, 12, 17, 12, 0, tzinfo=timezone.utc)
FAKE_RAW = "fake-test-token-not-real-0001"


class HashTokenTests(unittest.TestCase):
    def test_hash_is_sha256_hex_and_not_raw(self):
        digest = hash_token(FAKE_RAW)
        self.assertEqual(
            digest, hashlib.sha256(FAKE_RAW.encode("utf-8")).hexdigest())
        self.assertNotEqual(digest, FAKE_RAW)
        self.assertNotIn(FAKE_RAW, digest)
        self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_hash_is_deterministic_and_sensitive(self):
        self.assertEqual(hash_token(FAKE_RAW), hash_token(FAKE_RAW))
        self.assertNotEqual(hash_token(FAKE_RAW),
                            hash_token(FAKE_RAW + "x"))
        # Whitespace is part of the token, never trimmed away.
        self.assertNotEqual(hash_token(FAKE_RAW), hash_token(FAKE_RAW + " "))

    def test_hash_rejects_empty_and_non_string(self):
        with self.assertRaises(ValueError):
            hash_token("")
        with self.assertRaises(TypeError):
            hash_token(None)
        with self.assertRaises(TypeError):
            hash_token(b"fake-bytes-token")


class GenerateTokenTests(unittest.TestCase):
    def test_token_shape_and_entropy_length(self):
        token = generate_token()
        # 32 random bytes urlsafe-encoded is 43 characters.
        self.assertGreaterEqual(len(token), 43)
        self.assertRegex(token, r"^[A-Za-z0-9_-]+$")

    def test_prefixes(self):
        for prefix in ("gdl_", "eak_"):
            token = generate_token(prefix)
            self.assertTrue(token.startswith(prefix), token)
            self.assertGreaterEqual(len(token), len(prefix) + 43)
            self.assertRegex(token, r"^[A-Za-z0-9_-]+$")

    def test_tokens_are_unique(self):
        tokens = {generate_token("eak_") for _ in range(200)}
        self.assertEqual(len(tokens), 200)

    def test_bad_prefix_rejected(self):
        for bad in ("has space_", "slash/", "dot.", "emoji-\U0001f600"):
            with self.assertRaises(ValueError, msg=bad):
                generate_token(bad)
        with self.assertRaises(TypeError):
            generate_token(None)

    def test_generated_token_hash_round_trip(self):
        token = generate_token("gdl_")
        self.assertTrue(tokens_match(token, hash_token(token)))


class TokenExpiryTests(unittest.TestCase):
    def test_expiry_arithmetic(self):
        self.assertEqual(token_expiry(NOW, 1), NOW + timedelta(days=1))
        self.assertEqual(token_expiry(NOW, 30), NOW + timedelta(days=30))
        self.assertEqual(token_expiry(NOW, 365), NOW + timedelta(days=365))
        self.assertEqual(token_expiry(NOW, 7).tzinfo, timezone.utc)

    def test_days_bounds_validated(self):
        for bad in (0, -1, 366, 10_000):
            with self.assertRaises(ValueError, msg=str(bad)):
                token_expiry(NOW, bad)
        for bad in (1.5, "30", None, True):
            with self.assertRaises(ValueError, msg=repr(bad)):
                token_expiry(NOW, bad)

    def test_naive_now_rejected(self):
        with self.assertRaises(ValueError):
            token_expiry(datetime(2026, 12, 17, 12, 0), 30)
        with self.assertRaises(TypeError):
            token_expiry("2026-12-17", 30)


class IsTokenValidTests(unittest.TestCase):
    def test_valid_before_expiry(self):
        expires = token_expiry(NOW, 30)
        self.assertTrue(is_token_valid(expires, None, NOW))
        self.assertTrue(is_token_valid(
            expires, None, expires - timedelta(seconds=1)))

    def test_expiry_boundary_is_invalid(self):
        expires = token_expiry(NOW, 30)
        self.assertFalse(is_token_valid(expires, None, expires))
        self.assertFalse(is_token_valid(
            expires, None, expires + timedelta(seconds=1)))

    def test_revoked_is_invalid_even_before_expiry(self):
        expires = token_expiry(NOW, 30)
        self.assertFalse(is_token_valid(expires, NOW, NOW))
        self.assertFalse(is_token_valid(
            expires, NOW - timedelta(days=1), NOW))
        # A revoked_at stamped in the future (clock skew) still revokes.
        self.assertFalse(is_token_valid(
            expires, NOW + timedelta(hours=1), NOW))

    def test_no_expiry_means_no_expiry_but_revocation_still_applies(self):
        self.assertTrue(is_token_valid(None, None, NOW))
        self.assertTrue(is_token_valid(
            None, None, NOW + timedelta(days=3650)))
        self.assertFalse(is_token_valid(None, NOW, NOW))

    def test_naive_datetimes_raise(self):
        naive = datetime(2026, 12, 17, 12, 0)
        expires = token_expiry(NOW, 30)
        with self.assertRaises(ValueError):
            is_token_valid(naive, None, NOW)
        with self.assertRaises(ValueError):
            is_token_valid(expires, naive, NOW)
        with self.assertRaises(ValueError):
            is_token_valid(expires, None, naive)

    def test_other_timezones_compare_correctly(self):
        lagos = timezone(timedelta(hours=1))  # Africa/Lagos offset
        expires = datetime(2026, 12, 18, 13, 0, tzinfo=lagos)  # 12:00 UTC
        self.assertTrue(is_token_valid(
            expires, None, NOW + timedelta(hours=23)))
        self.assertFalse(is_token_valid(
            expires, None, NOW + timedelta(hours=24)))


class TokensMatchTests(unittest.TestCase):
    def test_match_and_mismatch(self):
        stored = hash_token(FAKE_RAW)
        self.assertTrue(tokens_match(FAKE_RAW, stored))
        self.assertFalse(tokens_match("fake-test-token-not-real-0002", stored))
        self.assertFalse(tokens_match(FAKE_RAW + " ", stored))
        self.assertFalse(tokens_match(FAKE_RAW.upper(), stored))

    def test_raw_token_is_not_its_own_hash(self):
        self.assertFalse(tokens_match(FAKE_RAW, FAKE_RAW))

    def test_malformed_input_is_false_not_an_error(self):
        stored = hash_token(FAKE_RAW)
        for raw, stored_hash in (("", stored), (FAKE_RAW, ""),
                                 (None, stored), (FAKE_RAW, None),
                                 (FAKE_RAW, "not-a-hash"),
                                 (FAKE_RAW, stored[:-2])):
            self.assertFalse(tokens_match(raw, stored_hash),
                             msg=repr((raw, stored_hash)))

    def test_stored_hash_case_and_whitespace_tolerated(self):
        stored = hash_token(FAKE_RAW)
        self.assertTrue(tokens_match(FAKE_RAW, stored.upper()))
        self.assertTrue(tokens_match(FAKE_RAW, f"  {stored}  "))


class PaginateTests(unittest.TestCase):
    def test_first_middle_and_last_pages(self):
        items = list(range(1, 26))  # 25 items
        page1 = paginate(items, page=1, per_page=10)
        self.assertEqual(page1["results"], list(range(1, 11)))
        self.assertEqual(
            (page1["page"], page1["per_page"], page1["total"],
             page1["total_pages"], page1["has_next"],
             page1["has_previous"]),
            (1, 10, 25, 3, True, False))
        page2 = paginate(items, page=2, per_page=10)
        self.assertEqual(page2["results"], list(range(11, 21)))
        self.assertTrue(page2["has_next"])
        self.assertTrue(page2["has_previous"])
        page3 = paginate(items, page=3, per_page=10)
        self.assertEqual(page3["results"], list(range(21, 26)))
        self.assertFalse(page3["has_next"])
        self.assertTrue(page3["has_previous"])

    def test_exact_multiple_has_no_phantom_page(self):
        page2 = paginate(list(range(20)), page=2, per_page=10)
        self.assertEqual(page2["total_pages"], 2)
        self.assertEqual(len(page2["results"]), 10)
        self.assertFalse(page2["has_next"])

    def test_out_of_range_page_empty_with_correct_metadata(self):
        page = paginate(list(range(25)), page=99, per_page=10)
        self.assertEqual(page["results"], [])
        self.assertEqual(
            (page["page"], page["total"], page["total_pages"],
             page["has_next"], page["has_previous"]),
            (99, 25, 3, False, True))

    def test_empty_collection(self):
        page = paginate([], page=1, per_page=10)
        self.assertEqual(page["results"], [])
        self.assertEqual(
            (page["total"], page["total_pages"], page["has_next"],
             page["has_previous"]),
            (0, 0, False, False))

    def test_clamping(self):
        items = list(range(250))
        self.assertEqual(paginate(items, page=0, per_page=10)["page"], 1)
        self.assertEqual(paginate(items, page=-5, per_page=10)["page"], 1)
        clamped_low = paginate(items, page=1, per_page=0)
        self.assertEqual(clamped_low["per_page"], 1)
        self.assertEqual(len(clamped_low["results"]), 1)
        clamped_high = paginate(items, page=1, per_page=500)
        self.assertEqual(clamped_high["per_page"], 100)
        self.assertEqual(len(clamped_high["results"]), 100)
        self.assertEqual(clamped_high["total_pages"], 3)

    def test_digit_strings_accepted_garbage_rejected(self):
        page = paginate(list(range(30)), page="2", per_page="10")
        self.assertEqual(page["results"], list(range(10, 20)))
        for kwargs in ({"page": "two"}, {"page": 1.5}, {"page": None},
                       {"per_page": "ten"}, {"per_page": 2.5},
                       {"page": True}):
            with self.assertRaises(ValueError, msg=repr(kwargs)):
                paginate([1, 2, 3], **kwargs)

    def test_defaults_and_input_not_mutated(self):
        items = list(range(50))
        page = paginate(items)
        self.assertEqual((page["page"], page["per_page"]), (1, 20))
        self.assertEqual(items, list(range(50)))
        page["results"].append(999)
        self.assertEqual(items, list(range(50)))

    def test_accepts_any_iterable(self):
        page = paginate((n * n for n in range(5)), page=2, per_page=2)
        self.assertEqual(page["results"], [4, 9])
        self.assertEqual(page["total"], 5)


class SearchFilterTests(unittest.TestCase):
    def setUp(self):
        self.dicts = [
            {"student_id": "STU-001", "full_name": "Adaeze Okafor",
             "class_name": "JSS 1A"},
            {"student_id": "STU-002", "name": "Bola Adeyemi",
             "class_name": "JSS 1B"},
            {"student_id": 3003, "full_name": "Chiamaka Eze",
             "class_name": "SSS 2A"},
            {"unrelated": "nothing searchable"},
        ]
        self.objects = [
            Student("STU-101", "Damilola Bakare", "JSS 3C"),
            Student("STU-102", "Ebele Nwosu", "SSS 1A"),
        ]

    def test_empty_query_returns_all(self):
        for query in ("", "   ", None):
            self.assertEqual(search_filter(self.dicts, query), self.dicts)
            self.assertEqual(search_filter(self.objects, query), self.objects)

    def test_search_by_each_field_case_insensitive(self):
        self.assertEqual(
            [r["student_id"] for r in search_filter(self.dicts, "stu-001")],
            ["STU-001"])
        self.assertEqual(
            [r["student_id"] for r in search_filter(self.dicts, "ADAEZE")],
            ["STU-001"])
        self.assertEqual(
            [r["student_id"] for r in search_filter(self.dicts, "adeyemi")],
            ["STU-002"])  # via the "name" field
        self.assertEqual(
            [r["student_id"] for r in search_filter(self.dicts, "jss 1")],
            ["STU-001", "STU-002"])  # via class_name, order preserved

    def test_numeric_id_and_object_records(self):
        self.assertEqual(
            [r["student_id"] for r in search_filter(self.dicts, "300")],
            [3003])
        self.assertEqual(
            [s.student_id for s in search_filter(self.objects, "ebele")],
            ["STU-102"])
        self.assertEqual(
            [s.student_id for s in search_filter(self.objects, "SSS")],
            ["STU-102"])

    def test_no_match_and_missing_fields(self):
        self.assertEqual(search_filter(self.dicts, "zzzz"), [])
        self.assertEqual(search_filter([], "ada"), [])
        # The record with no searchable fields never matches a real query.
        self.assertNotIn(self.dicts[3], search_filter(self.dicts, "nothing"))

    def test_query_whitespace_trimmed_and_input_not_mutated(self):
        original = list(self.dicts)
        self.assertEqual(
            [r["student_id"] for r in search_filter(self.dicts, "  okafor ")],
            ["STU-001"])
        self.assertEqual(self.dicts, original)


class NotificationTemplateTests(unittest.TestCase):
    ARGS = dict(student_name="Adaeze Okafor", term="First Term",
                session="2025/2026", school_name="Example School")

    def test_email_subject_and_body(self):
        subject, body = render_notification_template(
            "email", report_url="https://example.invalid/report/fake",
            **self.ARGS)
        self.assertIn("report is ready", subject)
        self.assertIn("Adaeze Okafor", subject)
        self.assertIn("Example School", subject)
        self.assertIn("report", body)
        self.assertIn("is ready", body)
        self.assertIn("First Term", body)
        self.assertIn("2025/2026", body)
        self.assertIn("https://example.invalid/report/fake", body)

    def test_email_without_url_omits_link_line(self):
        _subject, body = render_notification_template("email", **self.ARGS)
        self.assertNotIn("http", body)
        self.assertIn("is ready", body)

    def test_sms_and_whatsapp_are_short_with_no_subject(self):
        for channel in ("sms", "whatsapp"):
            subject, body = render_notification_template(
                channel,
                report_url="https://example.invalid/report/fake",
                **self.ARGS)
            self.assertEqual(subject, "", channel)
            self.assertIn("report is ready", body)
            self.assertIn("Adaeze Okafor", body)
            self.assertIn("https://example.invalid/report/fake", body)
            self.assertNotIn("\n", body)
            self.assertLess(len(body), 200)

    def test_sms_without_url(self):
        subject, body = render_notification_template("sms", **self.ARGS)
        self.assertEqual(subject, "")
        self.assertNotIn("http", body)
        self.assertTrue(body.endswith("report is ready."))

    def test_channel_case_insensitive_and_validated(self):
        subject, _body = render_notification_template("EMAIL", **self.ARGS)
        self.assertTrue(subject)
        subject, _body = render_notification_template(" WhatsApp ", **self.ARGS)
        self.assertEqual(subject, "")
        for bad in ("push", "", "e-mail", None, 42):
            with self.assertRaises(ValueError, msg=repr(bad)):
                render_notification_template(bad, **self.ARGS)

    def test_no_invented_scores_or_grades(self):
        for channel in ("email", "sms", "whatsapp"):
            subject, body = render_notification_template(channel, **self.ARGS)
            text = f"{subject} {body}".lower()
            for forbidden in ("average", "grade", "score", "position",
                              "%", "passed", "failed"):
                self.assertNotIn(forbidden, text, f"{channel}: {forbidden}")

    def test_required_fields_validated(self):
        for field in ("student_name", "term", "session", "school_name"):
            args = dict(self.ARGS, **{field: "  "})
            with self.assertRaises(ValueError, msg=field):
                render_notification_template("email", **args)


class SvgBarChartTests(unittest.TestCase):
    def test_accessible_structure(self):
        svg = svg_bar_chart(
            [("Mathematics", 82), ("English", 74.5)], "Subject averages")
        self.assertTrue(svg.startswith("<svg"))
        self.assertTrue(svg.rstrip().endswith("</svg>"))
        self.assertIn('role="img"', svg)
        self.assertIn("<title>Subject averages</title>", svg)
        aria = re.search(r'aria-label="([^"]*)"', svg)
        self.assertIsNotNone(aria)
        self.assertIn("Subject averages", aria.group(1))
        self.assertIn("Mathematics: 82", aria.group(1))
        self.assertIn("English: 74.5", aria.group(1))
        self.assertEqual(svg.count("<rect"), 2)

    def test_no_external_assets(self):
        svg = svg_bar_chart([("Mathematics", 82)], "Averages")
        for forbidden in ("http://", "https://", "<script", "<image",
                          "href=", "url("):
            self.assertNotIn(forbidden, svg)

    def test_labels_and_title_escaped(self):
        svg = svg_bar_chart(
            [('<script>alert("x")</script>', 50), ("A & B", 25)],
            'Results <b>"2026"</b>')
        self.assertNotIn("<script>", svg)
        self.assertIn("&lt;script&gt;", svg)
        self.assertIn("A &amp; B", svg)
        self.assertIn("&lt;b&gt;", svg)
        self.assertIn("&quot;2026&quot;", svg)  # inside aria-label/title

    def test_values_clamped(self):
        svg = svg_bar_chart([("Over", 150), ("Under", -20)], "Clamped")
        aria = re.search(r'aria-label="([^"]*)"', svg).group(1)
        self.assertIn("Over: 100", aria)
        self.assertIn("Under: 0", aria)
        self.assertNotIn("150", svg)
        self.assertNotIn("-20", svg)

    def test_boundary_values(self):
        svg = svg_bar_chart([("Zero", 0), ("Full", 100)], "Bounds")
        aria = re.search(r'aria-label="([^"]*)"', svg).group(1)
        self.assertIn("Zero: 0", aria)
        self.assertIn("Full: 100", aria)
        self.assertEqual(svg.count("<rect"), 2)

    def test_bad_values_rejected(self):
        for bad in ("eighty", None, True, float("nan"), float("inf")):
            with self.assertRaises(ValueError, msg=repr(bad)):
                svg_bar_chart([("Mathematics", bad)], "Averages")
        with self.assertRaises(ValueError):
            svg_bar_chart([("only-a-label",)], "Averages")

    def test_empty_data_renders_no_data_chart(self):
        svg = svg_bar_chart([], "Subject averages")
        self.assertIn('role="img"', svg)
        self.assertIn("<title>Subject averages</title>", svg)
        self.assertIn("No data", svg)
        self.assertNotIn("<rect", svg)

    def test_blank_title_falls_back(self):
        svg = svg_bar_chart([("Mathematics", 82)], "  ")
        self.assertIn("<title>Bar chart</title>", svg)


if __name__ == "__main__":
    unittest.main()
