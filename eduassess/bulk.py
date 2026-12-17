"""Bulk report-card PDFs as a ZIP, behind the teacher-approval gate.

Only entries whose comment workflow is teacher-approved get a PDF --
the same gate as the HTML/PDF report cards
(:meth:`CommentWorkflow.require_approved_text`). Pending, rejected,
not-configured or missing workflows are skipped with a reason in the
manifest; an unapproved comment is never printed. The ZIP always
contains ``manifest.json`` listing included and skipped students.
"""
from __future__ import annotations

import io
import json
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass

from .ai import CommentWorkflow
from .branding import ReportLayout, SchoolBranding
from .gradebook import StudentResult
from .domains import ReportCardExtras
from .models import SubjectScore
from .pdf_report import render_report_card_pdf
from .security import (
    DEFAULT_MAX_BULK_PDFS,
    DEFAULT_MAX_BULK_TOTAL_BYTES,
    safe_filename,
)

_MAX_FILENAME_LENGTH = 120


@dataclass
class BulkEntry:
    """One candidate report card: result + its comment workflow.

    ``scores`` is the optional original ``SubjectScore`` sequence used
    to fill the PDF's CA/exam columns (see ``render_report_card_pdf``).
    ``branding``/``layout`` optionally override the zip-level values
    for this one entry.
    """

    result: StudentResult
    workflow: CommentWorkflow | None = None
    scores: Sequence[SubjectScore] | None = None
    extras: ReportCardExtras | None = None
    branding: SchoolBranding | dict | None = None
    layout: ReportLayout | dict | None = None


def _sanitize_filename(student_id: str) -> str:
    # safe_filename flattens separators/control characters, strips
    # leading dots and guards reserved names, so a hostile student_id
    # can never become a path inside (or outside) the ZIP.
    return safe_filename(f"{student_id}.pdf", fallback="student.pdf",
                         max_length=_MAX_FILENAME_LENGTH)


def _unique_filename(student_id: str, used: set[str]) -> str:
    name = _sanitize_filename(student_id)
    stem = name[: -len(".pdf")]
    candidate, suffix = name, 2
    while candidate.lower() in used:
        tail = f"-{suffix}.pdf"
        candidate = f"{stem[:_MAX_FILENAME_LENGTH - len(tail)]}{tail}"
        suffix += 1
    used.add(candidate.lower())
    return candidate


def _validate_bulk_limit(value, name: str) -> None:
    if value is None:
        return
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(
            f"{name} must be a positive integer or None, got {value!r}"
        )


def _skip_reason(entry: BulkEntry) -> str | None:
    """None if the entry may be printed, else why it is skipped."""
    workflow = entry.workflow
    if workflow is None:
        return "no teacher-approved comment (no comment workflow)"
    if not isinstance(workflow, CommentWorkflow):
        return "no teacher-approved comment (workflow is not a CommentWorkflow)"
    if workflow.result.student_id != entry.result.student_id:
        return "comment workflow belongs to a different student"
    try:
        workflow.require_approved_text()
    except RuntimeError:
        return f"comment not teacher-approved (status: {workflow.status})"
    return None


def build_bulk_report_zip(entries: Sequence[BulkEntry],
                          school_name: str = "School",
                          term: str = "",
                          branding: SchoolBranding | dict | None = None,
                          layout: ReportLayout | dict | None = None,
                          max_pdfs: int | None = DEFAULT_MAX_BULK_PDFS,
                          max_total_bytes: int | None
                          = DEFAULT_MAX_BULK_TOTAL_BYTES,
                          ) -> tuple[bytes, dict]:
    """Build a ZIP of approved report-card PDFs plus ``manifest.json``.

    Returns ``(zip_bytes, manifest)`` where manifest is
    ``{"included": [{"student_id", "file"}], "skipped":
    [{"student_id", "reason"}], "school_name", "term"}`` -- the same
    dict stored as ``manifest.json`` inside the ZIP. PDF filenames are
    ``<sanitized student_id>.pdf`` (see
    :func:`eduassess.security.safe_filename`); duplicates get ``-2``,
    ``-3`` ... suffixes instead of overwriting each other.
    ``branding``/``layout`` are passed through to every PDF (a
    per-entry value on :class:`BulkEntry` wins); the manifest shape is
    unchanged.

    Resource guards: at most ``max_pdfs`` approved PDFs (skipped
    entries do not count) totalling at most ``max_total_bytes``
    uncompressed PDF bytes. Exceeding either raises ``ValueError``
    before a ZIP is produced -- split the batch instead. Pass ``None``
    to disable a cap deliberately; the defaults bound memory use for
    a single request.
    """
    _validate_bulk_limit(max_pdfs, "max_pdfs")
    _validate_bulk_limit(max_total_bytes, "max_total_bytes")
    entries = list(entries)
    reasons = [_skip_reason(entry) for entry in entries]
    approved_count = sum(1 for reason in reasons if reason is None)
    if max_pdfs is not None and approved_count > max_pdfs:
        raise ValueError(
            f"bulk report ZIP would contain {approved_count} PDFs, "
            f"exceeding the limit of {max_pdfs}; split the batch or "
            f"raise max_pdfs"
        )
    included: list[dict] = []
    skipped: list[dict] = []
    pdfs: list[tuple[str, bytes]] = []
    pdf_total_bytes = 0
    used_filenames: set[str] = {"manifest.json"}
    for entry, reason in zip(entries, reasons):
        if reason is not None:
            skipped.append({"student_id": entry.result.student_id,
                            "reason": reason})
            continue
        filename = _unique_filename(entry.result.student_id, used_filenames)
        pdf = render_report_card_pdf(
            entry.result, entry.workflow,
            school_name=school_name,
            term=term or getattr(entry.result, "term", ""),
            scores=entry.scores,
            extras=entry.extras,
            branding=entry.branding if entry.branding is not None else branding,
            layout=entry.layout if entry.layout is not None else layout,
        )
        pdf_total_bytes += len(pdf)
        if max_total_bytes is not None \
                and pdf_total_bytes > max_total_bytes:
            raise ValueError(
                f"bulk report ZIP PDFs total {pdf_total_bytes} bytes, "
                f"exceeding the limit of {max_total_bytes} bytes; "
                f"split the batch or raise max_total_bytes"
            )
        pdfs.append((filename, pdf))
        included.append({"student_id": entry.result.student_id,
                         "file": filename})
    manifest = {"included": included, "skipped": skipped,
                "school_name": school_name, "term": term}

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for filename, pdf in pdfs:
            # Fixed timestamp: identical input produces identical ZIP bytes.
            info = zipfile.ZipInfo(filename, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, pdf)
        info = zipfile.ZipInfo("manifest.json", date_time=(1980, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(info, json.dumps(manifest, indent=2))
    return buffer.getvalue(), manifest
