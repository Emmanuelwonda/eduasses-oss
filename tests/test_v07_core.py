"""v0.7 core: zero-dependency XLSX import/export.

All data is synthetic. The shared-strings workbook below is hand-built
zip+XML (the shape Excel/LibreOffice produce), so the reader is tested
against more than this package's own writer.
"""
import io
import unittest
import zipfile
from xml.etree import ElementTree

from eduassess.csv_io import IMPORT_FIELDS
from eduassess.gradebook import rank_students
from eduassess.models import GradingConfig, Student, SubjectScore
from eduassess.xlsx_io import (
    export_broadsheet_xlsx,
    export_results_xlsx,
    export_students_xlsx,
    import_students_xlsx,
    read_xlsx,
    validate_students_xlsx,
    write_xlsx,
)

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"


def hand_built_xlsx(sheets, shared_strings=None):
    """Build an XLSX the way a spreadsheet app would.

    ``sheets`` is a list of ``(name, sheet_data_inner_xml)``;
    ``shared_strings`` is the inner XML of <sst> or None.
    """
    sheet_tags = "".join(
        f'<sheet name="{name}" sheetId="{i}" r:id="rId{i}"/>'
        for i, (name, _xml) in enumerate(sheets, start=1)
    )
    workbook = (
        f'<workbook xmlns="{MAIN_NS}" xmlns:r="{REL_NS}">'
        f"<sheets>{sheet_tags}</sheets></workbook>"
    )
    rels = [
        f'<Relationship Id="rId{i}" Type="{REL_NS}/worksheet" '
        f'Target="worksheets/sheet{i}.xml"/>'
        for i in range(1, len(sheets) + 1)
    ]
    overrides = [
        '<Override PartName="/xl/workbook.xml" ContentType="application/'
        'vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
    ] + [
        f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType='
        '"application/vnd.openxmlformats-officedocument.spreadsheetml.'
        'worksheet+xml"/>'
        for i in range(1, len(sheets) + 1)
    ]
    parts = {
        "[Content_Types].xml": (
            '<Types xmlns="http://schemas.openxmlformats.org/package/'
            '2006/content-types"><Default Extension="rels" ContentType='
            '"application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            + "".join(overrides) + "</Types>"
        ),
        "_rels/.rels": (
            f'<Relationships xmlns="{PKG_REL_NS}"><Relationship Id="rId1" '
            f'Type="{REL_NS}/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>"
        ),
        "xl/workbook.xml": workbook,
        "xl/_rels/workbook.xml.rels": (
            f'<Relationships xmlns="{PKG_REL_NS}">' + "".join(rels)
            + "</Relationships>"
        ),
    }
    for i, (_name, inner) in enumerate(sheets, start=1):
        parts[f"xl/worksheets/sheet{i}.xml"] = (
            f'<worksheet xmlns="{MAIN_NS}"><sheetData>{inner}'
            "</sheetData></worksheet>"
        )
    if shared_strings is not None:
        parts["xl/sharedStrings.xml"] = (
            f'<sst xmlns="{MAIN_NS}">{shared_strings}</sst>'
        )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in parts.items():
            archive.writestr(name, text)
    return buffer.getvalue()


def sheet_names(data):
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        root = ElementTree.fromstring(archive.read("xl/workbook.xml"))
    return [el.get("name") for el in root.iter(f"{{{MAIN_NS}}}sheet")]


def synthetic_students():
    return [
        Student(
            "STU-001", 'Adébáyọ̀ <&> "Q" O\'Neil', "JSS 1/A",
            scores=[
                SubjectScore("Maths & <Logic>", 30.5, 45.25),
                SubjectScore("English", 20, 30),
            ],
            term="First", session="2026/2027",
        ),
        Student(
            "STU-002", "Bọlá Ìgàlá", "JSS 1/A",
            scores=[SubjectScore("Maths & <Logic>", 16, 24)],
            term="First", session="2026/2027",
        ),
    ]


