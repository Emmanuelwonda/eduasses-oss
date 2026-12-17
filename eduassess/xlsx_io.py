"""XLSX import/export with no third-party dependencies.

Writing builds a minimal but valid Office Open XML workbook from
``zipfile`` + hand-built XML: strings are inline strings, numbers are
numeric cells, ``None``/``""`` are blank cells and booleans are boolean
cells. Output bytes are deterministic (fixed part order and zip
timestamps), so exporting the same rows twice gives identical bytes.

Reading parses the first (or a named) worksheet, resolving shared
strings, inline strings and plain values. Everything comes back as
strings, with numbers canonicalised (``"40"``, not ``"40.0"``), sparse
cells filled with ``""`` and trailing blank rows/columns trimmed.
Formula cells contribute their cached value only -- formulas are never
evaluated, and a formula with no cached value raises ``ValueError``
(open the file in a spreadsheet application and re-save it so cached
values are stored).

Student import/export mirrors :mod:`eduassess.csv_io`: the same columns,
the same validation (rows are converted to CSV text and run through the
CSV validator), and error line numbers are spreadsheet row numbers.

Untrusted input is guarded: non-zip data, missing package parts,
``DOCTYPE`` declarations (entity-expansion attacks), encrypted entries,
and zip bombs (entry-count / uncompressed-size caps) are all rejected
with ``ValueError``.
"""
from __future__ import annotations

import csv
import io
import math
import posixpath
import re
import zipfile
from decimal import Decimal, InvalidOperation
from urllib.parse import unquote
from xml.etree import ElementTree
from xml.sax.saxutils import escape as _xml_escape

from .broadsheet import broadsheet
from .csv_io import IMPORT_FIELDS, import_students_csv, validate_students_csv
from .gradebook import StudentResult
from .models import Student

__all__ = [
    "write_xlsx",
    "read_xlsx",
    "import_students_xlsx",
    "validate_students_xlsx",
    "export_students_xlsx",
    "export_results_xlsx",
    "export_broadsheet_xlsx",
]

# Zip-bomb / runaway-sheet guards. Generous for school-sized files,
# small enough that a hostile upload cannot exhaust memory.
_MAX_ENTRIES = 512
_MAX_TOTAL_UNCOMPRESSED = 64 * 1024 * 1024
_MAX_PART_UNCOMPRESSED = 32 * 1024 * 1024
_MAX_ROWS = 200_000
_MAX_COLUMNS = 1_024
_MAX_GRID_CELLS = 4_000_000

_MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
_CONTENT_TYPES_NS = "http://schemas.openxmlformats.org/package/2006/content-types"

# Fixed zip timestamp (the earliest the format allows) for determinism.
_ZIP_DATE = (1980, 1, 1, 0, 0, 0)

_SHEET_NAME_INVALID = re.compile(r"[\[\]:*?/\\\x00-\x1f\x7f]")
_CELL_REF_RE = re.compile(r"^([A-Za-z]+)([0-9]+)$")
# A sheet name may not look like a cell reference (e.g. "A1", "JSS1").
_CELL_REF_LIKE_RE = re.compile(r"^[A-Za-z]{1,3}[0-9]+$")


# --------------------------------------------------------------------------
# Writing
# --------------------------------------------------------------------------

def _sanitize_sheet_name(name) -> str:
    """Return a sheet name Excel will accept.

    Invalid characters (``[]:*?/\\`` and control characters) become
    ``_``, surrounding whitespace/apostrophes are stripped, the result
    is truncated to 31 characters, and an empty (or reserved) name
    falls back to a safe default. Sanitising rather than raising means
    a class name like ``"JSS 1/A"`` can be used as a sheet name safely.
    """
    text = _SHEET_NAME_INVALID.sub("_", str(name)).strip().strip("'").strip()
    text = text[:31].rstrip("'").strip()
    if not text:
        return "Sheet1"
    if text.lower() == "history" or _CELL_REF_LIKE_RE.match(text):
        text = text[:30] + "_"
    return text


