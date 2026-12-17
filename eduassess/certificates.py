"""Award certificates: print-ready HTML and zero-dependency PDF.

A certificate renders exactly what an :class:`~eduassess.awards.Award`
states -- label, criteria (rule plus denominator), rank and value --
for a named student, optionally with school branding, term/session
and a verification code supplied by the caller. Nothing is invented:
no signatory name, no date and no code appear unless passed in, and
the signature area is a blank line for the school to sign.

HTML output escapes every interpolated value and carries print CSS
(landscape A4). The PDF reuses the deterministic, latin-1-safe text
writer behind the report card (:func:`eduassess.pdf_report.
render_text_pdf`); characters outside latin-1 print as ``?`` rather
than failing, and the branding logo URL is never fetched.
"""
from __future__ import annotations

import html
from collections.abc import Mapping

from .awards import Award
from .branding import SchoolBranding, coerce_branding, school_header_html
from .pdf_report import render_text_pdf

_CERTIFICATE_CSS = (
    "body{font-family:serif;margin:2rem;text-align:center}"
    ".certificate{border:4px double #333;padding:2.5rem 3rem}"
    ".school-header img.school-logo{max-height:72px}"
    ".school-motto{margin:.2rem 0}.school-address{margin:.2rem 0}"
    "h1{margin:.4rem 0}.certificate-title{letter-spacing:.15em;"
    "text-transform:uppercase}"
    ".student-name{font-size:2rem;font-weight:bold;margin:1rem 0}"
    ".award-label{font-size:1.4rem;font-weight:bold;margin:.6rem 0}"
    ".criteria{max-width:42rem;margin:.6rem auto}"
    ".meta{margin:.4rem 0}.verification{font-family:monospace}"
    ".signature{margin-top:3rem}.signature-line{display:inline-block;"
    "border-top:1px solid #333;min-width:14rem;padding-top:.3rem}"
    "@media print{body{margin:0}.certificate{border-width:3px}}"
    "@page{size:A4 landscape;margin:12mm}"
)


def _coerce_award(award) -> Award:
    """Accept an Award or a dict with its fields (e.g. Award.to_dict())."""
    if isinstance(award, Award):
        return award
    if isinstance(award, Mapping):
        try:
            return Award(
                kind=award["kind"],
                student_id=award["student_id"],
                label=award["label"],
                value=award["value"],
                rank=award["rank"],
                criteria=award["criteria"],
                subject=award.get("subject", ""),
                note=award.get("note", ""),
            )
        except KeyError as exc:
            raise ValueError(
                "award dicts need kind, student_id, label, value, "
                "rank and criteria"
            ) from exc
    raise TypeError("award must be an Award or a dict of its fields")


def _clean_text(value: object, label: str, *, required: bool = False) -> str:
    if value is None:
        if required:
            raise ValueError(f"{label} must be a non-empty string")
        return ""
    if not isinstance(value, str):
        raise TypeError(f"{label} must be a string")
    cleaned = " ".join(value.split())
    if required and not cleaned:
        raise ValueError(f"{label} must be a non-empty string")
    return cleaned


def _printed_code(verification_code) -> str:
    """Explicit code string, or '' when None/False/blank (never minted
    here -- a certificate code must come from the caller's records)."""
    if verification_code is None or verification_code is False:
        return ""
    if isinstance(verification_code, str):
        return verification_code.strip()
    raise TypeError("verification_code must be a string, False or None")


def _fmt_value(value: float) -> str:
    if float(value) == int(value):
        return str(int(value))
    return f"{value:.2f}".rstrip("0").rstrip(".")


def _prepare(award, student_name, branding, school_name, term, session,
             verification_code, date_text):
    award_obj = _coerce_award(award)
    name = _clean_text(student_name, "student_name", required=True)
    branding_obj = coerce_branding(branding)
    fallback = _clean_text(school_name, "school_name") or "School"
    school = (branding_obj.name if branding_obj is not None else "") or fallback
    period = " · ".join(
        part for part in (
            _clean_text(term, "term"), _clean_text(session, "session"),
        ) if part
    )
    return {
        "award": award_obj,
        "student_name": name,
        "branding": branding_obj,
        "school_name": school,
        "period": period,
        "code": _printed_code(verification_code),
        "date_text": _clean_text(date_text, "date_text"),
    }