class WriteReadRoundTripTests(unittest.TestCase):
    def test_students_round_trip_unicode_and_escaping(self):
        students = synthetic_students()
        imported = import_students_xlsx(export_students_xlsx(students))
        self.assertEqual(imported, students)

    def test_cell_types_and_canonical_numbers(self):
        rows = [[True, False, None, 40.0, 40.50, -0.0, 7,
                 "  padded  ", "line1\nline2", "a\rb", "<tag> & co"]]
        self.assertEqual(
            read_xlsx(write_xlsx(rows)),
            [["TRUE", "FALSE", "", "40", "40.5", "0", "7",
              "  padded  ", "line1\nline2", "a\rb", "<tag> & co"]],
        )

    def test_sparse_and_blank_rows(self):
        self.assertEqual(
            read_xlsx(write_xlsx([["a", None, "c"], [], ["d"]])),
            [["a", "", "c"], ["", "", ""], ["d", "", ""]],
        )
        # Trailing blank rows/columns are trimmed.
        self.assertEqual(
            read_xlsx(write_xlsx([["a", None], [], [None, None]])),
            [["a"]],
        )
        self.assertEqual(read_xlsx(write_xlsx([])), [])
        self.assertEqual(read_xlsx(write_xlsx([[None, None]])), [])

    def test_more_than_26_columns(self):
        header = [f"col{i}" for i in range(1, 31)]
        data = write_xlsx([header, list(range(30))])
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            sheet_xml = archive.read("xl/worksheets/sheet1.xml").decode()
        self.assertIn('r="AA1"', sheet_xml)
        self.assertIn('r="AD2"', sheet_xml)
        rows = read_xlsx(data)
        self.assertEqual(rows[0], header)
        self.assertEqual(rows[1], [str(i) for i in range(30)])

    def test_deterministic_bytes(self):
        rows = [["name", "score"], ["Ada", 40.0], ["Bola", 35.5]]
        first, second = write_xlsx(rows), write_xlsx(rows)
        self.assertEqual(first, second)
        with zipfile.ZipFile(io.BytesIO(first)) as archive:
            self.assertTrue(all(
                info.date_time == (1980, 1, 1, 0, 0, 0)
                for info in archive.infolist()
            ))

    def test_package_structure_is_valid(self):
        data = write_xlsx([["a", 1]], sheet_name="Scores")
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            names = archive.namelist()
            self.assertEqual(names, [
                "[Content_Types].xml", "_rels/.rels", "xl/workbook.xml",
                "xl/_rels/workbook.xml.rels", "xl/worksheets/sheet1.xml",
            ])
            # Every part is well-formed XML.
            roots = {name: ElementTree.fromstring(archive.read(name))
                     for name in names}
        overrides = {
            el.get("PartName")
            for el in roots["[Content_Types].xml"].iter()
            if el.tag.endswith("Override")
        }
        self.assertEqual(overrides, {"/xl/workbook.xml",
                                     "/xl/worksheets/sheet1.xml"})
        self.assertEqual(sheet_names(data), ["Scores"])
        rel_targets = {
            el.get("Target")
            for el in roots["xl/_rels/workbook.xml.rels"].iter()
            if el.tag.endswith("Relationship")
        }
        self.assertEqual(rel_targets, {"worksheets/sheet1.xml"})

    def test_sheet_name_sanitised(self):
        self.assertEqual(
            sheet_names(write_xlsx([["a"]],
                                   sheet_name="JSS 1/A: Term*1? [x]")),
            ["JSS 1_A_ Term_1_ _x_"],
        )
        self.assertEqual(
            sheet_names(write_xlsx([["a"]], sheet_name="x" * 40)),
            ["x" * 31],
        )
        self.assertEqual(sheet_names(write_xlsx([["a"]], sheet_name="")),
                         ["Sheet1"])
        # A sanitised sheet is still selectable by its stored name.
        data = write_xlsx([["a"]], sheet_name="JSS 1/A")
        self.assertEqual(read_xlsx(data, sheet="JSS 1_A"), [["a"]])

    def test_write_rejects_bad_cells(self):
        with self.assertRaises(ValueError):
            write_xlsx([[float("nan")]])
        with self.assertRaises(ValueError):
            write_xlsx([["bad\x01char"]])
        with self.assertRaises(TypeError):
            write_xlsx([[object()]])


