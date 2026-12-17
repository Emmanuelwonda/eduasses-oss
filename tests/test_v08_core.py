"""v0.8 core: school branding, report layout, contrast helpers."""
import io
import unittest
import zipfile
from dataclasses import FrozenInstanceError

import eduassess
from eduassess.ai import CommentWorkflow, MockProvider
from eduassess.branding import (
    DEFAULT_BRANDING, DEFAULT_LAYOUT, ReportLayout, SchoolBranding,
    best_text_colour, branding_from_dict, contrast_ratio,
    contrast_warning, layout_from_dict,
)
from eduassess.bulk import BulkEntry, build_bulk_report_zip
from eduassess.domains import (
    AttendanceSummary, DomainRating, PromotionDecision, Remark,
    ReportCardExtras,
)
from eduassess.gradebook import StudentResult, SubjectResult
from eduassess.pdf_report import render_report_card_pdf
from eduassess.report import render_report_card, render_report_card_html
from eduassess.transcript import (
    build_transcript, render_transcript_html, render_transcript_pdf,
)

BRANDING = SchoolBranding(
    name="Synthetic Demo School",
    motto="Learning together",
    address="1 Synthetic Way",
    primary_colour="#1A5276",
    logo_url="/static/synthetic-logo.png",
)


def result_for(position=2):
    return StudentResult(
        "SYN-001", "Synthetic Student", "JSS 2",
        (SubjectResult("Mathematics", 82.0, "A"),
         SubjectResult("English", 74.0, "B")),
        78.0, position=position, term="Term 1", session="2026/2027",
    )


def full_extras():
    return ReportCardExtras(
        attendance=AttendanceSummary(57, 3),
        domain_ratings=(DomainRating("affective", "Punctuality", 5),),
        remarks=(Remark("class_teacher", "Focused and kind.", "Mrs T"),),
        promotion=PromotionDecision("promoted", ("Synthetic reason.",)),
    )


# (layout flag, text that must vanish when the flag is off)
GATED_SECTIONS = [
    ("show_attendance", "Attendance"),
    ("show_domains", "Punctuality"),
    ("show_remarks", "Focused and kind"),
    ("show_promotion", "Promoted"),
    ("show_position", "Position: 2"),
]


class BrandingValidationTests(unittest.TestCase):
    def test_defaults_and_normalisation(self):
        self.assertEqual(DEFAULT_BRANDING, SchoolBranding())
        self.assertEqual(DEFAULT_BRANDING.primary_colour, "#1a5276")
        branding = SchoolBranding(name="  Demo School  ",
                                  primary_colour="#A1B2C3")
        self.assertEqual(branding.name, "Demo School")
        self.assertEqual(branding.primary_colour, "#a1b2c3")
        self.assertEqual(BRANDING.primary_colour, "#1a5276")

    def test_frozen(self):
        with self.assertRaises(FrozenInstanceError):
            BRANDING.name = "Other"

    def test_invalid_colours_rejected(self):
        for bad in ("red", "#12345", "#1234567", "123456", "#gggggg", "",
                    "#12 3456", None, 0x1A5276):
            with self.assertRaises(ValueError, msg=repr(bad)):
                SchoolBranding(primary_colour=bad)

    def test_text_caps_and_types(self):
        SchoolBranding(name="n" * 120, motto="m" * 200, address="a" * 300)
        for kwargs in ({"name": "n" * 121}, {"motto": "m" * 201},
                       {"address": "a" * 301}, {"name": None},
                       {"motto": 42}):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                SchoolBranding(**kwargs)

    def test_logo_url_accepted_forms(self):
        for good in ("", "/static/logo.png", "static/logo.png",
                     "./logo.png", "../logo.png", "_logo-2x.png",
                     "https://cdn.example.com/logo@2x.png?v=3",
                     "http://example.com:8080/logo.png"):
            self.assertEqual(SchoolBranding(logo_url=good).logo_url, good)
        # Scheme is normalised to lowercase, the rest is untouched.
        self.assertEqual(
            SchoolBranding(logo_url="HTTPS://Example.com/Logo.PNG").logo_url,
            "https://Example.com/Logo.PNG",
        )

    def test_logo_url_attacks_rejected(self):
        for bad in (
            "javascript:alert(1)", "JaVaScRiPt:alert(1)",
            "data:image/png;base64,iVBOR", "vbscript:msgbox",
            "ftp://example.com/logo.png", "//evil.example/logo.png",
            "///evil.example/logo.png", "/\\evil.example/logo.png",
            "relative\\logo.png", "/static/lo go.png",
            " java\tscript:alert(1)", 'https://example.com/"onerror="x',
            "https://example.com/<script>", "https://example.com/'x'",
            "%6aavascript:alert(1)", "https://user@example.com/logo.png",
            "https:///logo.png", "http:example.com/logo.png", None, 42,
        ):
            with self.assertRaises(ValueError, msg=repr(bad)):
                SchoolBranding(logo_url=bad)