def _column_letters(index: int) -> str:
    """1-based column index -> letters (1=A, 26=Z, 27=AA, ...)."""
    letters = ""
    while index > 0:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _check_xml_text(text: str) -> None:
    for char in text:
        code = ord(char)
        if (code < 0x20 and char not in "\t\n\r") or code in (0xFFFE, 0xFFFF) \
                or 0xD800 <= code <= 0xDFFF:
            raise ValueError(
                f"string contains character U+{code:04X} which is not "
                "valid in XML/XLSX"
            )


def _escape_text(text: str) -> str:
    _check_xml_text(text)
    # &#13; survives XML line-ending normalisation on the way back in.
    return _xml_escape(text).replace("\r", "&#13;")


def _escape_attr(text: str) -> str:
    _check_xml_text(text)
    return _xml_escape(text, {'"': "&quot;"}).replace("\r", "&#13;")


def _number_text(value) -> str:
    if isinstance(value, int):  # bool is handled before this is called
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("cannot write NaN or infinity to XLSX")
        if value == int(value) and abs(value) <= 9e15:
            return str(int(value))
        return repr(value)
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("cannot write NaN or infinity to XLSX")
        return _canonical_decimal(value)
    raise TypeError(f"unsupported cell type: {type(value).__name__}")


def _canonical_decimal(value: Decimal) -> str:
    """Decimal -> plain string without needless trailing zeros."""
    if value == 0:
        return "0"
    normalized = value.normalize()
    if -30 <= normalized.adjusted() <= 30:
        return format(normalized, "f")
    return str(normalized)  # extreme exponents stay scientific, not huge


def _cell_xml(row_index: int, column_index: int, value) -> str:
    ref = f"{_column_letters(column_index)}{row_index}"
    if value is None or value == "":
        return f'<c r="{ref}"/>'
    if isinstance(value, bool):  # before int: bool is an int subclass
        return f'<c r="{ref}" t="b"><v>{1 if value else 0}</v></c>'
    if isinstance(value, (int, float, Decimal)):
        return f'<c r="{ref}"><v>{_number_text(value)}</v></c>'
    if isinstance(value, str):
        return (
            f'<c r="{ref}" t="inlineStr"><is>'
            f'<t xml:space="preserve">{_escape_text(value)}</t>'
            f"</is></c>"
        )
    raise TypeError(
        f"unsupported cell type {type(value).__name__} at {ref}; "
        "use str, int, float, Decimal, bool or None"
    )


def write_xlsx(rows, sheet_name: str = "Sheet1") -> bytes:
    """Serialise ``rows`` (an iterable of row iterables) as XLSX bytes.

    Cell values may be ``str``, ``int``, ``float``, ``Decimal``,
    ``bool`` or ``None``. The sheet name is sanitised (see
    :func:`_sanitize_sheet_name`). The same input always produces the
    same bytes.
    """
    materialised = [list(row) for row in rows]
    width = max((len(row) for row in materialised), default=0)
    name = _sanitize_sheet_name(sheet_name)

    row_xml = []
    for row_index, row in enumerate(materialised, start=1):
        cells = "".join(
            _cell_xml(row_index, column_index, value)
            for column_index, value in enumerate(row, start=1)
        )
        row_xml.append(f'<row r="{row_index}">{cells}</row>' if cells
                       else f'<row r="{row_index}"/>')
    dimension = ""
    if materialised and width:
        dimension = (
            f'<dimension ref="A1:{_column_letters(width)}'
            f'{len(materialised)}"/>'
        )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<worksheet xmlns="{_MAIN_NS}">{dimension}'
        f"<sheetData>{''.join(row_xml)}</sheetData></worksheet>"
    )
    workbook_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<workbook xmlns="{_MAIN_NS}" xmlns:r="{_REL_NS}"><sheets>'
        f'<sheet name="{_escape_attr(name)}" sheetId="1" r:id="rId1"/>'
        "</sheets></workbook>"
    )
    workbook_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<Relationships xmlns="{_PKG_REL_NS}">'
        f'<Relationship Id="rId1" Type="{_REL_NS}/worksheet" '
        'Target="worksheets/sheet1.xml"/></Relationships>'
    )
    root_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<Relationships xmlns="{_PKG_REL_NS}">'
        f'<Relationship Id="rId1" Type="{_REL_NS}/officeDocument" '
        'Target="xl/workbook.xml"/></Relationships>'
    )
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
        f'<Types xmlns="{_CONTENT_TYPES_NS}">'
        '<Default Extension="rels" ContentType="application/vnd.'
        'openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/xl/workbook.xml" ContentType="application/'
        'vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
        '<Override PartName="/xl/worksheets/sheet1.xml" ContentType='
        '"application/vnd.openxmlformats-officedocument.spreadsheetml.'
        'worksheet+xml"/></Types>'
    )
    parts = [
        ("[Content_Types].xml", content_types),
        ("_rels/.rels", root_rels),
        ("xl/workbook.xml", workbook_xml),
        ("xl/_rels/workbook.xml.rels", workbook_rels),
        ("xl/worksheets/sheet1.xml", sheet_xml),
    ]
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED,
                         compresslevel=6) as archive:
        for part_name, text in parts:
            info = zipfile.ZipInfo(part_name, date_time=_ZIP_DATE)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.create_system = 0
            info.external_attr = 0o600 << 16
            archive.writestr(info, text.encode("utf-8"))
    return buffer.getvalue()