def render_certificate_html(award, student_name: str,
                            branding: SchoolBranding | dict | None = None,
                            *, school_name: str = "School",
                            term: str = "", session: str = "",
                            verification_code: str | bool | None = None,
                            date_text: str = "") -> str:
    """Render one award certificate as print-ready HTML.

    ``award`` is an :class:`~eduassess.awards.Award` (or its
    ``to_dict()``); ``student_name`` is the name to print (the award
    itself carries only the student ID). ``branding`` (a
    :class:`~eduassess.branding.SchoolBranding` or dict) adds the
    school header and primary-colour border; its name takes
    precedence over ``school_name``. ``term``/``session`` print as
    one period line when given. ``verification_code`` prints exactly
    as supplied when a non-empty string; ``None``/``False``/``""``
    omit the line (no code is minted here). ``date_text`` prints
    beside the blank signature line when given. Every value is
    HTML-escaped.
    """
    ctx = _prepare(award, student_name, branding, school_name, term,
                   session, verification_code, date_text)
    award_obj = ctx["award"]
    branding_obj = ctx["branding"]
    colour = branding_obj.primary_colour if branding_obj is not None else "#333333"
    period_html = (
        f'\n<p class="meta">{html.escape(ctx["period"])}</p>'
        if ctx["period"] else ""
    )
    note_html = (
        f'\n<p class="meta">{html.escape(award_obj.note)}</p>'
        if award_obj.note else ""
    )
    code_html = (
        f'\n<p class="meta verification">Verification code: '
        f'{html.escape(ctx["code"])}</p>'
        if ctx["code"] else ""
    )
    date_html = (
        f'<p class="meta">{html.escape(ctx["date_text"])}</p>'
        if ctx["date_text"] else ""
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Certificate - {html.escape(ctx["student_name"])}</title>
<style>{_CERTIFICATE_CSS}
.certificate{{border-color:{colour}}}</style></head>
<body><div class="certificate">
{school_header_html(branding_obj, ctx["school_name"])}
<h2 class="certificate-title">Certificate of Achievement</h2>
<p>This is to certify that</p>
<p class="student-name">{html.escape(ctx["student_name"])}</p>
<p>has been awarded</p>
<p class="award-label">{html.escape(award_obj.label)}</p>
<p class="criteria">{html.escape(award_obj.criteria)}</p>
<p class="meta">Rank: {award_obj.rank} &middot; Value: {_fmt_value(award_obj.value)}</p>{period_html}{note_html}{code_html}
<div class="signature">{date_html}<span class="signature-line">Head of School</span></div>
</div></body></html>"""


def render_certificate_pdf(award, student_name: str,
                           branding: SchoolBranding | dict | None = None,
                           *, school_name: str = "School",
                           term: str = "", session: str = "",
                           verification_code: str | bool | None = None,
                           date_text: str = "") -> bytes:
    """Render one award certificate as PDF bytes.

    Same arguments and honesty rules as
    :func:`render_certificate_html`. Uses the shared zero-dependency
    PDF text writer (Helvetica, latin-1 with ``?`` replacement,
    deterministic bytes); the branding motto/address print as text
    and the logo URL is ignored -- nothing is fetched.
    """
    ctx = _prepare(award, student_name, branding, school_name, term,
                   session, verification_code, date_text)
    award_obj = ctx["award"]
    branding_obj = ctx["branding"]
    lines: list[tuple[str, int, bool]] = [(ctx["school_name"], 20, True)]
    if branding_obj is not None and branding_obj.motto:
        lines.append((branding_obj.motto, 11, False))
    if branding_obj is not None and branding_obj.address:
        lines.append((branding_obj.address, 10, False))
    lines += [
        ("", 11, False),
        ("Certificate of Achievement", 18, True),
        ("This is to certify that", 12, False),
        (ctx["student_name"], 20, True),
        ("has been awarded", 12, False),
        (award_obj.label, 15, True),
        (award_obj.criteria, 11, False),
        (f"Rank: {award_obj.rank}    Value: {_fmt_value(award_obj.value)}",
         11, False),
    ]
    if ctx["period"]:
        lines.append((ctx["period"].replace("·", "-"), 11, False))
    if award_obj.note:
        lines.append((award_obj.note, 11, False))
    if ctx["code"]:
        lines.append((f"Verification code: {ctx['code']}", 11, False))
    lines.append(("", 11, False))
    if ctx["date_text"]:
        lines.append((ctx["date_text"], 11, False))
    lines.append(("___________________________", 11, False))
    lines.append(("Head of School", 11, False))
    return render_text_pdf(lines)
