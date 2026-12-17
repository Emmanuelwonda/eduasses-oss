"""Result SMS text generation (v1.7). Generation only, no sending.

Produces a short per-student summary a school can paste into its
own SMS provider (bulk CSV export included). Nothing here sends
anything, holds provider credentials, or knows phone numbers --
the CSV's phone column is left blank for the school to fill from
its own records.

Segment maths follows the usual GSM rules: GSM 03.38 basic
characters cost 1 septet (extension characters such as ``€``,
``[`` and ``|`` cost 2), a single GSM message holds 160 septets
and concatenated segments hold 153 each; any non-GSM character
forces UCS-2 (70 chars single, 67 per concatenated segment).
:func:`format_result_sms` first transliterates common symbols
(``₦`` -> ``NGN``, curly quotes/dashes -> ASCII) to stay GSM,
then shortens (school name, then position, then the student's
name) to fit ``max_segments`` (default 2). If the text still
needs Unicode it says so in ``warnings`` -- a school paying per
segment should never be surprised.
"""
from __future__ import annotations

import csv
import io
from dataclasses import dataclass

__all__ = [
    "SmsText", "gsm_septets", "sms_segments",
    "format_result_sms", "result_sms_csv",
]

# GSM 03.38 basic character set (excluding the escape septet).
_GSM_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./"
    "0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§"
    "¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
# Extension table: each costs an escape septet + its own.
_GSM_EXTENSION = set("^{}\\[~]|€\f")

_TRANSLITERATE = {
    "₦": "NGN", "–": "-", "—": "-", "‘": "'", "’": "'",
    "“": '"', "”": '"', "…": "...", "•": "-", "×": "x",
    "÷": "/", "≤": "<=", "≥": ">=", "→": "->", "\u00a0": " ",
}


@dataclass(frozen=True)
class SmsText:
    text: str
    segments: int
    encoding: str  # "gsm" or "unicode"
    warnings: tuple = ()


def gsm_septets(text: str):
    """Septet count, or ``None`` when ``text`` is not GSM-encodable."""
    total = 0
    for char in text:
        if char in _GSM_BASIC:
            total += 1
        elif char in _GSM_EXTENSION:
            total += 2
        else:
            return None
    return total


def sms_segments(text: str) -> tuple:
    """``(segments, encoding)`` for ``text``."""
    septets = gsm_septets(text)
    if septets is not None:
        if septets <= 160:
            return 1, "gsm"
        return -(-septets // 153), "gsm"
    length = len(text)
    if length <= 70:
        return 1, "unicode"
    return -(-length // 67), "unicode"


def _transliterate(text: str) -> str:
    for source, replacement in _TRANSLITERATE.items():
        text = text.replace(source, replacement)
    return text


def _short_name(name: str) -> str:
    parts = name.split()
    if len(parts) <= 1:
        return name
    return parts[0] + " " + "".join(
        part[0].upper() + "." for part in parts[1:] if part
    )


def format_result_sms(name, average, position=None, class_size=None,
                      term="", school_name="",
                      verification_code="", max_segments=2) -> SmsText:
    """One student's result summary, fitted to ``max_segments``.

    ``average`` is the student's computed average (a percentage
    total); ``position``/``class_size`` are optional and dropped
    first when space is tight. The verification code, when given,
    is kept -- it is what lets a guardian check the printed card.
    """
    if max_segments < 1:
        raise ValueError("max_segments must be at least 1")
    warnings = []
    clean_name = _transliterate(str(name or "").strip()) or "Student"
    clean_school = _transliterate(str(school_name or "").strip())
    clean_term = _transliterate(str(term or "").strip())
    code = str(verification_code or "").strip()

    def build(use_name, use_school, use_position):
        parts = []
        if use_school and clean_school:
            parts.append(clean_school + ":")
        parts.append(use_name)
        if clean_term:
            parts.append(f"({clean_term})")
        parts.append(f"average {float(average):.1f}%")
        if use_position and position:
            label = f"position {int(position)}"
            if class_size:
                label += f" of {int(class_size)}"
            parts.append(label)
        text = " ".join(parts) + "."
        if code:
            text += f" Verify: {code}"
        return text

    candidates = [
        build(clean_name, True, True),
        build(clean_name, False, True),
        build(clean_name, False, False),
        build(_short_name(clean_name), False, False),
    ]
    for text in candidates:
        segments, encoding = sms_segments(text)
        if segments <= max_segments:
            if encoding == "unicode":
                warnings.append(
                    "contains non-GSM characters; sent as Unicode "
                    f"({segments} segment(s) of 70/67 chars)"
                )
            return SmsText(text, segments, encoding, tuple(warnings))
    # Last resort: hard-truncate the shortest candidate to fit.
    text = candidates[-1]
    septets = gsm_septets(text)
    if septets is not None:
        limit = 160 if max_segments == 1 else 153 * max_segments
        while text and (gsm_septets(text) or 0) > limit:
            text = text[:-1]
        warnings.append("text was truncated to fit the segment limit")
        segments, encoding = sms_segments(text)
        return SmsText(text, segments, encoding, tuple(warnings))
    limit = 70 if max_segments == 1 else 67 * max_segments
    text = text[:limit]
    warnings.append(
        "contains non-GSM characters; sent as Unicode and "
        "truncated to fit the segment limit"
    )
    segments, encoding = sms_segments(text)
    return SmsText(text, segments, encoding, tuple(warnings))


def result_sms_csv(rows) -> str:
    """Bulk CSV for the school's own SMS provider.

    ``rows`` are dicts with ``student_id``, ``name`` and an
    :class:`SmsText` under ``sms`` (or a plain ``text``). The
    ``phone`` column is intentionally blank -- EduAssess does not
    store guardian phone numbers; the school fills it from its
    own records before uploading to its provider. Nothing is sent.
    """
    from .security import escape_csv_cell

    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([
        "student_id", "name", "phone", "message", "segments",
        "encoding", "warnings",
    ])
    for row in rows:
        sms = row.get("sms")
        if sms is None:
            text = str(row.get("text") or "")
            segments, encoding = sms_segments(text)
            sms = SmsText(text, segments, encoding)
        writer.writerow([
            escape_csv_cell(value) for value in (
                row.get("student_id", ""), row.get("name", ""), "",
                sms.text, sms.segments, sms.encoding,
                "; ".join(sms.warnings),
            )
        ])
    return buffer.getvalue()