# --------------------------------------------------------------------------
# Reading
# --------------------------------------------------------------------------

def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _children(element, name: str):
    return [child for child in element if _local(child.tag) == name]


def _first_child(element, name: str):
    for child in element:
        if _local(child.tag) == name:
            return child
    return None


def _parse_xml(data: bytes, part: str):
    if b"<!doctype" in data.lower():
        raise ValueError(f"{part}: DOCTYPE declarations are not allowed")
    try:
        return ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise ValueError(f"{part}: invalid XML ({exc})") from exc


class _Package:
    """A guarded view over the zip parts of an XLSX file."""

    def __init__(self, data):
        if isinstance(data, (bytearray, memoryview)):
            data = bytes(data)
        if not isinstance(data, bytes):
            raise TypeError("XLSX data must be bytes")
        if len(data) > _MAX_TOTAL_UNCOMPRESSED:
            raise ValueError("XLSX file is too large")
        try:
            self._archive = zipfile.ZipFile(io.BytesIO(data))
            infos = self._archive.infolist()
        except (zipfile.BadZipFile, EOFError, OSError) as exc:
            raise ValueError("not a valid XLSX (zip) file") from exc
        if len(infos) > _MAX_ENTRIES:
            raise ValueError(
                f"XLSX has too many parts ({len(infos)} > {_MAX_ENTRIES})"
            )
        self._infos: dict[str, zipfile.ZipInfo] = {}
        total = 0
        for info in infos:
            if info.filename in self._infos:
                raise ValueError(f"duplicate part in XLSX: {info.filename}")
            if info.flag_bits & 0x1:
                raise ValueError("encrypted XLSX files are not supported")
            total += info.file_size
            if info.file_size > _MAX_PART_UNCOMPRESSED:
                raise ValueError(f"XLSX part too large: {info.filename}")
            self._infos[info.filename] = info
        if total > _MAX_TOTAL_UNCOMPRESSED:
            raise ValueError("XLSX uncompressed size is too large")

    def require(self, part: str) -> bytes:
        info = self._infos.get(part)
        if info is None:
            raise ValueError(f"XLSX is missing required part: {part}")
        return self._read(info)

    def read_optional(self, part: str):
        info = self._infos.get(part)
        return None if info is None else self._read(info)

    def _read(self, info: zipfile.ZipInfo) -> bytes:
        # Stream with a hard cap: declared sizes in a hostile zip may lie.
        chunks = []
        size = 0
        try:
            with self._archive.open(info) as stream:
                while True:
                    chunk = stream.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > _MAX_PART_UNCOMPRESSED:
                        raise ValueError(
                            f"XLSX part too large: {info.filename}"
                        )
                    chunks.append(chunk)
        except ValueError:
            raise
        except (zipfile.BadZipFile, RuntimeError, EOFError, OSError,
                NotImplementedError) as exc:
            raise ValueError(
                f"cannot read XLSX part {info.filename}: {exc}"
            ) from exc
        return b"".join(chunks)