class LayoutValidationTests(unittest.TestCase):
    def test_defaults(self):
        self.assertEqual(DEFAULT_LAYOUT, ReportLayout())
        self.assertEqual(DEFAULT_LAYOUT.layout, "classic")
        self.assertFalse(DEFAULT_LAYOUT.is_compact)
        self.assertTrue(ReportLayout(layout="compact").is_compact)

    def test_invalid_layout_and_flags(self):
        for kwargs in ({"layout": "wide"}, {"layout": ""}, {"layout": None},
                       {"show_domains": 1}, {"show_attendance": "yes"},
                       {"show_remarks": None}, {"show_promotion": 0},
                       {"show_position": "true"},
                       {"footer_text": "f" * 301}, {"footer_text": None}):
            with self.assertRaises(ValueError, msg=str(kwargs)):
                ReportLayout(**kwargs)
        self.assertEqual(
            ReportLayout(footer_text="  Synthetic footer  ").footer_text,
            "Synthetic footer",
        )

    def test_from_dict(self):
        self.assertEqual(branding_from_dict(None), DEFAULT_BRANDING)
        self.assertEqual(layout_from_dict(None), DEFAULT_LAYOUT)
        self.assertEqual(branding_from_dict({}), DEFAULT_BRANDING)
        branding = branding_from_dict(
            {"name": "Demo", "primary_colour": "#FF0000", "unknown": 1})
        self.assertEqual((branding.name, branding.primary_colour),
                         ("Demo", "#ff0000"))
        layout = layout_from_dict(
            {"layout": "compact", "show_position": False, "bogus": "x"})
        self.assertTrue(layout.is_compact)
        self.assertFalse(layout.show_position)
        self.assertIs(branding_from_dict(BRANDING), BRANDING)
        with self.assertRaises(ValueError):
            branding_from_dict({"primary_colour": "red"})
        with self.assertRaises(ValueError):
            layout_from_dict({"show_domains": "yes"})
        with self.assertRaises(ValueError):
            branding_from_dict("not a dict")
        with self.assertRaises(ValueError):
            layout_from_dict(["compact"])


class ContrastTests(unittest.TestCase):
    def test_known_values(self):
        self.assertAlmostEqual(contrast_ratio("#000000", "#ffffff"), 21.0)
        self.assertAlmostEqual(contrast_ratio("#ffffff", "#000000"), 21.0)
        self.assertAlmostEqual(contrast_ratio("#1a5276", "#1a5276"), 1.0)
        # Well-known WCAG boundary greys on white.
        self.assertAlmostEqual(
            contrast_ratio("#767676", "#ffffff"), 4.54, delta=0.02)
        self.assertAlmostEqual(
            contrast_ratio("#777777", "#ffffff"), 4.48, delta=0.02)

    def test_best_text_colour(self):
        self.assertEqual(best_text_colour("#000000"), "#ffffff")
        self.assertEqual(best_text_colour("#ffffff"), "#000000")
        self.assertEqual(best_text_colour("#1a5276"), "#ffffff")
        self.assertEqual(best_text_colour("#f9e79f"), "#000000")

    def test_contrast_warning(self):
        self.assertIsNone(contrast_warning("#1a5276"))
        self.assertIsNone(contrast_warning("#000000"))
        warning = contrast_warning("#f9e79f")
        self.assertIn("dark text", warning)
        self.assertIn("4.5:1", warning)
        self.assertIsNotNone(contrast_warning("#ffffff"))

    def test_invalid_colours_raise(self):
        for call in (lambda: contrast_ratio("red", "#ffffff"),
                     lambda: best_text_colour("#12345"),
                     lambda: contrast_warning(None)):
            with self.assertRaises(ValueError):
                call()


