"""v1.3: awards + certificates, grade-boundary simulator, class comparison.

Service functions plus the staff/API views for them. The coordinator
wires these views in ``urls.py`` (``awards``, ``award_certificate``,
``award_certificate_pdf``, ``award_certificates_zip``,
``grade_simulator``, ``api_grade_simulator``, ``class_comparison``,
``class_comparison_csv``); this module imports the shared view
decorators/helpers from ``.views`` -- ``views`` does not import this
module, so there is no cycle as long as it stays that way.

Rules that matter:

* Award selection, simulation maths and certificate rendering come
  from the framework-free core (``eduassess.awards`` /
  ``eduassess.simulator`` / ``eduassess.certificates``) when it is
  present, imported inside the functions so this layer still works
  against an older core checkout. Each integration point has a
  local fallback with the same semantics (ties included, criteria
  stating the denominator, late counting as attended but flagged),
  used only when the core module/function is absent or rejects the
  input shape; the returned dicts say which source produced them
  (``"source": "core" | "local"``) so nothing is silently faked.
* Denominators are stated everywhere: students with recorded
  scores for average/subject awards, students with averages in both
  terms for most-improved, recorded register days for attendance,
  subject scores for the simulator, and per-class student/record
  counts for the comparison. Students with no scores in the period
  never enter an average denominator as a fabricated 0.
* The simulator writes nothing -- no settings, scores or audit
  rows. Applying a previewed change stays on the school-settings
  page, which the simulator links to.
* Certificates are only issued for awards the current data
  actually produces: the download endpoints recompute the class
  awards and match the requested kind/student/label, so a forged
  URL cannot mint a certificate for an award nobody won. The
  verification code is derived from the award facts and the same
  secret as report codes (``services.verification_secret``); it is
  printed on the certificate and never stored.
* Teacher scope (v1.1, opt-in): awards/certificates require access
  to the class; the simulator and comparison only include assigned
  classes for scoped staff. ``None``/string actors (system/API-key
  callers) are unaffected, matching the rest of the layer.
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import html
import io
import math
import re
import zipfile

from django.contrib import messages
from django.db.models import Count
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.views.decorators.http import require_POST

from . import services
from .models import AttendanceRecord, SchoolClass, Student
from .views import (
    _api_params, _branding, _forbidden_html, _forbidden_json,
    _school_name, _scope_user, _session_from, _term_from,
    api_auth_required, api_staff_required, staff_required,
)

__all__ = [
    "compute_awards", "certificate_code", "render_award_certificate_html",
    "render_award_certificate_pdf", "build_certificates_zip",
    "simulate_grades", "parse_proposed_bands", "class_comparison",
    "comparison_csv_text", "awards_page", "award_certificate",
    "award_certificate_pdf", "award_certificates_zip",
    "grade_simulator_page", "api_grade_simulator",
    "class_comparison_page", "class_comparison_csv",
]

_SCOPE_MESSAGE = (
    "Teacher scope: this class/student is not assigned to you. "
    "Ask an approver to assign it if you need access."
)

SMALL_COHORT_THRESHOLD = 10


def _resolve_class(school_class):
    if isinstance(school_class, SchoolClass):
        return school_class
    row = SchoolClass.objects.filter(pk=school_class).first() \
        if str(school_class).strip().isdigit() else None
    if row is None:
        raise ValueError(f"unknown school class: {school_class!r}")
    return row


def _check_class_scope(actor, school_class):
    if not services.can_access_class(actor, school_class.pk):
        raise PermissionError(_SCOPE_MESSAGE)


def _pass_mark():
    try:
        return float(services.promotion_rules().pass_mark)
    except Exception:
        return 40.0


# ---------------------------------------------------------------------------
# Awards
# ---------------------------------------------------------------------------

def _previous_period(term, session, previous_term=None,
                     previous_session=None):
    """(previous_term, previous_session) or ``(None, None)``.

    Explicit values win. Otherwise ``Term N`` (N > 1) infers
    ``Term N-1`` in the same session; anything else (Term 1, custom
    labels) cannot be inferred honestly -- the school's term count
    and session naming are theirs -- so most-improved stays empty
    until staff pass the previous period explicitly.
    """
    if previous_term:
        return (
            services.normalise_term(previous_term),
            services.normalise_session(
                previous_session if previous_session is not None
                else session),
        )
    match = re.fullmatch(r"Term\s+(\d+)", term or "", re.IGNORECASE)
    if match and int(match.group(1)) > 1:
        return f"Term {int(match.group(1)) - 1}", session
    return None, None


def _award_dict(award, students_by_id):
    """Core/local award -> JSON-ready dict enriched with the student."""
    if hasattr(award, "to_dict"):
        data = dict(award.to_dict())
    elif isinstance(award, dict):
        data = dict(award)
    else:
        data = {
            "kind": award.kind,
            "student_id": award.student_id,
            "label": award.label,
            "value": award.value,
            "rank": award.rank,
            "criteria": award.criteria,
            "subject": getattr(award, "subject", ""),
            "note": getattr(award, "note", ""),
        }
    student = students_by_id.get(data["student_id"])
    data["student_pk"] = student.pk if student is not None else None
    data["name"] = student.full_name if student is not None else ""
    data["class_id"] = (
        student.school_class_id if student is not None else None)
    data["class_name"] = (
        student.school_class.name
        if student is not None and student.school_class_id else ""
    )
    return data


def _local_ranked(rows, n):
    """(student_id, value, rank) top-n with cutoff ties (core rule)."""
    ordered = sorted(rows, key=lambda row: (-row[1], row[0]))
    if not ordered:
        return []
    cutoff = ordered[min(n, len(ordered)) - 1][1]
    included = [row for row in ordered if row[1] >= cutoff]
    result = []
    for index, (student_id, value) in enumerate(included):
        if index and value == included[index - 1][1]:
            rank = result[-1][2]
        else:
            rank = index + 1
        result.append((student_id, value, rank))
    return result


def _local_overall_top(averages, n):
    total = len(averages)
    return [
        {
            "kind": "overall_top", "student_id": student_id,
            "label": f"Overall Top {n}", "value": value, "rank": rank,
            "criteria": (
                f"Ranked {rank} of {total} student(s) by term "
                f"average ({value:.2f}); top {n} awarded, ties at "
                "the cutoff included."
            ),
            "subject": "", "note": "",
        }
        for student_id, value, rank in _local_ranked(
            list(averages.items()), n)
    ]


def _local_subject_best(entries):
    grouped = {}
    for entry in entries:
        grouped.setdefault(entry["subject"], []).append(
            (entry["student_id"], entry["score"]))
    result = {}
    for subject in sorted(grouped):
        rows = grouped[subject]
        best = max(score for _sid, score in rows)
        result[subject] = [
            {
                "kind": "subject_best", "student_id": student_id,
                "label": f"Best in {subject}", "value": best,
                "rank": 1,
                "criteria": (
                    f"Highest {subject} score ({best:.2f}) among "
                    f"{len(rows)} recorded score(s); ties included."
                ),
                "subject": subject, "note": "",
            }
            for student_id, score in sorted(rows) if score == best
        ]
    return result


def _local_most_improved(previous, current, n):
    both = set(previous) & set(current)
    deltas = {
        sid: round(current[sid] - previous[sid], 2) for sid in both
    }
    deltas = {sid: d for sid, d in deltas.items() if d > 0}
    return [
        {
            "kind": "most_improved", "student_id": student_id,
            "label": "Most Improved", "value": delta, "rank": rank,
            "criteria": (
                f"Average rose from {previous[student_id]:.2f} to "
                f"{current[student_id]:.2f} (+{delta:.2f} points), "
                f"ranked {rank} by improvement among {len(both)} "
                "student(s) with averages in both terms; only "
                "positive improvement awarded, ties at the cutoff "
                "included."
            ),
            "subject": "", "note": "",
        }
        for student_id, delta, rank in _local_ranked(
            list(deltas.items()), n)
    ]


def _local_perfect_attendance(records):
    awards = []
    for record in sorted(records, key=lambda r: r["student_id"]):
        total = sum(record[key] for key in
                    ("present", "late", "absent", "excused"))
        if total <= 0 or record["absent"] or record["excused"]:
            continue
        awards.append({
            "kind": "perfect_attendance",
            "student_id": record["student_id"],
            "label": "Perfect Attendance", "value": 100.0, "rank": 1,
            "criteria": (
                f"Attended all {total} of {total} recorded school "
                f"day(s) (present {record['present']}, late "
                f"{record['late']}, absent 0, excused 0); late "
                "counts as attended but is flagged."
            ),
            "subject": "",
            "note": (
                f"Includes {record['late']} late arrival(s); late "
                "counts as attended." if record["late"] else ""
            ),
        })
    return awards


def _core_awards(averages, entries, previous_averages, attendance, top_n):
    """Award sections via ``eduassess.awards``; raises if unavailable."""
    from eduassess.awards import (
        most_improved, overall_top, perfect_attendance, subject_best,
    )

    overall = overall_top(
        [{"student_id": sid, "average": avg}
         for sid, avg in averages.items()],
        n=top_n,
    )
    by_subject = subject_best(entries)
    improved = (
        most_improved(
            [{"student_id": sid, "average": avg}
             for sid, avg in previous_averages.items()],
            [{"student_id": sid, "average": avg}
             for sid, avg in averages.items()],
            n=top_n,
        )
        if previous_averages is not None else []
    )
    perfect = perfect_attendance(attendance)
    return overall, by_subject, improved, perfect


def compute_awards(school_class, term, session, top_n=3,
                   previous_term=None, previous_session=None,
                   actor=None) -> dict:
    """All award sections for one class/term/session.

    Returns ``{class_id, class_name, term, session, top_n, source,
    previous_term, previous_session, denominators, sections}`` where
    each section is ``{kind, title, criteria, denominator, awards}``
    and each award carries kind/student/label/value/rank/criteria
    (criteria states its own denominator; ties are included, so a
    section may hold more awards than ``top_n``).
    """
    school_class = _resolve_class(school_class)
    _check_class_scope(actor, school_class)
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    try:
        top_n = int(top_n)
    except (TypeError, ValueError):
        raise ValueError("top_n must be a positive whole number") from None
    if top_n < 1:
        raise ValueError("top_n must be a positive whole number")

    students = list(
        Student.objects.filter(school_class=school_class, is_active=True)
        .select_related("school_class")
    )
    students_by_id = {s.student_id: s for s in students}

    results = services.ranked_results(
        term, school_class_id=school_class.pk, session=session)
    scored = [r for r in results if r.subjects]
    averages = {r.student_id: r.average for r in scored}
    entries = [
        {"student_id": r.student_id, "subject": s.subject,
         "score": s.total}
        for r in scored for s in r.subjects
    ]
    subject_denominators = {}
    for entry in entries:
        subject_denominators[entry["subject"]] = (
            subject_denominators.get(entry["subject"], 0) + 1)

    prev_term, prev_session = _previous_period(
        term, session, previous_term, previous_session)
    previous_averages = None
    both_terms = 0
    if prev_term is not None:
        previous_results = services.ranked_results(
            prev_term, school_class_id=school_class.pk,
            session=prev_session)
        previous_averages = {
            r.student_id: r.average for r in previous_results if r.subjects
        }
        both_terms = len(set(previous_averages) & set(averages))

    attendance_counts = {}
    for row in AttendanceRecord.objects.filter(
        student__school_class=school_class, student__is_active=True,
        term=term, session=session,
    ).values("student__student_id", "status").annotate(n=Count("id")):
        counts = attendance_counts.setdefault(
            row["student__student_id"],
            {"student_id": row["student__student_id"], "present": 0,
             "late": 0, "absent": 0, "excused": 0},
        )
        if row["status"] in counts:
            counts[row["status"]] = row["n"]
    attendance = list(attendance_counts.values())
    register_days = sum(
        sum(c[key] for key in ("present", "late", "absent", "excused"))
        for c in attendance
    )

    source = "core"
    try:
        overall, by_subject, improved, perfect = _core_awards(
            averages, entries, previous_averages, attendance, top_n)
    except Exception:
        # Older core checkout (no eduassess.awards) or a core shape
        # change: same rules, computed locally, and labelled so.
        source = "local"
        overall = _local_overall_top(averages, top_n)
        by_subject = _local_subject_best(entries)
        improved = (
            _local_most_improved(previous_averages, averages, top_n)
            if previous_averages is not None else []
        )
        perfect = _local_perfect_attendance(attendance)

    def section(kind, title, criteria, denominator, awards):
        return {
            "kind": kind,
            "title": title,
            "criteria": criteria,
            "denominator": denominator,
            "awards": [
                _award_dict(award, students_by_id) for award in awards
            ],
        }

    subject_awards = [
        award
        for subject in sorted(by_subject)
        for award in by_subject[subject]
    ]
    if prev_term is None:
        improved_criteria = (
            "No previous term could be inferred for "
            f"{term!r}; pass previous_term (and previous_session) "
            "to award most-improved. Denominator: 0 student(s)."
        )
    else:
        improved_criteria = (
            f"Largest average increase from {prev_session} "
            f"{prev_term} to {session} {term}, top {top_n}, ties at "
            "the cutoff included, positive improvement only. "
            f"Denominator: {both_terms} student(s) with recorded "
            "scores in both terms."
        )
    sections = [
        section(
            "overall_top", f"Overall Top {top_n}",
            f"Highest term averages, top {top_n}, ties at the "
            f"cutoff included. Denominator: {len(averages)} "
            "student(s) with recorded scores this term (students "
            "with no scores are excluded, never averaged as 0).",
            len(averages), overall,
        ),
        section(
            "subject_best", "Best in Subject",
            "Highest recorded score in each subject; every student "
            "tied at the top wins. Denominators (recorded scores "
            "per subject): " + (
                ", ".join(
                    f"{subject} {subject_denominators[subject]}"
                    for subject in sorted(subject_denominators)
                ) or "none"
            ) + ".",
            sum(subject_denominators.values()), subject_awards,
        ),
        section(
            "most_improved", "Most Improved", improved_criteria,
            both_terms, improved,
        ),
        section(
            "perfect_attendance", "Perfect Attendance",
            "Attended every recorded register day (present or late; "
            "absent and excused days break it, late is flagged on "
            f"the award). Denominator: {len(attendance)} student(s) "
            f"with register records, {register_days} recorded "
            "student-day(s) this term.",
            len(attendance), perfect,
        ),
    ]
    return {
        "class_id": school_class.pk,
        "class_name": str(school_class),
        "term": term,
        "session": session,
        "top_n": top_n,
        "source": source,
        "previous_term": prev_term,
        "previous_session": prev_session,
        "denominators": {
            "students_in_class": len(students),
            "students_with_scores": len(averages),
            "subject_scores": len(entries),
            "students_both_terms": both_terms,
            "students_with_register": len(attendance),
            "register_student_days": register_days,
        },
        "sections": sections,
    }


def _all_awards(awards_data):
    return [
        award
        for section in awards_data["sections"]
        for award in section["awards"]
    ]


def _find_award(awards_data, kind, student_id, label):
    for award in _all_awards(awards_data):
        if (
            award["kind"] == kind
            and award["student_id"] == student_id
            and award["label"] == label
        ):
            return award
    return None


# ---------------------------------------------------------------------------
# Certificates
# ---------------------------------------------------------------------------

_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def certificate_code(award, term, session) -> str:
    """Verification code for one award certificate (never stored).

    HMAC-SHA256 over the award facts with the report-code secret
    when one is configured, plain SHA-256 otherwise (a
    tamper-evident checksum, exactly as report codes describe
    themselves). Grouped ``EA-XXXX-XXXX-XXXX`` like report codes.
    """
    payload = "|".join([
        "eduassess-certificate/v1",
        str(award.get("kind", "")),
        str(award.get("student_id", "")),
        str(award.get("label", "")),
        f"{float(award.get('value', 0)):.2f}",
        str(award.get("rank", "")),
        services.normalise_term(term),
        services.normalise_session(session),
    ]).encode("utf-8")
    secret = None
    try:
        secret = services.verification_secret()
    except Exception:
        secret = None
    if secret:
        digest = hmac.new(
            str(secret).encode("utf-8"), payload, hashlib.sha256,
        ).digest()
    else:
        digest = hashlib.sha256(payload).digest()
    number = int.from_bytes(digest[:8], "big")
    symbols = []
    for _ in range(12):
        symbols.append(_CODE_ALPHABET[number % 32])
        number //= 32
    text = "".join(reversed(symbols))
    return f"EA-{text[0:4]}-{text[4:8]}-{text[8:12]}"


def _certificate_lines(award, term, session, code):
    period = " · ".join(p for p in (session, term) if p)
    lines = [
        _school_name(),
        "Certificate of Achievement",
        award.get("name") or award["student_id"],
        award["label"],
    ]
    if period:
        lines.append(period)
    lines.append(award["criteria"])
    if award.get("note"):
        lines.append(award["note"])
    lines.append(f"Verification code: {code}")
    return lines


def render_award_certificate_html(award, term, session) -> str:
    """Certificate HTML via the core renderer, local fallback."""
    code = certificate_code(award, term, session)
    try:
        from eduassess.certificates import render_certificate_html

        rendered = render_certificate_html(
            award, award.get("name") or award["student_id"],
            branding=_branding(), school_name=_school_name(),
            term=term, session=session, verification_code=code,
        )
        if isinstance(rendered, str) and rendered.strip():
            if code not in rendered:
                rendered += (
                    f"<p>Verification code: {html.escape(code)}</p>")
            return rendered
    except Exception:
        pass
    branding = _branding()
    colour = (
        branding.primary_colour if branding is not None
        else "#1a5276"
    )
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", colour or ""):
        colour = "#1a5276"
    lines = _certificate_lines(award, term, session, code)
    body = "\n".join(
        f"<p>{html.escape(line)}</p>" for line in lines)
    return (
        "<!DOCTYPE html>\n<html lang=\"en\"><head><meta charset="
        f"\"utf-8\"><title>{html.escape(award['label'])} certificate"
        "</title></head><body style=\"font-family:sans-serif;"
        f"border:6px solid {colour};padding:3rem;text-align:center\">"
        f"{body}</body></html>"
    )


def _local_certificate_pdf(award, term, session, code) -> bytes:
    """Minimal one-page PDF (fallback when the core renderer is absent)."""
    def esc(text):
        return (
            str(text).encode("latin-1", "replace").decode("latin-1")
            .replace("\\", "\\\\").replace("(", "\\(")
            .replace(")", "\\)")
        )

    lines = _certificate_lines(award, term, session, code)
    wrapped = []
    for line in lines:
        while len(line) > 88:
            cut = line.rfind(" ", 0, 88)
            if cut <= 0:
                cut = 88
            wrapped.append(line[:cut])
            line = line[cut:].strip()
        wrapped.append(line)
    stream = ["BT /F1 16 Tf 72 760 Td"]
    for index, line in enumerate(wrapped):
        if index:
            stream.append("0 -28 Td")
        stream.append(f"({esc(line)}) Tj")
    stream.append("ET")
    content = "\n".join(stream).encode("latin-1", "replace")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(content)).encode() + b" >>\nstream\n"
        + content + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf += f"{index} 0 obj\n".encode() + obj + b"\nendobj\n"
    xref = len(pdf)
    pdf += f"xref\n0 {len(objects) + 1}\n".encode()
    pdf += b"0000000000 65535 f \n"
    for offset in offsets:
        pdf += f"{offset:010d} 00000 n \n".encode()
    pdf += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n"
    ).encode()
    return bytes(pdf)


def render_award_certificate_pdf(award, term, session) -> bytes:
    """Certificate PDF via the core renderer, local fallback."""
    code = certificate_code(award, term, session)
    try:
        from eduassess.certificates import render_certificate_pdf

        rendered = render_certificate_pdf(
            award, award.get("name") or award["student_id"],
            branding=_branding(), school_name=_school_name(),
            term=term, session=session, verification_code=code,
        )
        if isinstance(rendered, str):
            rendered = rendered.encode("utf-8")
        if rendered:
            return bytes(rendered)
    except Exception:
        pass
    return _local_certificate_pdf(award, term, session, code)


def _safe_filename(text):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(text)).strip("-.")
    return cleaned or "certificate"


def build_certificates_zip(awards_data) -> bytes:
    """ZIP of one certificate PDF per award, plus a manifest.

    The manifest lists every award with its criteria/denominator
    and verification code; a class with no awards gets a
    manifest-only ZIP saying so, never fabricated certificates.
    """
    term, session = awards_data["term"], awards_data["session"]
    awards = _all_awards(awards_data)
    manifest = [
        f"Award certificates: {awards_data['class_name']}, "
        f"{session} {term}".strip(),
        f"Awards: {len(awards)}",
        "",
    ]
    buffer = io.BytesIO()
    used = set()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for award in awards:
            code = certificate_code(award, term, session)
            filename = _safe_filename(
                f"{award['student_id']}-{award['label']}") + ".pdf"
            base, counter = filename, 2
            while filename in used:
                filename = f"{base[:-4]}-{counter}.pdf"
                counter += 1
            used.add(filename)
            archive.writestr(
                filename,
                render_award_certificate_pdf(award, term, session),
            )
            manifest.append(
                f"{filename}: {award['name']} "
                f"({award['student_id']}) - {award['label']} "
                f"(rank {award['rank']}, value {award['value']}). "
                f"{award['criteria']} Verification code: {code}"
            )
        if not awards:
            manifest.append(
                "No awards were produced by the recorded data for "
                "this class/period, so no certificates are included."
            )
        archive.writestr("manifest.txt", "\n".join(manifest) + "\n")
    return buffer.getvalue()


# ---------------------------------------------------------------------------
# Grade-boundary / weight simulator (writes nothing)
# ---------------------------------------------------------------------------

def parse_proposed_bands(raw):
    """Proposed bands from JSON, ``label,min,max`` lines, or a list.

    Returns validated ``[{label, minimum, maximum}, ...]`` via the
    school-settings band rules, or ``None`` when nothing was given.
    """
    if raw is None or raw == "" or raw == []:
        return None
    value = raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        if text.startswith("["):
            import json

            try:
                value = json.loads(text)
            except ValueError:
                raise ValueError(
                    "proposed bands must be JSON like "
                    '[{"label": "A", "minimum": 70, "maximum": 100}] '
                    "or one 'label,minimum,maximum' band per line"
                ) from None
        else:
            value = []
            for line in text.splitlines():
                line = line.strip()
                if not line:
                    continue
                parts = [part.strip() for part in line.split(",")]
                if len(parts) != 3:
                    raise ValueError(
                        f"band line {line!r} must be "
                        "'label,minimum,maximum'"
                    )
                try:
                    value.append({
                        "label": parts[0],
                        "minimum": float(parts[1]),
                        "maximum": float(parts[2]),
                    })
                except ValueError:
                    raise ValueError(
                        f"band line {line!r} has non-numeric bounds"
                    ) from None
    bands = services.validate_grade_bands(value)
    if not bands:
        return None
    if len(bands) < 2:
        raise ValueError("propose at least two grade bands")
    return bands


def _grade_label(total, bands):
    for band in bands:
        if band["minimum"] <= total <= band["maximum"]:
            return band["label"]
    raise ValueError(
        f"no grade band covers total {total}; check the proposed "
        "bands for gaps"
    )


def _local_simulation(current_totals, proposed_totals, current_bands,
                      proposed_bands, pass_mark):
    def side(totals, bands):
        distribution = {band["label"]: 0 for band in bands}
        grades = []
        passed = 0
        for total in totals:
            grade = _grade_label(total, bands)
            grades.append(grade)
            distribution[grade] += 1
            passed += 1 if total >= pass_mark else 0
        rate = (
            round(passed / len(totals) * 100.0, 2) if totals else 0.0)
        mean = (
            round(sum(totals) / len(totals), 2) if totals else 0.0)
        return distribution, passed, rate, mean, grades

    c_dist, c_pass, c_rate, c_mean, c_grades = side(
        current_totals, current_bands)
    p_dist, p_pass, p_rate, p_mean, p_grades = side(
        proposed_totals, proposed_bands)
    return {
        "total_students": len(current_totals),
        "current_distribution": c_dist,
        "proposed_distribution": p_dist,
        "current_pass_count": c_pass,
        "proposed_pass_count": p_pass,
        "current_pass_rate": c_rate,
        "proposed_pass_rate": p_rate,
        "pass_rate_delta": round(p_rate - c_rate, 2),
        "changed_count": sum(
            1 for a, b in zip(c_grades, p_grades) if a != b),
        "pass_mark": pass_mark,
        "current_mean": c_mean,
        "proposed_mean": p_mean,
    }


def _core_simulation(score_rows, current_totals, proposed_totals,
                     current_bands, proposed_bands, current_weights,
                     proposed_weights, bands_changed, weights_changed,
                     pass_mark):
    """Simulation via ``eduassess.simulator``; raises if unavailable.

    Bands-only and weights-only previews map directly onto the two
    core functions. When both change, the current side comes from
    ``simulate_grade_boundaries`` (current totals, current bands)
    and the proposed side from ``simulate_weights`` graded under the
    proposed bands; ``changed_count`` is then counted locally from
    the two total lists. ``simulate_weights`` takes one CA/exam
    maximum pair, so weights previews with mixed per-score maximums
    raise here and the caller falls back to the local maths.
    """
    from eduassess.simulator import (
        simulate_grade_boundaries, simulate_weights,
    )

    def as_dict(result):
        data = result.to_dict() if hasattr(result, "to_dict") else dict(
            result)
        for key in ("current_totals", "proposed_totals"):
            data.pop(key, None)
        return data

    if bands_changed and not weights_changed:
        return as_dict(simulate_grade_boundaries(
            current_totals, current_bands, proposed_bands,
            pass_mark=pass_mark,
        ))
    ca_maxes = {row[2] for row in score_rows}
    exam_maxes = {row[3] for row in score_rows}
    if len(ca_maxes) > 1 or len(exam_maxes) > 1:
        raise ValueError("mixed score maximums")
    weights_result = simulate_weights(
        [row[0] for row in score_rows],
        [row[1] for row in score_rows],
        current_weights, proposed_weights,
        proposed_bands if bands_changed else current_bands,
        pass_mark=pass_mark,
        ca_max=ca_maxes.pop() if ca_maxes else 100.0,
        exam_max=exam_maxes.pop() if exam_maxes else 100.0,
    )
    if not bands_changed:
        return as_dict(weights_result)
    boundaries_result = simulate_grade_boundaries(
        current_totals, current_bands, proposed_bands,
        pass_mark=pass_mark,
    )
    current = as_dict(boundaries_result)
    proposed = as_dict(weights_result)
    merged = dict(proposed)
    for key in ("current_distribution", "current_pass_count",
                "current_pass_rate", "current_mean"):
        merged[key] = current[key]
    merged["pass_rate_delta"] = round(
        merged["proposed_pass_rate"] - merged["current_pass_rate"], 2)
    merged["changed_count"] = sum(
        1 for current_total, proposed_total
        in zip(current_totals, proposed_totals)
        if _grade_label(current_total, current_bands)
        != _grade_label(proposed_total, proposed_bands)
    )
    return merged


def simulate_grades(term, session, school_class_id=None,
                    proposed_bands=None, ca_weight=None,
                    exam_weight=None, actor=None) -> dict:
    """Preview distribution + pass rate under proposed bands/weights.

    Writes nothing. The cohort is every recorded subject score for
    active students in the period (optionally one class; scoped
    staff only see assigned classes), respecting subject
    registrations exactly as results do. Denominators: subject
    scores for distributions/pass rates, students for the cohort
    size. Pass means a subject total at or above the configured
    promotion pass mark.
    """
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    effective = services.effective_school_settings()
    current_bands = effective["grade_bands"]
    current_weights = {
        "ca_weight": effective["ca_weight"],
        "exam_weight": effective["exam_weight"],
    }
    proposed_bands = parse_proposed_bands(proposed_bands) \
        if not isinstance(proposed_bands, list) or (
            proposed_bands and isinstance(proposed_bands[0], dict)
        ) else services.validate_grade_bands(proposed_bands)
    bands_changed = bool(proposed_bands) and proposed_bands != current_bands
    effective_proposed_bands = proposed_bands or current_bands

    def _weight(value, label):
        if value is None or value == "":
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label} must be a number") from None
        if not math.isfinite(number) or not 0 <= number <= 100:
            raise ValueError(f"{label} must be within 0..100")
        return number

    proposed_ca = _weight(ca_weight, "CA weight")
    proposed_exam = _weight(exam_weight, "exam weight")
    if proposed_ca is None and proposed_exam is not None:
        proposed_ca = 100.0 - proposed_exam
    if proposed_exam is None and proposed_ca is not None:
        proposed_exam = 100.0 - proposed_ca
    if proposed_ca is None:
        proposed_weights = dict(current_weights)
    else:
        if abs(proposed_ca + proposed_exam - 100.0) > 1e-9:
            raise ValueError("CA weight + exam weight must equal 100")
        proposed_weights = {
            "ca_weight": proposed_ca, "exam_weight": proposed_exam}
    weights_changed = proposed_weights != current_weights

    students = services.scoped_students_qs(actor).filter(is_active=True)
    if school_class_id:
        if not services.can_access_class(actor, school_class_id):
            raise PermissionError(_SCOPE_MESSAGE)
        students = students.filter(school_class_id=school_class_id)
    score_rows = []  # (ca, exam, ca_max, exam_max)
    student_count = 0
    for student in students.select_related("school_class"):
        core_student = services.student_to_core(student, term, session)
        if core_student.scores:
            student_count += 1
        for score in core_student.scores:
            score_rows.append((
                score.ca_score, score.exam_score,
                score.ca_max, score.exam_max,
            ))

    def total(row, weights):
        ca, exam, ca_max, exam_max = row
        return round(
            ca / ca_max * weights["ca_weight"]
            + exam / exam_max * weights["exam_weight"],
            2,
        )

    current_totals = [total(row, current_weights) for row in score_rows]
    proposed_totals = [total(row, proposed_weights) for row in score_rows]
    pass_mark = _pass_mark()

    source = "core"
    try:
        result = _core_simulation(
            score_rows, current_totals, proposed_totals, current_bands,
            effective_proposed_bands, current_weights, proposed_weights,
            bands_changed, weights_changed, pass_mark,
        )
    except Exception:
        source = "local"
        result = _local_simulation(
            current_totals, proposed_totals, current_bands,
            effective_proposed_bands, pass_mark,
        )
    labels = list(dict.fromkeys(
        [band["label"] for band in current_bands]
        + [band["label"] for band in effective_proposed_bands]
    ))
    result.update({
        "term": term,
        "session": session,
        "class_id": school_class_id,
        "source": source,
        "bands_changed": bands_changed,
        "weights_changed": weights_changed,
        "current_bands": current_bands,
        "proposed_bands": effective_proposed_bands,
        "current_weights": current_weights,
        "proposed_weights": proposed_weights,
        "denominators": {
            "subject_scores": len(score_rows),
            "students_with_scores": student_count,
        },
        "distribution_rows": [
            {
                "label": label,
                "current": result["current_distribution"].get(label, 0),
                "proposed": result["proposed_distribution"].get(
                    label, 0),
            }
            for label in labels
        ],
        "writes_nothing": True,
    })
    return result


# ---------------------------------------------------------------------------
# Class/arm comparison
# ---------------------------------------------------------------------------

def class_comparison(term, session, actor=None) -> dict:
    """Per-class averages/pass rates/subject heat data/attendance.

    Every figure carries its denominator; classes with fewer than
    ``SMALL_COHORT_THRESHOLD`` active students are flagged
    ``small_cohort`` so staff do not over-read them. Attendance
    comes from the daily register (present + late over recorded
    student-days). Scoped staff only see assigned classes.
    """
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    pass_mark = _pass_mark()
    classes = list(services.scoped_classes_qs(actor))
    rows = []
    all_subjects = set()
    for school_class in classes:
        results = services.ranked_results(
            term, school_class_id=school_class.pk, session=session)
        scored = [r for r in results if r.subjects]
        subject_totals = {}
        for result in scored:
            for subject in result.subjects:
                subject_totals.setdefault(subject.subject, []).append(
                    subject.total)
                all_subjects.add(subject.subject)
        subject_averages = {
            subject: {
                "average": round(sum(totals) / len(totals), 2),
                "students": len(totals),
            }
            for subject, totals in subject_totals.items()
        }
        passed = sum(1 for r in scored if r.average >= pass_mark)
        attendance = {"present": 0, "late": 0, "absent": 0,
                      "excused": 0}
        register_students = set()
        for row in AttendanceRecord.objects.filter(
            student__school_class=school_class, student__is_active=True,
            term=term, session=session,
        ).values("student_id", "status").annotate(n=Count("id")):
            register_students.add(row["student_id"])
            if row["status"] in attendance:
                attendance[row["status"]] += row["n"]
        recorded_days = sum(attendance.values())
        attended = attendance["present"] + attendance["late"]
        rows.append({
            "class_id": school_class.pk,
            "class_name": str(school_class),
            "students": len(results),
            "students_with_scores": len(scored),
            "small_cohort": len(results) < SMALL_COHORT_THRESHOLD,
            "average": (
                round(sum(r.average for r in scored) / len(scored), 2)
                if scored else None
            ),
            "pass_count": passed,
            "pass_rate": (
                round(passed / len(scored) * 100.0, 2) if scored
                else None
            ),
            "subject_averages": subject_averages,
            "attendance_rate": (
                round(attended / recorded_days * 100.0, 2)
                if recorded_days else None
            ),
            "attendance_attended_days": attended,
            "attendance_recorded_days": recorded_days,
            "attendance_students": len(register_students),
        })
    subjects = sorted(all_subjects)
    for row in rows:
        row["subject_cells"] = []
        for subject in subjects:
            cell = row["subject_averages"].get(subject)
            if cell is None:
                row["subject_cells"].append({
                    "subject": subject, "average": None,
                    "students": 0, "heat": "",
                })
            else:
                alpha = round(cell["average"] / 100.0 * 0.45, 3)
                row["subject_cells"].append({
                    "subject": subject,
                    "average": cell["average"],
                    "students": cell["students"],
                    # Heat is decoration only; the value and its
                    # denominator are the cell text.
                    "heat": f"background-color: rgba(26, 82, 118, {alpha})",
                })
    return {
        "term": term,
        "session": session,
        "pass_mark": pass_mark,
        "small_cohort_threshold": SMALL_COHORT_THRESHOLD,
        "subjects": subjects,
        "classes": rows,
    }


def comparison_csv_text(comparison) -> str:
    """Class comparison as CSV, denominators and flags included."""
    out = io.StringIO()
    writer = csv.writer(out)
    subjects = comparison["subjects"]
    header = [
        "class", "students", "students_with_scores", "small_cohort",
        "average", "pass_count", "pass_rate_percent",
        "attendance_rate_percent", "attendance_attended_days",
        "attendance_recorded_days", "attendance_students",
    ]
    for subject in subjects:
        header += [f"{subject} average", f"{subject} students"]
    writer.writerow([services._escape_csv_cell(h) for h in header])
    for row in comparison["classes"]:
        values = [
            row["class_name"], row["students"],
            row["students_with_scores"],
            "yes" if row["small_cohort"] else "no",
            "" if row["average"] is None else row["average"],
            row["pass_count"],
            "" if row["pass_rate"] is None else row["pass_rate"],
            "" if row["attendance_rate"] is None
            else row["attendance_rate"],
            row["attendance_attended_days"],
            row["attendance_recorded_days"],
            row["attendance_students"],
        ]
        for subject in subjects:
            cell = row["subject_averages"].get(subject)
            values += [
                "" if cell is None else cell["average"],
                0 if cell is None else cell["students"],
            ]
        writer.writerow(
            [services._escape_csv_cell(v) for v in values])
    return out.getvalue()


# ---------------------------------------------------------------------------
# Staff views: awards + certificates
# ---------------------------------------------------------------------------

def _awards_request_data(request, source="GET"):
    data = request.GET if source == "GET" else request.POST
    term = _term_from(request, source)
    session = _session_from(request, source)
    raw_class = (data.get("class_id") or "").strip()
    school_class = (
        SchoolClass.objects.filter(pk=int(raw_class)).first()
        if raw_class.isdigit() else None
    )
    raw_top = (data.get("top_n") or "3").strip()
    top_n = int(raw_top) if raw_top.isdigit() and int(raw_top) >= 1 else 3
    previous_term = (data.get("previous_term") or "").strip() or None
    previous_session = (data.get("previous_session") or "").strip()
    return {
        "term": term, "session": session, "school_class": school_class,
        "top_n": top_n, "previous_term": previous_term,
        "previous_session": previous_session or None,
    }


def _awards_for_request(request, source="GET"):
    """(awards_data, params); awards_data None when no class chosen."""
    params = _awards_request_data(request, source)
    if params["school_class"] is None:
        return None, params
    data = compute_awards(
        params["school_class"], params["term"], params["session"],
        top_n=params["top_n"], previous_term=params["previous_term"],
        previous_session=params["previous_session"],
        actor=_scope_user(request),
    )
    return data, params


@staff_required
def awards_page(request):
    """Awards for one class/term/session, with certificate links."""
    try:
        data, params = _awards_for_request(request)
    except PermissionError:
        return _forbidden_html()
    except ValueError as exc:
        messages.error(request, str(exc))
        data, params = None, _awards_request_data(request)
    return render(
        request,
        "eduassess_django/awards.html",
        {
            "term": params["term"],
            "session": params["session"],
            "classes": services.scoped_classes_qs(_scope_user(request)),
            "selected_class": params["school_class"],
            "top_n": params["top_n"],
            "previous_term": params["previous_term"] or "",
            "previous_session": params["previous_session"] or "",
            "awards_data": data,
        },
    )


def _certificate_award_or_404(request):
    """The recomputed award named by the query, or raise Http404.

    Certificates exist only for awards the recorded data produces;
    anything else (unknown class/kind/student/label, or an award
    that no longer holds) is a plain 404.
    """
    try:
        data, params = _awards_for_request(request)
    except PermissionError:
        return None, None, _forbidden_html()
    if data is None:
        raise Http404("Choose a class for the certificate.")
    award = _find_award(
        data,
        (request.GET.get("kind") or "").strip(),
        (request.GET.get("student_id") or "").strip(),
        (request.GET.get("label") or "").strip(),
    )
    if award is None:
        raise Http404(
            "That award is not produced by the recorded data for "
            "this class/period."
        )
    return award, params, None


@staff_required
def award_certificate(request):
    """GET awards/certificate/?class_id=&term=&session=&kind=&student_id=&label="""
    award, params, failure = _certificate_award_or_404(request)
    if failure is not None:
        return failure
    return HttpResponse(
        render_award_certificate_html(
            award, params["term"], params["session"]),
        content_type="text/html; charset=utf-8",
    )


@staff_required
def award_certificate_pdf(request):
    """GET awards/certificate.pdf?... -- same award, PDF download."""
    award, params, failure = _certificate_award_or_404(request)
    if failure is not None:
        return failure
    response = HttpResponse(
        render_award_certificate_pdf(
            award, params["term"], params["session"]),
        content_type="application/pdf",
    )
    filename = _safe_filename(
        f"certificate-{award['student_id']}-{award['label']}") + ".pdf"
    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"')
    return response


@staff_required
@require_POST
def award_certificates_zip(request):
    """POST awards/certificates.zip -- bulk certificates for the class."""
    try:
        data, params = _awards_for_request(request, "POST")
    except PermissionError:
        return _forbidden_html()
    if data is None:
        return HttpResponse(
            "Choose a class before downloading certificates.",
            status=400, content_type="text/plain; charset=utf-8",
        )
    response = HttpResponse(
        build_certificates_zip(data), content_type="application/zip")
    period = (
        f"{params['session']}-{params['term']}"
        if params["session"] else params["term"]
    )
    filename = _safe_filename(
        f"award-certificates-{data['class_name']}-{period}") + ".zip"
    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"')
    return response


# ---------------------------------------------------------------------------
# Staff views: simulator
# ---------------------------------------------------------------------------

def _simulator_inputs(request, source="GET"):
    data = request.GET if source == "GET" else request.POST
    raw_class = (data.get("class_id") or "").strip()
    return {
        "term": _term_from(request, source),
        "session": _session_from(request, source),
        "class_id": int(raw_class) if raw_class.isdigit() else None,
        "proposed_bands": data.get("proposed_bands", ""),
        "ca_weight": data.get("ca_weight", ""),
        "exam_weight": data.get("exam_weight", ""),
    }


@staff_required
def grade_simulator_page(request):
    """Preview proposed bands/weights; writes nothing.

    GET with proposed_bands (``label,minimum,maximum`` lines or
    JSON) and/or ca_weight/exam_weight shows the preview beside the
    current distribution/pass rate, with a link to the
    school-settings page where staff may apply the change.
    """
    inputs = _simulator_inputs(request)
    result = None
    error = None
    try:
        result = simulate_grades(
            inputs["term"], inputs["session"],
            school_class_id=inputs["class_id"],
            proposed_bands=inputs["proposed_bands"] or None,
            ca_weight=inputs["ca_weight"] or None,
            exam_weight=inputs["exam_weight"] or None,
            actor=_scope_user(request),
        )
    except PermissionError:
        return _forbidden_html()
    except ValueError as exc:
        error = str(exc)
        messages.error(request, error)
    bands_text = inputs["proposed_bands"]
    if not bands_text and result is not None:
        bands_text = "\n".join(
            f"{band['label']},{band['minimum']:g},{band['maximum']:g}"
            for band in result["current_bands"]
        )
    return render(
        request,
        "eduassess_django/simulator.html",
        {
            "term": inputs["term"],
            "session": inputs["session"],
            "classes": services.scoped_classes_qs(_scope_user(request)),
            "selected_class_id": inputs["class_id"],
            "proposed_bands_text": bands_text,
            "ca_weight": inputs["ca_weight"],
            "exam_weight": inputs["exam_weight"],
            "result": result,
            "error": error,
        },
    )


@api_staff_required
@api_auth_required("read")
def api_grade_simulator(request):
    """GET/POST api/simulator/ -- preview only, writes nothing.

    Parameters: ``term``, ``session``, ``class_id``,
    ``proposed_bands`` (JSON list or ``label,min,max`` lines),
    ``ca_weight``, ``exam_weight``. Staff session or read/generate
    API key; teacher-scope applies to staff sessions.
    """
    params = _api_params(request) if request.method == "POST" else {}
    merged = dict(request.GET.items())
    merged.update(params)
    raw_class = str(merged.get("class_id") or "").strip()
    try:
        result = simulate_grades(
            merged.get("term"), merged.get("session", ""),
            school_class_id=int(raw_class) if raw_class.isdigit()
            else None,
            proposed_bands=merged.get("proposed_bands") or None,
            ca_weight=merged.get("ca_weight") or None,
            exam_weight=merged.get("exam_weight") or None,
            actor=_scope_user(request),
        )
    except PermissionError:
        return _forbidden_json()
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"simulation": result})


# ---------------------------------------------------------------------------
# Staff views: class comparison
# ---------------------------------------------------------------------------

@staff_required
def class_comparison_page(request):
    """Class/arm comparison heat table for one term/session."""
    term, session = _term_from(request), _session_from(request)
    comparison = class_comparison(
        term, session, actor=_scope_user(request))
    return render(
        request,
        "eduassess_django/class_comparison.html",
        {"term": term, "session": session, "comparison": comparison},
    )


@staff_required
def class_comparison_csv(request):
    """GET class-comparison.csv?term=&session= download."""
    term, session = _term_from(request), _session_from(request)
    comparison = class_comparison(
        term, session, actor=_scope_user(request))
    response = HttpResponse(
        comparison_csv_text(comparison),
        content_type="text/csv; charset=utf-8",
    )
    period = f"{session}-{term}" if session else term
    filename = _safe_filename(f"class-comparison-{period}") + ".csv"
    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"')
    return response