def _resolve_target(target: str) -> str:
    """Resolve a workbook relationship target to a package part name."""
    target = unquote(target)
    if target.startswith("/"):
        resolved = posixpath.normpath(target.lstrip("/"))
    else:
        resolved = posixpath.normpath(posixpath.join("xl", target))
    if resolved.startswith("../") or resolved == "..":
        raise ValueError(f"relationship target escapes package: {target}")
    return resolved


def _workbook_sheets(package: _Package):
    """Return ([(name, part, hidden), ...], {rel_type: part})."""
    workbook = _parse_xml(package.require("xl/workbook.xml"),
                          "xl/workbook.xml")
    rels_root = _parse_xml(package.require("xl/_rels/workbook.xml.rels"),
                           "xl/_rels/workbook.xml.rels")
    targets: dict[str, str] = {}
    by_type: dict[str, str] = {}
    for rel in rels_root:
        if _local(rel.tag) != "Relationship":
            continue
        if rel.get("TargetMode") == "External":
            continue
        rel_id, target, rel_type = rel.get("Id"), rel.get("Target"), \
            rel.get("Type", "")
        if rel_id and target:
            targets[rel_id] = _resolve_target(target)
            by_type.setdefault(rel_type.rsplit("/", 1)[-1],
                               targets[rel_id])
    sheets_element = None
    for element in workbook.iter():
        if _local(element.tag) == "sheets":
            sheets_element = element
            break
    sheets = []
    if sheets_element is not None:
        for sheet in _children(sheets_element, "sheet"):
            rel_id = None
            for key, value in sheet.attrib.items():
                if _local(key) == "id":
                    rel_id = value
            part = targets.get(rel_id or "")
            if part is None:
                raise ValueError(
                    f"worksheet {sheet.get('name')!r} has no resolvable "
                    "relationship target"
                )
            sheets.append((
                sheet.get("name", ""),
                part,
                sheet.get("state", "visible") != "visible",
            ))
    if not sheets:
        raise ValueError("XLSX workbook contains no worksheets")
    return sheets, by_type


def _rich_text(element) -> str:
    """Concatenate <t> runs, skipping phonetic (<rPh>) annotations."""
    parts = []

    def walk(node):
        if _local(node.tag) == "rPh":
            return
        if _local(node.tag) == "t":
            parts.append(node.text or "")
            return
        for child in node:
            walk(child)

    walk(element)
    return "".join(parts)


def _shared_strings(package: _Package, by_type: dict) -> list[str]:
    part = by_type.get("sharedStrings", "xl/sharedStrings.xml")
    data = package.read_optional(part)
    if data is None:
        raise ValueError(
            "worksheet uses shared strings but the XLSX is missing "
            f"part: {part}"
        )
    root = _parse_xml(data, part)
    return [_rich_text(si) for si in _children(root, "si")]


def _canonical_number(text: str) -> str:
    try:
        value = Decimal(text)
    except InvalidOperation:
        return text  # plain (non-numeric) value stored without a type
    if not value.is_finite():
        raise ValueError(f"invalid numeric cell value: {text!r}")
    return _canonical_decimal(value)


def _cell_value(cell, ref: str, shared: list[str] | None,
                load_shared) -> str:
    cell_type = cell.get("t", "n")
    formula = _first_child(cell, "f")
    value_element = _first_child(cell, "v")
    inline = _first_child(cell, "is")
    # An empty <v></v> (what some writers emit) is no cached value,
    # except for t="str" where it is a cached empty-string result.
    has_cached = inline is not None or (
        value_element is not None
        and (value_element.text not in (None, "") or cell_type == "str")
    )
    if formula is not None and not has_cached:
        raise ValueError(
            f"formula cell {ref} has no cached value; formulas are "
            "never evaluated -- open the file in a spreadsheet "
            "application, let it calculate, and save it again"
        )
    if cell_type == "inlineStr":
        return _rich_text(inline) if inline is not None else ""
    if value_element is None or value_element.text is None:
        return ""
    raw = value_element.text
    if cell_type == "s":
        strings = shared if shared is not None else load_shared()
        try:
            index = int(raw.strip())
        except ValueError as exc:
            raise ValueError(
                f"cell {ref}: invalid shared-string index {raw!r}"
            ) from exc
        if not 0 <= index < len(strings):
            raise ValueError(
                f"cell {ref}: shared-string index {index} out of range"
            )
        return strings[index]
    if cell_type == "b":
        lowered = raw.strip().lower()
        if lowered in ("1", "true"):
            return "TRUE"
        if lowered in ("0", "false"):
            return "FALSE"
        raise ValueError(f"cell {ref}: invalid boolean value {raw!r}")
    if cell_type in ("str", "e", "d"):
        # Cached formula string, error literal, or ISO date: as stored.
        return raw
    return _canonical_number(raw.strip())


