"""Bridge between Django rows and the framework-free EduAssess core.

Design rule: this module imports **no Django at module top level**.
The pure helpers (row -> core conversion, result computation, comment
decision rules, provider selection) therefore work and are unit-tested
without Django installed. Functions that touch the database import the
models lazily, inside the function body.

AI safety rules are inherited from the core, not re-implemented here:
the provider payload contains no student name/ID/class, suggested
numbers are validated against real scores, and only teacher-approved
text is ever returned for printing. The API key, when a real provider
is used, is read from the environment by the core -- never stored in
the database and never accepted as an argument here. With no key in
the environment the deterministic mock provider is used, and the
resulting ``CommentApproval.provider`` honestly records ``"mock"``.
"""
from __future__ import annotations

import os
from typing import Iterable, Mapping, Optional

from eduassess.ai import (
    ENV_API_KEY,
    CommentSuggestion,
    CommentWorkflow,
    MockProvider,
    OpenAICompatibleProvider,
    build_provider_payload,
    parse_and_validate,
)
from eduassess.gradebook import StudentResult, class_summary, rank_students, student_result
from eduassess.models import GradingConfig
from eduassess.models import Student as CoreStudent
from eduassess.models import SubjectScore

DEFAULT_TERM = "Term 1"

# Comment decision actions accepted from the views/forms.
ACTION_APPROVE = "approve"
ACTION_EDIT = "edit"
ACTION_REJECT = "reject"
DECISION_ACTIONS = (ACTION_APPROVE, ACTION_EDIT, ACTION_REJECT)

# Statuses a decision can produce (mirrors CommentApproval.Status).
STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_EDITED = "edited"
STATUS_REJECTED = "rejected"
PRINTABLE_STATUSES = (STATUS_APPROVED, STATUS_EDITED)


# ---------------------------------------------------------------------------
# Pure helpers (no Django required)
# ---------------------------------------------------------------------------

def normalise_term(term: Optional[str]) -> str:
    """Return a stripped term label, defaulting to ``"Term 1"``."""
    cleaned = (term or "").strip()
    return cleaned or DEFAULT_TERM


def decode_csv_upload(raw: bytes) -> str:
    """Decode an uploaded CSV file's bytes, rejecting empty/non-UTF-8 files."""
    if not raw:
        raise ValueError("uploaded CSV file is empty")
    try:
        # utf-8-sig transparently drops a BOM from spreadsheet exports.
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("uploaded file is not valid UTF-8 text") from exc


def _row_value(row, key, default=None):
    """Read ``key`` from a mapping or an object (e.g. a Django row)."""
    if isinstance(row, Mapping):
        return row.get(key, default)
    return getattr(row, key, default)


def score_rows_to_core_student(student_id, name, class_name, rows) -> CoreStudent:
    """Convert score rows (dicts or objects) into a core ``Student``.

    Each row needs ``subject`` (a name, or an object with ``name``),
    ``ca_score`` and ``exam_score``; ``ca_max``/``exam_max`` default to
    the core defaults of 40/60. Range validation is the core's job --
    ``SubjectScore`` raises ``ValueError`` for out-of-range marks.
    """
    scores = []
    for row in rows:
        subject = _row_value(row, "subject")
        subject_name = subject if isinstance(subject, str) else _row_value(subject, "name", "")
        scores.append(
            SubjectScore(
                subject=str(subject_name),
                ca_score=float(_row_value(row, "ca_score")),
                exam_score=float(_row_value(row, "exam_score")),
                ca_max=float(_row_value(row, "ca_max", 40.0) or 40.0),
                exam_max=float(_row_value(row, "exam_max", 60.0) or 60.0),
            )
        )
    return CoreStudent(
        student_id=str(student_id),
        name=str(name),
        class_name=str(class_name or ""),
        scores=scores,
    )


def compute_result(core_student: CoreStudent, config: Optional[GradingConfig] = None) -> StudentResult:
    """Weighted totals/grades/average for one student, via the core."""
    return student_result(core_student, config or GradingConfig())


def compute_ranked(core_students: Iterable[CoreStudent],
                   config: Optional[GradingConfig] = None) -> list:
    """Rank students by average via the core gradebook."""
    return rank_students(list(core_students), config or GradingConfig())


def summarise(results) -> dict:
    """Class summary dict via the core gradebook."""
    return class_summary(list(results))


def provider_from_environment(env: Optional[Mapping] = None):
    """Return ``(provider, provider_label)`` for the current environment.

    A real OpenAI-compatible provider is used only when the core's API
    key environment variable is set (the core reads the key itself);
    otherwise the deterministic mock provider is returned and labelled
    honestly as ``"mock"``.
    """
    environ = os.environ if env is None else env
    if environ.get(ENV_API_KEY):
        return OpenAICompatibleProvider(), "openai-compatible"
    return MockProvider(), "mock"


