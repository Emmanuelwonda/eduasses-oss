"""Printable student ID cards: sheet HTML, PDF and card codes.

Added in 1.6.0. Pure, zero-dependency core. A card prints exactly
what the caller supplies -- name, class, student ID and a code --
plus the school name/colour from branding when given. Nothing is
invented: there is no photo upload and no image of any kind, only a
labelled "Photo" placeholder box for the school to stick or print a
photo into, and no expiry date, barcode or signatory is fabricated.

Card codes (:func:`id_card_code`) are short deterministic checksums,
``EA-ID-XXXXXX``, over the student ID (and the class name, when
supplied) -- deliberately not over the student's name, so the code
carries no more personal data than the ID already printed on the
card. Like the report-card verification code in
:mod:`eduassess.verification`, an unsecreted checksum is
tamper-evident only against the school's own records; it is not a
signature, password or access token, and must not be used as one.
The alphabet excludes ``I``, ``L``, ``O`` and ``U`` so a code copied
by hand is hard to misread.

Branding is read defensively with ``getattr`` (or mapping keys), so
a :class:`~eduassess.branding.SchoolBranding`, a plain dict, or any
object with ``name`` / ``motto`` / ``primary_colour`` attributes all
work; a colour that is not ``#RRGGBB`` falls back to the default
instead of reaching the CSS. The PDF renderer reuses the
zero-dependency text writer in :mod:`eduassess.pdf_report`.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = [
    "IdCard",
    "id_card_code",
    "render_id_card_sheet_html",
    "render_id_cards_pdf",
]

# Crockford-style base32, as in eduassess.verification: digits plus
# letters excluding I, L, O, U.
_ID_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_ID_CODE_SYMBOLS = 6  # 6 * 5 bits = 30 bits of digest
_ID_CODE_PREFIX = "EA-ID"
_PAYLOAD_VERSION = "eduassess-id-card/v1"

_DEFAULT_COLOUR = "#1a5276"
_HEX_COLOUR = re.compile(r"^#[0-9a-fA-F]{6}$")


def _clean(value: object) -> str:
    """Strip a value to text; ``None`` reads as empty.

    Non-string values (e.g. an integer student ID / primary key from
    a database) are stringified rather than rejected -- the printed
    card only ever shows text.
    """
    if value is None:
        return ""
    return " ".join(str(value).split())


@dataclass(frozen=True)
class IdCard:
    """One student ID card's printed facts.

    ``code`` may be left empty, in which case the renderers compute
    :func:`id_card_code` from ``student_id`` and ``class_name``; pass
    an explicit code to print one from the school's own records
    instead. Fields are whitespace-normalised on construction.
    """

    name: str
    class_name: str
    student_id: str
    code: str = ""

    def __post_init__(self) -> None:
        object.__setattr__(self, "name", _clean(self.name))
        object.__setattr__(self, "class_name", _clean(self.class_name))
        object.__setattr__(self, "student_id", _clean(self.student_id))
        object.__setattr__(self, "code", _clean(self.code))

    @property
    def printed_code(self) -> str:
        """The code to print: the explicit ``code`` when given, else
        the computed :func:`id_card_code` (empty only when there is
        no student ID to compute one from)."""
        if self.code:
            return self.code
        if not self.student_id:
            return ""
        return id_card_code(self.student_id, self.class_name)


def id_card_code(student_id: object, class_name: str = "") -> str:
    """Deterministic ``EA-ID-XXXXXX`` checksum for a student ID.

    The same student ID (and class name) always produces the same
    code, across calls and processes: SHA-256 over a versioned JSON
    payload, first 30 bits rendered in the misreading-resistant
    alphabet above. The student ID is stripped but case-sensitive
    (IDs are identifiers); the class name is whitespace-collapsed
    and case-folded, so ``"JSS 2"`` and ``"jss  2"`` agree, while a
    genuinely different class produces a different code. The
    student's name is never an input. An empty student ID raises
    ``ValueError`` -- there is nothing to checksum.
    """
    cleaned_id = _clean(student_id)
    if not cleaned_id:
        raise ValueError("student_id must be a non-empty string")
    payload = json.dumps(
        {
            "version": _PAYLOAD_VERSION,
            "student_id": cleaned_id,
            "class_name": _clean(class_name).casefold(),
        },
        sort_keys=True, separators=(",", ":"), ensure_ascii=False,
    ).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    # First 30 bits of the digest, most significant symbol first.
    value = int.from_bytes(digest[:4], "big") >> 2
    symbols = []
    for _ in range(_ID_CODE_SYMBOLS):
        value, remainder = divmod(value, len(_ID_CODE_ALPHABET))
        symbols.append(_ID_CODE_ALPHABET[remainder])
    return f"{_ID_CODE_PREFIX}-{''.join(reversed(symbols))}"


def _branding_fields(branding: Any) -> tuple[str, str, str]:
    """``(name, motto, colour)`` read defensively from ``branding``.

    Accepts ``None``, a mapping, or any object with ``name`` /
    ``motto`` / ``primary_colour`` attributes (a
    :class:`~eduassess.branding.SchoolBranding` included). Missing or
    non-string fields read as empty; a colour that is not ``#RRGGBB``
    falls back to the default instead of reaching the CSS.
    """
    if branding is None:
        return "", "", _DEFAULT_COLOUR

    def read(*keys: str) -> str:
        for key in keys:
            value = (
                branding.get(key) if isinstance(branding, Mapping)
                else getattr(branding, key, None)
            )
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    colour = read("primary_colour", "primary_color", "colour", "color")
    if not _HEX_COLOUR.match(colour):
        colour = _DEFAULT_COLOUR
    return read("name"), read("motto"), colour.lower()


def render_id_card_sheet_html(
    cards: Iterable[IdCard],
    branding: Any = None,
) -> str:
    """Printable sheet of ID cards as a standalone HTML document.

    Cards render in the order given, in a two-column grid that is
    page-break friendly (a card never splits across pages). Each
    card shows the school name (from ``branding``, else "Student ID
    Card"), the branding colour as its header band, a labelled
    "Photo" placeholder box (no upload, no ``<img>``), and the
    student's name, class, student ID and code. Every interpolated
    value is HTML-escaped; an empty card list renders an explicit
    empty state.
    """
    card_list = list(cards)
    school_name, motto, colour = _branding_fields(branding)
    header_text = school_name or "Student ID Card"
    motto_html = (
        f'<div class="id-card-motto"><em>{html.escape(motto)}</em></div>'
        if motto else ""
    )

    if card_list:
        card_html = "".join(
            '<section class="id-card">'
            f'<div class="id-card-header" style="background:{colour}">'
            f"{html.escape(header_text)}{motto_html}</div>"
            '<div class="id-card-body">'
            '<div class="id-card-photo" aria-label="Photo placeholder">'
            "Photo</div>"
            '<div class="id-card-details">'
            f'<div class="id-card-name">{html.escape(card.name)}</div>'
            f"<div>Class: {html.escape(card.class_name)}</div>"
            f"<div>Student ID: {html.escape(card.student_id)}</div>"
            f'<div class="id-card-code">{html.escape(card.printed_code)}'
            "</div>"
            "</div></div></section>"
            for card in card_list
        )
        body = f'<div class="id-card-sheet">{card_html}</div>'
    else:
        body = '<p class="empty-state">No ID cards to print.</p>'

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Student ID Cards</title>
<style>body{{font-family:sans-serif;margin:2rem}}
.id-card-sheet{{display:grid;grid-template-columns:1fr 1fr;gap:1rem}}
.id-card{{border:2px solid {colour};border-radius:.5rem;overflow:hidden;
page-break-inside:avoid;break-inside:avoid}}
.id-card-header{{color:#ffffff;font-weight:bold;padding:.5rem .8rem}}
.id-card-motto{{font-weight:normal;font-size:.85em}}
.id-card-body{{display:flex;gap:1rem;padding:.8rem}}
.id-card-photo{{border:1px dashed #999;color:#666;min-width:5.5rem;
min-height:7rem;display:flex;align-items:center;justify-content:center}}
.id-card-name{{font-size:1.15em;font-weight:bold}}
.id-card-code{{font-family:monospace;font-weight:bold;margin-top:.4rem}}
@media print{{body{{margin:1rem}}}}
@page{{size:A4;margin:12mm}}</style></head>
<body>{body}
</body></html>"""


def render_id_cards_pdf(
    cards: Iterable[IdCard],
    branding: Any = None,
) -> bytes:
    """ID cards as PDF bytes (starts with ``b"%PDF"``).

    One text block per card -- school name, student name, class,
    student ID and code, with a ``Photo: [placeholder]`` line in
    place of any image -- through the shared zero-dependency PDF
    text writer (Helvetica, latin-1 with ``?`` replacement,
    deterministic bytes, nothing fetched).
    """
    from .pdf_report import render_text_pdf

    card_list = list(cards)
    school_name, motto, _colour = _branding_fields(branding)
    header_text = school_name or "Student ID Card"

    if not card_list:
        return render_text_pdf([
            (header_text, 15, True),
            ("No ID cards to print.", 11, False),
        ])

    lines: list[tuple[str, int, bool]] = []
    for index, card in enumerate(card_list):
        if index:
            lines.append(("", 11, False))
            lines.append(("-" * 48, 11, False))
            lines.append(("", 11, False))
        lines.append((header_text, 14, True))
        if motto:
            lines.append((motto, 10, False))
        lines.append(("Photo: [placeholder]", 11, False))
        lines.append((card.name, 13, True))
        lines.append((f"Class: {card.class_name}", 11, False))
        lines.append((f"Student ID: {card.student_id}", 11, False))
        lines.append((card.printed_code, 11, True))
    return render_text_pdf(lines)