def _column_index(letters: str) -> int:
    index = 0
    for char in letters.upper():
        index = index * 26 + (ord(char) - ord("A") + 1)
        if index > _MAX_COLUMNS:
            break  # far enough: the caller rejects oversized grids
    return index


def read_xlsx(data: bytes, sheet=None) -> list[list[str]]:
    """Read one worksheet as a rectangular list of string rows.

    ``sheet`` is ``None`` for the first visible sheet, a sheet name, or
    a 0-based index. Sparse/missing cells become ``""``; trailing blank
    rows and columns are trimmed; interior blank rows are preserved so
    row positions match the spreadsheet. Numbers are canonical strings
    (``"40"`` for a cell stored as ``40.0``), booleans are
    ``"TRUE"``/``"FALSE"``.
    """
    package = _Package(data)
    package.require("[Content_Types].xml")
    package.require("_rels/.rels")
    sheets, by_type = _workbook_sheets(package)

    if sheet is None:
        _name, part, _hidden = next(
            (s for s in sheets if not s[2]), sheets[0]
        )
    elif isinstance(sheet, int) and not isinstance(sheet, bool):
        if not 0 <= sheet < len(sheets):
            raise ValueError(
                f"sheet index {sheet} out of range; workbook has "
                f"{len(sheets)} sheet(s)"
            )
        _name, part, _hidden = sheets[sheet]
    elif isinstance(sheet, str):
        match = next((s for s in sheets if s[0] == sheet), None) or next(
            (s for s in sheets if s[0].lower() == sheet.lower()), None
        )
        if match is None:
            available = ", ".join(repr(s[0]) for s in sheets)
            raise ValueError(
                f"no sheet named {sheet!r}; available sheets: {available}"
            )
        _name, part, _hidden = match
    else:
        raise TypeError("sheet must be None, a sheet name, or an index")

    root = _parse_xml(package.require(part), part)
    sheet_data = None
    for element in root:
        if _local(element.tag) == "sheetData":
            sheet_data = element
            break
    if sheet_data is None:
        return []

    shared_cache: list[str] | None = None

    def load_shared() -> list[str]:
        nonlocal shared_cache
        if shared_cache is None:
            shared_cache = _shared_strings(package, by_type)
        return shared_cache

    values: dict[tuple[int, int], str] = {}
    max_row = 0
    max_column = 0
    next_row = 1
    for row_element in _children(sheet_data, "row"):
        row_attr = row_element.get("r")
        if row_attr is None:
            row_index = next_row
        else:
            try:
                row_index = int(row_attr)
            except ValueError as exc:
                raise ValueError(f"invalid row number {row_attr!r}") from exc
        next_row = row_index + 1
        next_column = 1
        for cell in _children(row_element, "c"):
            ref = (cell.get("r") or "").replace("$", "")
            if ref:
                match = _CELL_REF_RE.match(ref)
                if match is None:
                    raise ValueError(f"invalid cell reference {ref!r}")
                column_index = _column_index(match.group(1))
                cell_row = int(match.group(2))
            else:
                column_index = next_column
                cell_row = row_index
                ref = f"{_column_letters(column_index)}{cell_row}"
            next_column = column_index + 1
            value = _cell_value(cell, ref, shared_cache, load_shared)
            if value == "":
                continue  # blank cells never extend the grid
            if cell_row > _MAX_ROWS or column_index > _MAX_COLUMNS:
                raise ValueError(
                    f"worksheet is too large (cell {ref}); limits are "
                    f"{_MAX_ROWS} rows x {_MAX_COLUMNS} columns"
                )
            values[(cell_row, column_index)] = value
            max_row = max(max_row, cell_row)
            max_column = max(max_column, column_index)
    if not values:
        return []
    if max_row * max_column > _MAX_GRID_CELLS:
        raise ValueError("worksheet grid is too large to import safely")
    return [
        [values.get((row, column), "") for column in range(1, max_column + 1)]
        for row in range(1, max_row + 1)
    ]