def generate_suggestion(result: StudentResult, provider=None) -> CommentSuggestion:
    """Ask a provider for a comment and validate it via the core.

    The payload built by the core contains subject totals/grades and
    the average only -- no name, ID or class. Invalid or
    score-inventing output raises ``eduassess.ai.InvalidAIOutput``.
    """
    if provider is None:
        provider, _label = provider_from_environment()
    payload = build_provider_payload(result)
    return parse_and_validate(provider.complete(payload), result)


def decide_comment(action: str, suggestion_text: str,
                   edited_text: Optional[str] = None) -> tuple:
    """Apply the teacher-decision rules. Returns ``(status, approved_text)``.

    * ``approve`` -> ``("approved", suggestion)``
    * ``edit``    -> ``("edited", edited_text)``; editing to the exact
      suggestion text counts as a plain approval.
    * ``reject``  -> ``("rejected", "")``

    Raises ``ValueError`` for an unknown action, an empty suggestion,
    or an edit with no text. Pure function: no database access.
    """
    suggestion = (suggestion_text or "").strip()
    if action not in DECISION_ACTIONS:
        raise ValueError(f"unknown comment decision: {action!r}")
    if not suggestion:
        raise ValueError("there is no suggestion text to decide on")
    if action == ACTION_APPROVE:
        return STATUS_APPROVED, suggestion
    if action == ACTION_REJECT:
        return STATUS_REJECTED, ""
    edited = (edited_text or "").strip()
    if not edited:
        raise ValueError("edited comment text must not be empty")
    if edited == suggestion:
        return STATUS_APPROVED, suggestion
    return STATUS_EDITED, edited


def is_printable(status: str, approved_text: Optional[str]) -> bool:
    """Only teacher-approved (or edited-and-approved) text may print."""
    return status in PRINTABLE_STATUSES and bool((approved_text or "").strip())


# ---------------------------------------------------------------------------
# Database functions (Django imported lazily)
# ---------------------------------------------------------------------------

def _actor_label(actor) -> str:
    if actor is None:
        return ""
    get_username = getattr(actor, "get_username", None)
    if callable(get_username):
        return str(get_username())
    return str(actor)


def _write_audit(action, actor=None, student=None, comment_approval=None, detail=""):
    from .models import AuditLog

    return AuditLog.objects.create(
        action=action,
        actor=actor if getattr(actor, "pk", None) else None,
        actor_label=_actor_label(actor),
        student=student,
        comment_approval=comment_approval,
        detail=detail,
    )


def student_to_core(db_student, term: Optional[str] = None) -> CoreStudent:
    """Convert one ``Student`` row (plus its scores for a term) to core."""
    term = normalise_term(term)
    rows = (
        db_student.scores.filter(term=term)
        .select_related("subject")
        .order_by("subject__name")
    )
    class_name = db_student.school_class.name if db_student.school_class_id else ""
    return score_rows_to_core_student(
        db_student.student_id, db_student.full_name, class_name, list(rows)
    )


def ranked_results(term: Optional[str] = None, school_class_id=None,
                   config: Optional[GradingConfig] = None) -> list:
    """Ranked core results for active students, optionally per class.

    Students with no scores in the term are included with average 0.0
    so staff can see who is missing marks; ranking is the core's.
    """
    from .models import Student

    term = normalise_term(term)
    students = Student.objects.filter(is_active=True).select_related("school_class")
    if school_class_id:
        students = students.filter(school_class_id=school_class_id)
    core_students = [student_to_core(s, term) for s in students]
    return compute_ranked(core_students, config)


def result_for_student(db_student, term: Optional[str] = None,
                       config: Optional[GradingConfig] = None) -> StudentResult:
    """One student's result, positioned within their class if they have one."""
    term = normalise_term(term)
    ranked = ranked_results(
        term, school_class_id=db_student.school_class_id, config=config
    )
    for result in ranked:
        if result.student_id == db_student.student_id:
            return result
    # Inactive student (excluded from ranking): compute standalone.
    return compute_result(student_to_core(db_student, term), config)