class HtmlBrandingLayoutTests(unittest.TestCase):
    def test_branding_header(self):
        html = render_report_card_html(
            result_for(), school_name="Ignored Name", branding=BRANDING)
        self.assertIn("Synthetic Demo School", html)
        self.assertNotIn("Ignored Name", html)
        self.assertIn("Learning together", html)
        self.assertIn("1 Synthetic Way", html)
        self.assertIn('src="/static/synthetic-logo.png"', html)
        self.assertIn('alt="Synthetic Demo School logo"', html)
        self.assertIn("#1a5276", html)
        self.assertIn("color:#1a5276", html)

    def test_branding_header_escaped(self):
        branding = SchoolBranding(
            name='<script>alert("x")</script>',
            motto="<b>motto</b>", address="A & B <Road>",
            logo_url="/logo.png",
        )
        html = render_report_card_html(result_for(), branding=branding)
        self.assertNotIn("<script>alert", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&lt;b&gt;motto&lt;/b&gt;", html)
        self.assertIn("A &amp; B &lt;Road&gt;", html)
        self.assertIn('alt="&lt;script&gt;alert(&quot;x&quot;)'
                      '&lt;/script&gt; logo"', html)

    def test_defaults_unchanged(self):
        html = render_report_card_html(result_for(), extras=full_extras())
        self.assertIn("<body><h1>School</h1>", html)
        self.assertNotIn("<header", html)
        self.assertNotIn("class=", html)
        self.assertNotIn("<footer", html)
        self.assertIn("Position: 2", html)
        self.assertEqual(
            html,
            render_report_card_html(result_for(), extras=full_extras(),
                                    branding=None, layout=None),
        )
        self.assertIs(render_report_card, render_report_card_html)

    def test_layout_gating(self):
        result, extras = result_for(), full_extras()
        shown = render_report_card_html(result, extras=extras)
        for _, text in GATED_SECTIONS:
            self.assertIn(text, shown)
        for flag, text in GATED_SECTIONS:
            with self.subTest(flag=flag):
                html = render_report_card_html(
                    result, extras=extras,
                    layout=ReportLayout(**{flag: False}))
                self.assertNotIn(text, html)
                for other_flag, other_text in GATED_SECTIONS:
                    if other_flag != flag:
                        self.assertIn(other_text, html)

    def test_compact_and_footer(self):
        layout = ReportLayout(layout="compact",
                              footer_text="Synthetic <footer> & co")
        html = render_report_card_html(result_for(), layout=layout)
        self.assertIn('class="report-card compact"', html)
        self.assertIn("body.compact", html)
        self.assertIn("padding:.2rem .5rem", html)
        self.assertIn(
            "<footer><p>Synthetic &lt;footer&gt; &amp; co</p></footer>", html)
        classic = render_report_card_html(
            result_for(), layout=ReportLayout(layout="classic"))
        self.assertIn('class="report-card classic"', classic)
        self.assertNotIn("body.compact", classic)

    def test_dict_inputs_and_type_errors(self):
        html = render_report_card_html(
            result_for(), branding={"name": "Dict School"},
            layout={"layout": "compact", "show_position": False})
        self.assertIn("Dict School", html)
        self.assertIn("compact", html)
        self.assertNotIn("Position: 2", html)
        with self.assertRaises(ValueError):
            render_report_card_html(result_for(),
                                    branding={"logo_url": "javascript:x"})
        with self.assertRaises(TypeError):
            render_report_card_html(result_for(), branding=42)
        with self.assertRaises(TypeError):
            render_report_card_html(result_for(), layout="compact")


class PdfBrandingLayoutTests(unittest.TestCase):
    def test_branding_header_and_colour_rule(self):
        pdf = render_report_card_pdf(result_for(), branding=BRANDING)
        self.assertTrue(pdf.startswith(b"%PDF"))
        for text in (b"Synthetic Demo School", b"Learning together",
                     b"1 Synthetic Way"):
            self.assertIn(text, pdf)
        # #1a5276 as PDF fill/stroke colour operators.
        self.assertIn(b"0.102 0.322 0.463 rg", pdf)
        self.assertIn(b"0.102 0.322 0.463 RG", pdf)
        # The logo is never fetched or embedded.
        self.assertNotIn(b"synthetic-logo", pdf)

    def test_defaults_unchanged(self):
        pdf = render_report_card_pdf(result_for(), extras=full_extras())
        self.assertNotIn(b" rg", pdf)
        self.assertIn(b"(School)", pdf)
        self.assertIn(b"Position: 2", pdf)
        self.assertEqual(
            pdf,
            render_report_card_pdf(result_for(), extras=full_extras(),
                                   branding=None, layout=None),
        )

    def test_layout_gating(self):
        result, extras = result_for(), full_extras()
        shown = render_report_card_pdf(result, extras=extras)
        for _, text in GATED_SECTIONS:
            self.assertIn(text.encode(), shown)
        for flag, text in GATED_SECTIONS:
            with self.subTest(flag=flag):
                pdf = render_report_card_pdf(
                    result, extras=extras,
                    layout=ReportLayout(**{flag: False}))
                self.assertNotIn(text.encode(), pdf)
                for other_flag, other_text in GATED_SECTIONS:
                    if other_flag != flag:
                        self.assertIn(other_text.encode(), pdf)

    def test_compact_footer_and_dict_inputs(self):
        classic = render_report_card_pdf(result_for())
        compact = render_report_card_pdf(
            result_for(),
            layout={"layout": "compact",
                    "footer_text": "Synthetic (footer) text"})
        self.assertIn(b"/F1 11 Tf", classic)
        self.assertNotIn(b"/F1 10 Tf", classic)
        self.assertIn(b"/F1 10 Tf", compact)
        self.assertIn(b"Mathematics", compact)
        # PDF literal-string escaping of the footer parentheses.
        self.assertIn(b"Synthetic \\(footer\\) text", compact)
        branded = render_report_card_pdf(
            result_for(), branding={"name": "Dict School"})
        self.assertIn(b"Dict School", branded)


class BulkAndTranscriptTests(unittest.TestCase):
    def approved_entry(self, **kwargs):
        result = result_for()
        workflow = CommentWorkflow(result)
        workflow.suggest(MockProvider())
        workflow.approve("Mrs T")
        return BulkEntry(result, workflow, extras=full_extras(), **kwargs)

    def test_bulk_passthrough(self):
        layout = ReportLayout(show_attendance=False,
                              footer_text="Bulk synthetic footer")
        zip_bytes, manifest = build_bulk_report_zip(
            [self.approved_entry()], branding=BRANDING, layout=layout)
        self.assertEqual(set(manifest),
                         {"included", "skipped", "school_name", "term"})
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            pdf = archive.read(manifest["included"][0]["file"])
        self.assertIn(b"Synthetic Demo School", pdf)
        self.assertIn(b"0.102 0.322 0.463 rg", pdf)
        self.assertIn(b"Bulk synthetic footer", pdf)
        self.assertNotIn(b"Attendance", pdf)
        self.assertIn(b"Punctuality", pdf)

    def test_bulk_defaults_and_entry_override(self):
        zip_bytes, manifest = build_bulk_report_zip([self.approved_entry()])
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            pdf = archive.read(manifest["included"][0]["file"])
        self.assertNotIn(b" rg", pdf)
        self.assertIn(b"Attendance", pdf)

        zip_bytes, manifest = build_bulk_report_zip(
            [self.approved_entry(branding=BRANDING)])
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as archive:
            pdf = archive.read(manifest["included"][0]["file"])
        self.assertIn(b"Synthetic Demo School", pdf)

    def test_transcript_branding(self):
        transcript = build_transcript([result_for()])
        layout = ReportLayout(show_position=False,
                              footer_text="Transcript synthetic footer")
        html = render_transcript_html(transcript, branding=BRANDING,
                                      layout=layout)
        self.assertIn("Synthetic Demo School", html)
        self.assertIn("Learning together", html)
        self.assertIn('alt="Synthetic Demo School logo"', html)
        self.assertIn("Transcript synthetic footer", html)
        self.assertNotIn("Position: 2", html)

        pdf = render_transcript_pdf(transcript, branding=BRANDING,
                                    layout=layout)
        self.assertIn(b"Synthetic Demo School", pdf)
        self.assertIn(b"Learning together", pdf)
        self.assertIn(b"1 Synthetic Way", pdf)
        self.assertIn(b"Transcript synthetic footer", pdf)
        self.assertNotIn(b"Position: 2", pdf)
        self.assertNotIn(b"synthetic-logo", pdf)

        default_html = render_transcript_html(transcript)
        self.assertIn("<body><h1>School</h1>", default_html)
        self.assertIn("Position: 2", default_html)


class ExportTests(unittest.TestCase):
    def test_package_exports(self):
        for name in ("SchoolBranding", "ReportLayout", "contrast_ratio",
                     "best_text_colour", "contrast_warning"):
            self.assertIn(name, eduassess.__all__)
            self.assertTrue(hasattr(eduassess, name))


if __name__ == "__main__":
    unittest.main()