class HandBuiltWorkbookTests(unittest.TestCase):
    def test_shared_strings_rich_text_and_sparse_cells(self):
        shared = (
            "<si><t>student_id</t></si>"
            # Rich-text runs concatenate; phonetic guide is not content.
            "<si><r><t>Adé</t></r><r><t>báyọ̀</t></r>"
            "<rPh sb=\"0\" eb=\"3\"><t>phonetic</t></rPh></si>"
            "<si><t xml:space=\"preserve\">  spaced  </t></si>"
        )
        sheet = (
            '<row r="1"><c r="A1" t="s"><v>0</v></c>'
            '<c r="B1"><v>40.0</v></c><c r="D1" t="s"><v>1</v></c></row>'
            '<row r="3"><c r="A3" t="inlineStr"><is><t>in&amp;line</t>'
            '</is></c><c r="B3"><v>1E+2</v></c>'
            '<c r="C3" t="s"><v>2</v></c><c r="D3"><v>plain</v></c></row>'
        )
        data = hand_built_xlsx([("Data", sheet)], shared_strings=shared)
        self.assertEqual(read_xlsx(data), [
            ["student_id", "40", "", "Adébáyọ̀"],
            ["", "", "", ""],
            ["in&line", "100", "  spaced  ", "plain"],
        ])

    def test_sheet_selection_by_name_and_index(self):
        data = hand_built_xlsx([
            ("First", '<row r="1"><c r="A1" t="inlineStr"><is>'
                      "<t>one</t></is></c></row>"),
            ("Second Sheet", '<row r="1"><c r="A1" t="inlineStr"><is>'
                             "<t>two</t></is></c></row>"),
        ])
        self.assertEqual(read_xlsx(data), [["one"]])
        self.assertEqual(read_xlsx(data, sheet="Second Sheet"), [["two"]])
        self.assertEqual(read_xlsx(data, sheet="second sheet"), [["two"]])
        self.assertEqual(read_xlsx(data, sheet=1), [["two"]])
        with self.assertRaises(ValueError) as ctx:
            read_xlsx(data, sheet="Missing")
        self.assertIn("Second Sheet", str(ctx.exception))
        with self.assertRaises(ValueError):
            read_xlsx(data, sheet=5)

    def test_formula_uses_cached_value_only(self):
        sheet = (
            '<row r="1"><c r="A1"><f>SUM(B1:B2)</f><v>42.0</v></c>'
            '<c r="B1" t="str"><f>CONCAT("a","b")</f><v>ab</v></c></row>'
        )
        data = hand_built_xlsx([("Data", sheet)])
        self.assertEqual(read_xlsx(data), [["42", "ab"]])

    def test_formula_without_cached_value_raises(self):
        sheet = '<row r="1"><c r="A1"><f>SUM(B1:B2)</f></c></row>'
        data = hand_built_xlsx([("Data", sheet)])
        with self.assertRaises(ValueError) as ctx:
            read_xlsx(data)
        self.assertIn("formula", str(ctx.exception).lower())
        self.assertIn("A1", str(ctx.exception))
        # An empty <v></v> is also "no cached value" (some writers
        # emit exactly that for formulas they never calculated).
        empty_v = hand_built_xlsx([(
            "Data",
            '<row r="1"><c r="A1"><f>SUM(B1:B2)</f><v></v></c></row>',
        )])
        with self.assertRaises(ValueError):
            read_xlsx(empty_v)

    def test_invalid_zip_and_missing_parts(self):
        with self.assertRaises(ValueError):
            read_xlsx(b"this is not a zip file")
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("xl/workbook.xml", "<workbook/>")
        with self.assertRaises(ValueError) as ctx:
            read_xlsx(buffer.getvalue())
        self.assertIn("missing required part", str(ctx.exception))

    def test_missing_shared_strings_part_raises(self):
        sheet = '<row r="1"><c r="A1" t="s"><v>0</v></c></row>'
        data = hand_built_xlsx([("Data", sheet)])  # no sharedStrings part
        with self.assertRaises(ValueError) as ctx:
            read_xlsx(data)
        self.assertIn("sharedStrings", str(ctx.exception))

    def test_doctype_rejected(self):
        # Rebuild the sheet part with a DOCTYPE/entity payload spliced in.
        data = hand_built_xlsx([("Data", '<row r="1"/>')])
        buffer = io.BytesIO()
        with zipfile.ZipFile(io.BytesIO(data)) as source, \
                zipfile.ZipFile(buffer, "w") as target:
            for name in source.namelist():
                content = source.read(name)
                if name == "xl/worksheets/sheet1.xml":
                    content = (
                        f'<?xml version="1.0"?>'
                        f'<!DOCTYPE worksheet [<!ENTITY x "boom">]>'
                        f'<worksheet xmlns="{MAIN_NS}"><sheetData>'
                        '<row r="1"><c r="A1" t="inlineStr"><is>'
                        "<t>&x;</t></is></c></row>"
                        "</sheetData></worksheet>"
                    ).encode()
                target.writestr(name, content)
        with self.assertRaises(ValueError) as ctx:
            read_xlsx(buffer.getvalue())
        self.assertIn("DOCTYPE", str(ctx.exception))

    def test_zip_bomb_entry_count_guard(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for i in range(600):
                archive.writestr(f"part{i}.xml", "<x/>")
        with self.assertRaises(ValueError) as ctx:
            read_xlsx(buffer.getvalue())
        self.assertIn("too many parts", str(ctx.exception))


class StudentImportValidationTests(unittest.TestCase):
    def test_dry_run_errors_carry_spreadsheet_row_numbers(self):
        rows = [
            IMPORT_FIELDS,
            ["STU-001", "Ada", "JSS 1", "Maths", 30, 45, 40, 60,
             "First", "2026/2027"],
            [],  # blank spreadsheet row 3: preserved, not an error
            ["STU-002", "Bola", "JSS 1", "Maths", 999, 45, 40, 60,
             "First", "2026/2027"],  # row 4: ca_score out of range
            ["STU-003", "Chidi", "JSS 1", "Maths", 30, "oops", 40, 60,
             "First", "2026/2027"],  # row 5: exam_score not a number
        ]
        report = validate_students_xlsx(write_xlsx(rows))
        self.assertEqual(
            set(report), {"valid", "rows", "students", "scores", "errors"})
        self.assertFalse(report["valid"])
        self.assertEqual(report["rows"], 3)
        self.assertEqual(report["students"], 1)
        self.assertEqual(report["scores"], 1)
        self.assertEqual([e["line"] for e in report["errors"]], [4, 5])

    def test_import_raises_naming_spreadsheet_row(self):
        rows = [
            [],  # leading blank rows before the header
            [],
            IMPORT_FIELDS,
            ["STU-001", "Ada", "JSS 1", "Maths", 999, 45, 40, 60, "", ""],
        ]
        data = write_xlsx(rows)
        report = validate_students_xlsx(data)
        self.assertEqual([e["line"] for e in report["errors"]], [4])
        with self.assertRaises(ValueError) as ctx:
            import_students_xlsx(data)
        self.assertIn("spreadsheet row 4", str(ctx.exception))

    def test_valid_dry_run_and_empty_export(self):
        report = validate_students_xlsx(
            export_students_xlsx(synthetic_students()))
        self.assertEqual(report, {"valid": True, "rows": 3, "students": 2,
                                  "scores": 3, "errors": []})
        self.assertEqual(import_students_xlsx(export_students_xlsx([])), [])
        empty = validate_students_xlsx(export_students_xlsx([]))
        self.assertTrue(empty["valid"])
        self.assertEqual(empty["rows"], 0)

    def test_missing_header_columns_reported(self):
        data = write_xlsx([["student_id", "name"], ["STU-001", "Ada"]])
        report = validate_students_xlsx(data)
        self.assertFalse(report["valid"])
        self.assertEqual(report["errors"][0]["line"], 1)
        self.assertIn("missing required columns",
                      report["errors"][0]["message"])


class ResultsAndBroadsheetExportTests(unittest.TestCase):
    def setUp(self):
        students = [
            Student("STU-001", "Ada", "JSS 1", scores=[
                SubjectScore("Maths", 32, 48),
                SubjectScore("English", 20, 30),
            ], term="First", session="2026/2027"),
            Student("STU-002", "Bola", "JSS 1", scores=[
                SubjectScore("Maths", 16, 24),
            ], term="First", session="2026/2027"),
        ]
        self.results = rank_students(students, GradingConfig())

    def test_export_results_xlsx(self):
        rows = read_xlsx(export_results_xlsx(self.results))
        self.assertEqual(rows[0], ["student_id", "name", "class_name",
                                   "subject", "total", "grade", "average",
                                   "position", "term", "session"])
        self.assertEqual(rows[1], ["STU-001", "Ada", "JSS 1", "Maths",
                                   "80", "A", "65", "1", "First",
                                   "2026/2027"])
        self.assertEqual(rows[3][0], "STU-002")
        self.assertEqual(rows[3][4], "40")   # total, numeric cell
        self.assertEqual(rows[3][7], "2")    # position, numeric cell

    def test_export_broadsheet_xlsx_missing_subject_is_blank(self):
        rows = read_xlsx(export_broadsheet_xlsx(self.results))
        self.assertEqual(rows[0], ["student_id", "name", "class_name",
                                   "term", "session", "English", "Maths",
                                   "total", "average", "position"])
        self.assertEqual(rows[1], ["STU-001", "Ada", "JSS 1", "First",
                                   "2026/2027", "50", "80", "130", "65",
                                   "1"])
        # Bola did not take English: blank, never a fabricated 0.
        self.assertEqual(rows[2][5], "")
        self.assertEqual(rows[2][6], "40")


if __name__ == "__main__":
    unittest.main()