def import_core_students(core_students, term: Optional[str] = None, actor=None) -> dict:
    """Persist core students/scores parsed from CSV. Returns counts.

    Existing students (by ``student_id``), subjects (by name) and
    scores (by student/subject/term) are updated rather than
    duplicated, so re-importing a corrected CSV is safe.
    """
    from django.db import transaction

    from .models import SchoolClass, Score, Student, Subject

    term = normalise_term(term)
    counts = {"students": 0, "scores": 0, "classes": 0, "subjects": 0}
    with transaction.atomic():
        for core_student in core_students:
            school_class = None
            if core_student.class_name:
                school_class, created = SchoolClass.objects.get_or_create(
                    name=core_student.class_name, academic_year=""
                )
                counts["classes"] += int(created)
            student, _created = Student.objects.update_or_create(
                student_id=core_student.student_id,
                defaults={
                    "full_name": core_student.name,
                    "school_class": school_class,
                    "is_active": True,
                },
            )
            counts["students"] += 1
            for score in core_student.scores:
                subject, created = Subject.objects.get_or_create(name=score.subject)
                counts["subjects"] += int(created)
                Score.objects.update_or_create(
                    student=student,
                    subject=subject,
                    term=term,
                    defaults={
                        "ca_score": score.ca_score,
                        "exam_score": score.exam_score,
                        "ca_max": score.ca_max,
                        "exam_max": score.exam_max,
                    },
                )
                counts["scores"] += 1
        _write_audit(
            "csv_import",
            actor=actor,
            detail=(
                f"Imported {counts['scores']} score(s) for "
                f"{counts['students']} student(s), term {term}."
            ),
        )
    return counts


def create_comment_suggestion(db_student, term: Optional[str] = None,
                              actor=None, provider=None,
                              config: Optional[GradingConfig] = None):
    """Generate an AI suggestion and store it as ``pending``.

    Uses the mock provider unless a real provider is configured via
    the environment (see :func:`provider_from_environment`). The
    suggestion is never printable until a teacher decides on it.
    """
    from .models import CommentApproval

    term = normalise_term(term)
    result = result_for_student(db_student, term, config)
    if provider is None:
        provider, label = provider_from_environment()
    else:
        label = "mock" if isinstance(provider, MockProvider) else type(provider).__name__
    suggestion = generate_suggestion(result, provider)
    approval = CommentApproval.objects.create(
        student=db_student,
        term=term,
        suggestion_text=suggestion.comment,
        status=CommentApproval.Status.PENDING,
        provider=label,
    )
    _write_audit(
        "comment_suggested",
        actor=actor,
        student=db_student,
        comment_approval=approval,
        detail=f"Provider: {label}. Awaiting teacher decision.",
    )
    return approval


def apply_comment_decision(approval, action: str, teacher,
                           edited_text: Optional[str] = None):
    """Record a teacher's approve/edit/reject decision plus audit log.

    Only a ``pending`` suggestion can be decided; deciding twice
    raises ``ValueError``. ``teacher`` must be an identified user.
    """
    from django.utils import timezone

    from .models import CommentApproval

    if approval.status != CommentApproval.Status.PENDING:
        raise ValueError(
            f"comment is already {approval.status}; it cannot be decided again"
        )
    if teacher is None or not getattr(teacher, "pk", None):
        raise ValueError("the deciding teacher must be identified")
    status, approved_text = decide_comment(action, approval.suggestion_text, edited_text)
    approval.status = status
    approval.approved_text = approved_text
    approval.teacher = teacher
    approval.decided_at = timezone.now()
    approval.save(
        update_fields=["status", "approved_text", "teacher", "decided_at", "updated_at"]
    )
    _write_audit(
        f"comment_{status}",
        actor=teacher,
        student=approval.student,
        comment_approval=approval,
        detail=approved_text or approval.suggestion_text,
    )
    return approval


def latest_approved_comment(db_student, term: Optional[str] = None):
    """Most recent teacher-approved comment for a term, or ``None``."""
    from .models import CommentApproval

    term = normalise_term(term)
    return (
        CommentApproval.objects.filter(
            student=db_student, term=term, status__in=PRINTABLE_STATUSES
        )
        .exclude(approved_text="")
        .order_by("-decided_at", "-created_at", "-id")
        .first()
    )


def report_workflow(db_student, term: Optional[str] = None,
                    config: Optional[GradingConfig] = None):
    """Return ``(result, workflow_or_None)`` for report rendering.

    The workflow carries approved text only when a teacher has
    approved/edited a comment; otherwise ``None`` is returned so the
    report renders scores with no comment rather than leaking an
    unapproved suggestion.
    """
    term = normalise_term(term)
    result = result_for_student(db_student, term, config)
    approval = latest_approved_comment(db_student, term)
    if approval is None or not is_printable(approval.status, approval.approved_text):
        return result, None
    workflow = CommentWorkflow(result)
    workflow.status = "approved"
    workflow.approved_text = approval.approved_text
    return result, workflow