# --------------------------------------------------------------------------
# Student / results / broadsheet import-export (CSV-mirroring)
# --------------------------------------------------------------------------

def _rows_to_csv(rows: list[list[str]]) -> tuple[str, int]:
    """Convert sheet rows to CSV text plus a line-number offset.

    The first non-blank row is the header (its cells are stripped, so
    ``"student_id "`` still matches). Blank rows are written as empty
    CSV rows -- not omitted -- so CSV line numbers stay equal to
    spreadsheet row numbers once ``offset`` is added.
    """
    header_index = next(
        (i for i, row in enumerate(rows)
         if any(cell.strip() for cell in row)),
        None,
    )
    if header_index is None:
        return "", 0
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([cell.strip().lstrip("\ufeff")
                     for cell in rows[header_index]])
    for row in rows[header_index + 1:]:
        writer.writerow(row)
    return out.getvalue(), header_index


def validate_students_xlsx(data: bytes, sheet=None) -> dict:
    """Dry-run validation of a student XLSX, importing nothing.

    Same shape as :func:`eduassess.csv_io.validate_students_csv`;
    error ``line`` values are spreadsheet row numbers.
    """
    text, offset = _rows_to_csv(read_xlsx(data, sheet=sheet))
    report = validate_students_csv(text)
    if offset:
        for error in report["errors"]:
            error["line"] += offset
    return report


def import_students_xlsx(data: bytes, sheet=None) -> list[Student]:
    """Import students from XLSX, raising ``ValueError`` naming the
    first bad spreadsheet row. Columns and rules match the CSV import.
    """
    text, offset = _rows_to_csv(read_xlsx(data, sheet=sheet))
    report = validate_students_csv(text)
    if report["errors"]:
        first = report["errors"][0]
        raise ValueError(
            f"spreadsheet row {first['line'] + offset}: {first['message']}"
        )
    return import_students_csv(text)


def export_students_xlsx(students: list[Student],
                         sheet_name: str = "Students") -> bytes:
    """Students as XLSX in the import format, so the file round-trips
    through :func:`import_students_xlsx`. Like the CSV export, a
    student with no scores produces no rows."""
    rows = [list(IMPORT_FIELDS)]
    for student in students:
        for score in student.scores:
            rows.append([
                student.student_id, student.name, student.class_name,
                score.subject, score.ca_score, score.exam_score,
                score.ca_max, score.exam_max,
                student.term, student.session,
            ])
    return write_xlsx(rows, sheet_name=sheet_name)


def export_results_xlsx(results: list[StudentResult],
                        sheet_name: str = "Results") -> bytes:
    """Results as XLSX, mirroring ``export_results_csv`` columns with
    totals/averages/positions as numeric cells."""
    rows = [["student_id", "name", "class_name", "subject", "total",
             "grade", "average", "position", "term", "session"]]
    for result in results:
        for subject in result.subjects:
            rows.append([
                result.student_id, result.name, result.class_name,
                subject.subject, subject.total, subject.grade,
                result.average, result.position,
                getattr(result, "term", ""), getattr(result, "session", ""),
            ])
    return write_xlsx(rows, sheet_name=sheet_name)


def export_broadsheet_xlsx(results: list[StudentResult],
                           sheet_name: str = "Broadsheet") -> bytes:
    """Broadsheet as XLSX, mirroring ``export_broadsheet_csv``: one row
    per student, one numeric column per subject, blank where a student
    did not take a subject (never a fabricated 0)."""
    sheet = broadsheet(results)
    rows = [["student_id", "name", "class_name", "term", "session",
             *sheet["subjects"], "total", "average", "position"]]
    for row in sheet["rows"]:
        rows.append([
            row["student_id"], row["name"], row["class_name"],
            row["term"], row["session"],
            *[row["scores"].get(subject) for subject in sheet["subjects"]],
            row["total"], row["average"], row["position"],
        ])
    return write_xlsx(rows, sheet_name=sheet_name)
