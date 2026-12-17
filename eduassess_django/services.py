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
    DEFAULT_LANGUAGE,
    DEFAULT_STYLE,
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_MODEL,
    PROMPT_VERSION,
    AIError,
    CommentSuggestion,
    CommentWorkflow,
    MockProvider,
    MonthlyCallCap,
    OpenAICompatibleProvider,
    build_provider_payload,
    complete_with_usage,
    parse_and_validate,
    validate_comment_options,
)
from eduassess.gradebook import StudentResult, class_summary, rank_students, student_result
from eduassess.models import GradingConfig
from eduassess.models import Student as CoreStudent
from eduassess.models import SubjectScore

DEFAULT_TERM = "Term 1"
DEFAULT_SESSION = ""  # e.g. "2026/2027"; blank = unspecified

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


def normalise_session(session: Optional[str]) -> str:
    """Return a stripped session label; blank means unspecified."""
    return (session or "").strip()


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


def score_rows_to_core_student(student_id, name, class_name, rows,
                               term: str = "", session: str = "") -> CoreStudent:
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
    kwargs = {}
    # Core v0.3 Student carries term/session; pass them when supported
    # so this bridge also works against an older core checkout.
    import dataclasses

    if dataclasses.is_dataclass(CoreStudent):
        field_names = {f.name for f in dataclasses.fields(CoreStudent)}
        if "term" in field_names:
            kwargs["term"] = normalise_term(term) if term else ""
        if "session" in field_names:
            kwargs["session"] = normalise_session(session)
    return CoreStudent(
        student_id=str(student_id),
        name=str(name),
        class_name=str(class_name or ""),
        scores=scores,
        **kwargs,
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


def result_to_dict(result, term: str = "", session: str = "") -> dict:
    """JSON-serialisable dict for one core ``StudentResult``."""
    subjects = [
        {"subject": s.subject, "total": s.total, "grade": s.grade}
        for s in result.subjects
    ]
    return {
        "student_id": result.student_id,
        "name": result.name,
        "class_name": result.class_name,
        "term": getattr(result, "term", "") or term,
        "session": getattr(result, "session", "") or session,
        "subjects": subjects,
        "total": round(sum(s["total"] for s in subjects), 2),
        "average": result.average,
        "position": result.position,
    }


def get_broadsheet(results) -> dict:
    """Class broadsheet dict via the core (v0.3 ``eduassess.broadsheet``)."""
    from eduassess.broadsheet import broadsheet

    return broadsheet(list(results))


def get_subject_analytics(results, config: Optional[GradingConfig] = None,
                          pass_mark: float = 40.0) -> dict:
    """Per-subject analytics via the core (v0.3 ``eduassess.broadsheet``)."""
    from eduassess.broadsheet import subject_analytics

    return subject_analytics(list(results), config=config, pass_mark=pass_mark)


def ai_comment_options(style=None, language=None) -> tuple:
    """Validated (style, language) from arguments or Django settings.

    Settings: ``EDUASSESS_AI_STYLE`` (concise/detailed/encouraging)
    and ``EDUASSESS_AI_LANGUAGE`` (BCP-47 code, default ``en``; other
    languages are a scaffold -- untested output, teacher gate applies).
    Invalid values raise ``ValueError`` so misconfiguration is loud.
    """
    if style is None:
        style = _setting("EDUASSESS_AI_STYLE", DEFAULT_STYLE)
    if language is None:
        language = _setting("EDUASSESS_AI_LANGUAGE", DEFAULT_LANGUAGE)
    return validate_comment_options(style, language)


def ai_monthly_call_cap_limit():
    """Configured per-school monthly real-provider call cap, or None.

    Setting ``EDUASSESS_AI_MONTHLY_CALL_CAP`` (positive int). Mock
    calls never count against it: the cap exists to bound real
    provider spend, and mock suggestions are labelled as mock.
    """
    limit = _setting("EDUASSESS_AI_MONTHLY_CALL_CAP", None)
    if limit is None:
        return None
    limit = int(limit)
    if limit < 0:
        raise ValueError("EDUASSESS_AI_MONTHLY_CALL_CAP must not be negative")
    return limit


def provider_from_environment(env: Optional[Mapping] = None):
    """Return ``(provider, provider_label)`` for the current environment.

    A real OpenAI-compatible provider is used only when the core's API
    key environment variable is set; otherwise the deterministic mock
    provider is returned and labelled honestly as ``"mock"``. Timeout
    and retry settings come from ``EDUASSESS_AI_TIMEOUT`` /
    ``EDUASSESS_AI_MAX_RETRIES`` Django settings when set, else the
    core environment variables/defaults.
    """
    environ = os.environ if env is None else env
    if environ.get(ENV_API_KEY):
        kwargs = {}
        timeout = _setting("EDUASSESS_AI_TIMEOUT", None)
        if timeout is not None:
            kwargs["timeout"] = float(timeout)
        max_retries = _setting("EDUASSESS_AI_MAX_RETRIES", None)
        if max_retries is not None:
            kwargs["max_retries"] = int(max_retries)
        provider = OpenAICompatibleProvider(
            api_key=environ.get(ENV_API_KEY),
            base_url=environ.get(ENV_BASE_URL),
            model=environ.get(ENV_MODEL),
            **kwargs,
        )
        return provider, "openai-compatible"
    return MockProvider(), "mock"


def generate_suggestion(result: StudentResult, provider=None,
                        style=None, language=None) -> CommentSuggestion:
    """Ask a provider for a comment and validate it via the core.

    The payload built by the core contains subject totals/grades and
    the average only -- no name, ID or class. Invalid or
    score-inventing output raises ``eduassess.ai.InvalidAIOutput``;
    provider failures raise structured ``eduassess.ai.AIError``
    subclasses with a UI-safe ``code``. Provider-reported usage (when
    any) rides along on the suggestion; absent usage stays unknown.
    """
    style, language = ai_comment_options(style, language)
    if provider is None:
        provider, _label = provider_from_environment()
    payload = build_provider_payload(result, style=style, language=language)
    outcome = complete_with_usage(provider, payload)
    return parse_and_validate(
        outcome.text, result, style=style, language=language,
        usage=outcome.usage,
    )


def ai_calls_this_month(now=None) -> int:
    """Real-provider comment generations recorded this calendar month."""
    from django.utils import timezone

    from .models import CommentApproval

    now = now or timezone.now()
    return CommentApproval.objects.filter(
        created_at__year=now.year, created_at__month=now.month,
    ).exclude(provider="mock").count()


def ai_usage_summary(now=None) -> dict:
    """This month's AI usage: calls, cap, and reported tokens/cost.

    Token/cost totals sum only values providers actually reported;
    when nothing was reported they are ``None`` (unknown), never 0
    dressed up as a measurement.
    """
    from django.db.models import Sum
    from django.utils import timezone

    from .models import CommentApproval

    now = now or timezone.now()
    rows = CommentApproval.objects.filter(
        created_at__year=now.year, created_at__month=now.month,
    ).exclude(provider="mock")
    totals = rows.aggregate(
        prompt_tokens=Sum("prompt_tokens"),
        completion_tokens=Sum("completion_tokens"),
        total_tokens=Sum("total_tokens"),
        cost_usd=Sum("cost_usd"),
    )
    limit = ai_monthly_call_cap_limit()
    used = rows.count()
    return {
        "month": f"{now.year:04d}-{now.month:02d}",
        "calls": used,
        "monthly_cap": limit,
        "remaining": (max(limit - used, 0) if limit is not None else None),
        "prompt_tokens": totals["prompt_tokens"],
        "completion_tokens": totals["completion_tokens"],
        "total_tokens": totals["total_tokens"],
        "cost_usd": totals["cost_usd"],
        "prompt_version": PROMPT_VERSION,
    }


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


def student_to_core(db_student, term: Optional[str] = None,
                    session: Optional[str] = "") -> CoreStudent:
    """Convert one ``Student`` row (plus its scores for term/session) to core."""
    term = normalise_term(term)
    session = normalise_session(session)
    rows = (
        db_student.scores.filter(term=term, session=session)
        .select_related("subject")
        .order_by("subject__name")
    )
    class_name = db_student.school_class.name if db_student.school_class_id else ""
    return score_rows_to_core_student(
        db_student.student_id, db_student.full_name, class_name, list(rows),
        term=term, session=session,
    )


def ranked_results(term: Optional[str] = None, school_class_id=None,
                   config: Optional[GradingConfig] = None,
                   session: Optional[str] = "") -> list:
    """Ranked core results for active students, optionally per class.

    Students with no scores in the term are included with average 0.0
    so staff can see who is missing marks; ranking is the core's.
    """
    from .models import Student

    term = normalise_term(term)
    session = normalise_session(session)
    students = Student.objects.filter(is_active=True).select_related("school_class")
    if school_class_id:
        students = students.filter(school_class_id=school_class_id)
    core_students = [student_to_core(s, term, session) for s in students]
    return compute_ranked(core_students, config)


def result_for_student(db_student, term: Optional[str] = None,
                       config: Optional[GradingConfig] = None,
                       session: Optional[str] = "") -> StudentResult:
    """One student's result, positioned within their class if they have one."""
    term = normalise_term(term)
    session = normalise_session(session)
    ranked = ranked_results(
        term, school_class_id=db_student.school_class_id, config=config,
        session=session,
    )
    for result in ranked:
        if result.student_id == db_student.student_id:
            return result
    # Inactive student (excluded from ranking): compute standalone.
    return compute_result(student_to_core(db_student, term, session), config)


def import_core_students(core_students, term: Optional[str] = None, actor=None,
                         session: Optional[str] = "") -> dict:
    """Persist core students/scores parsed from CSV. Returns counts.

    Existing students (by ``student_id``), subjects (by name) and
    scores (by student/subject/term/session) are updated rather than
    duplicated, so re-importing a corrected CSV is safe. A term/session
    carried on a core student (from the CSV's term/session columns)
    wins over the ``term``/``session`` arguments, which are fallbacks.
    """
    from django.db import transaction

    from .models import SchoolClass, Score, Student, Subject

    fallback_term = normalise_term(term)
    fallback_session = normalise_session(session)
    counts = {"students": 0, "scores": 0, "classes": 0, "subjects": 0}
    periods = set()
    with transaction.atomic():
        for core_student in core_students:
            term = normalise_term(getattr(core_student, "term", "") or fallback_term)
            session = normalise_session(
                getattr(core_student, "session", "") or fallback_session
            )
            periods.add((session, term))
            school_class = None
            if core_student.class_name:
                school_class, created = SchoolClass.objects.get_or_create(
                    name=core_student.class_name, academic_year=session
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
                    session=session,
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
                f"{counts['students']} student(s), period(s) "
                f"{sorted(periods)}."
            ),
        )
    return counts


def create_comment_suggestion(db_student, term: Optional[str] = None,
                              actor=None, provider=None,
                              config: Optional[GradingConfig] = None,
                              session: Optional[str] = "",
                              style=None, language=None):
    """Generate an AI suggestion and store it as ``pending``.

    Uses the mock provider unless a real provider is configured via
    the environment (see :func:`provider_from_environment`). The
    suggestion is never printable until a teacher decides on it.
    """
    from .models import CommentApproval

    term = normalise_term(term)
    session = normalise_session(session)
    result = result_for_student(db_student, term, config, session=session)
    if provider is None:
        provider, label = provider_from_environment()
    else:
        label = "mock" if type(provider) is MockProvider else type(provider).__name__
    style, language = ai_comment_options(style, language)
    if label != "mock":
        # Bound real provider spend; raises AIMonthlyCapExceeded
        # (code monthly_cap_exceeded) before any provider call.
        MonthlyCallCap(
            limit=ai_monthly_call_cap_limit(), used=ai_calls_this_month()
        ).check()
    suggestion = generate_suggestion(
        result, provider, style=style, language=language
    )
    usage = suggestion.usage
    approval = CommentApproval.objects.create(
        student=db_student,
        term=term,
        session=session,
        suggestion_text=suggestion.comment,
        status=CommentApproval.Status.PENDING,
        provider=label,
        prompt_version=suggestion.prompt_version,
        style=suggestion.style,
        language=suggestion.language,
        prompt_tokens=usage.prompt_tokens if usage else None,
        completion_tokens=usage.completion_tokens if usage else None,
        total_tokens=usage.total_tokens if usage else None,
        cost_usd=usage.cost_usd if usage else None,
        generated_by=actor if getattr(actor, "pk", None) else None,
    )
    usage_note = (
        f"usage total_tokens={usage.total_tokens} cost_usd={usage.cost_usd}"
        if usage else "usage unknown (provider reported none)"
    )
    _write_audit(
        "comment_suggested",
        actor=actor,
        student=db_student,
        comment_approval=approval,
        detail=(
            f"Provider: {label}. Prompt: {suggestion.prompt_version}. "
            f"Style: {suggestion.style}. Language: {suggestion.language}. "
            f"{usage_note}. Awaiting teacher decision."
        ),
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
    refusal = can_decide_comment(
        teacher, generated_by_id=getattr(approval, "generated_by_id", None)
    )
    if refusal:
        raise PermissionError(refusal)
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


def latest_approved_comment(db_student, term: Optional[str] = None,
                            session: Optional[str] = ""):
    """Most recent teacher-approved comment for term/session, or ``None``."""
    from .models import CommentApproval

    term = normalise_term(term)
    session = normalise_session(session)
    return (
        CommentApproval.objects.filter(
            student=db_student, term=term, session=session,
            status__in=PRINTABLE_STATUSES,
        )
        .exclude(approved_text="")
        .order_by("-decided_at", "-created_at", "-id")
        .first()
    )


def report_workflow(db_student, term: Optional[str] = None,
                    config: Optional[GradingConfig] = None,
                    session: Optional[str] = ""):
    """Return ``(result, workflow_or_None)`` for report rendering.

    The workflow carries approved text only when a teacher has
    approved/edited a comment; otherwise ``None`` is returned so the
    report renders scores with no comment rather than leaking an
    unapproved suggestion.
    """
    term = normalise_term(term)
    session = normalise_session(session)
    result = result_for_student(db_student, term, config, session=session)
    approval = latest_approved_comment(db_student, term, session)
    if approval is None or not is_printable(approval.status, approval.approved_text):
        return result, None
    workflow = CommentWorkflow(result)
    workflow.status = "approved"
    workflow.approved_text = approval.approved_text
    return result, workflow


def _approved_workflow(result, approval):
    """Core workflow carrying approved text only (never a suggestion)."""
    if approval is None or not is_printable(approval.status, approval.approved_text):
        return None
    workflow = CommentWorkflow(result)
    workflow.status = "approved"
    workflow.approved_text = approval.approved_text
    return workflow


def bulk_entries(term: Optional[str] = None, session: Optional[str] = "",
                 school_class_id=None,
                 config: Optional[GradingConfig] = None) -> list:
    """``BulkEntry`` list for every ranked student in term/session.

    Students with a teacher-approved comment get an approved workflow;
    everyone else gets a non-approved workflow so the core bulk builder
    skips their PDF and lists them in the ZIP manifest instead of
    printing an unapproved (or missing) comment.
    """
    from eduassess.bulk import BulkEntry

    from .models import CommentApproval, Score, Student

    term = normalise_term(term)
    session = normalise_session(session)
    results = ranked_results(
        term, school_class_id=school_class_id, config=config, session=session
    )
    db_by_student_id = {
        s.student_id: s
        for s in Student.objects.filter(
            student_id__in=[r.student_id for r in results]
        )
    }
    # Latest approved comment per student, in one query.
    latest = {}
    approvals = (
        CommentApproval.objects.filter(
            student__in=list(db_by_student_id.values()),
            term=term, session=session, status__in=PRINTABLE_STATUSES,
        )
        .exclude(approved_text="")
        .order_by("-decided_at", "-created_at", "-id")
    )
    for approval in approvals:
        latest.setdefault(approval.student_id, approval)
    # Raw CA/exam scores per student, for the PDF columns.
    raw_scores = {}
    score_rows = (
        Score.objects.filter(
            student__in=list(db_by_student_id.values()),
            term=term, session=session,
        )
        .select_related("subject")
        .order_by("subject__name")
    )
    for row in score_rows:
        raw_scores.setdefault(row.student_id, []).append(
            SubjectScore(
                subject=row.subject.name,
                ca_score=row.ca_score, exam_score=row.exam_score,
                ca_max=row.ca_max, exam_max=row.exam_max,
            )
        )
    entries = []
    for result in results:
        db_student = db_by_student_id.get(result.student_id)
        approval = latest.get(db_student.pk) if db_student else None
        workflow = _approved_workflow(result, approval)
        if workflow is None:
            # Explicitly non-approved: core must skip + manifest-list it.
            workflow = CommentWorkflow(result)
            workflow.status = "pending"
            workflow.approved_text = None
        entries.append(BulkEntry(
            result, workflow,
            scores=raw_scores.get(db_student.pk) if db_student else None,
            extras=(
                report_extras(db_student, term, session)
                if db_student else None
            ),
        ))
    return entries


def build_bulk_zip(term: Optional[str] = None, session: Optional[str] = "",
                   school_class_id=None, school_name: str = "School",
                   config: Optional[GradingConfig] = None):
    """Return ``(zip_bytes, manifest)`` of approved-only report PDFs."""
    from eduassess.bulk import build_bulk_report_zip

    entries = bulk_entries(
        term, session=session, school_class_id=school_class_id, config=config
    )
    return build_bulk_report_zip(
        entries, school_name=school_name, term=normalise_term(term)
    )


# ---------------------------------------------------------------------------
# v0.4: report-card domains, roles, promotion, transcript, CSV dry run
# ---------------------------------------------------------------------------

TEACHER_GROUP_DEFAULT = "EduAssess Teachers"
APPROVER_GROUP_DEFAULT = "EduAssess Approvers"


def _setting(name, default=None):
    try:
        from django.conf import settings
    except Exception:
        return default
    return getattr(settings, name, default)


def teacher_group_name() -> str:
    return _setting("EDUASSESS_TEACHER_GROUP", TEACHER_GROUP_DEFAULT)


def approver_group_name() -> str:
    return _setting("EDUASSESS_APPROVER_GROUP", APPROVER_GROUP_DEFAULT)


def separation_of_duties_enabled() -> bool:
    """Setting: generator of a comment cannot approve it themselves."""
    return bool(_setting("EDUASSESS_SEPARATION_OF_DUTIES", False))


def require_approver_group() -> bool:
    """Setting: only approver-group members may approve/finalize."""
    return bool(_setting("EDUASSESS_REQUIRE_APPROVER_GROUP", False))


def _user_group_names(user) -> set:
    groups = getattr(user, "groups", None)
    if groups is None:
        return set()
    if hasattr(groups, "values_list"):
        try:
            return set(groups.values_list("name", flat=True))
        except Exception:
            return set()
    names = set()
    for group in groups:
        names.add(group if isinstance(group, str) else getattr(group, "name", ""))
    return names


def is_teacher(user) -> bool:
    """Staff, superusers, and teacher/approver group members teach."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False) or getattr(user, "is_staff", False):
        return True
    names = _user_group_names(user)
    return teacher_group_name() in names or approver_group_name() in names


def is_approver(user) -> bool:
    """Approver-group members and superusers may approve/finalize."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return approver_group_name() in _user_group_names(user)


def can_decide_comment(user, generated_by_id=None,
                       separation_enabled=None, require_approver=None) -> Optional[str]:
    """None if ``user`` may decide a comment, else the refusal reason.

    Pure helper (settings read only for the two flags when not passed):
    staff may decide by default; with
    ``EDUASSESS_REQUIRE_APPROVER_GROUP`` only approvers may; with
    ``EDUASSESS_SEPARATION_OF_DUTIES`` the user who generated a
    suggestion cannot approve/edit/reject it themselves.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return "authentication required"
    if not is_teacher(user):
        return "staff access required"
    if require_approver is None:
        require_approver = require_approver_group()
    if require_approver and not is_approver(user):
        return (
            f"only members of the {approver_group_name()!r} group "
            "may approve comments"
        )
    if separation_enabled is None:
        separation_enabled = separation_of_duties_enabled()
    if (
        separation_enabled
        and generated_by_id is not None
        and getattr(user, "pk", None) == generated_by_id
    ):
        return (
            "separation of duties: the staff member who generated this "
            "comment cannot approve it; another approver must decide"
        )
    return None


def can_finalize_promotion(user, require_approver=None) -> Optional[str]:
    """None if ``user`` may finalize a promotion decision, else reason."""
    if user is None or not getattr(user, "is_authenticated", False):
        return "authentication required"
    if not is_teacher(user):
        return "staff access required"
    if require_approver is None:
        require_approver = require_approver_group()
    if require_approver and not is_approver(user):
        return (
            f"only members of the {approver_group_name()!r} group "
            "may finalize promotion decisions"
        )
    return None


def ensure_role_groups():
    """Create the teacher/approver auth groups if missing. Returns them."""
    from django.contrib.auth.models import Group

    teacher, _ = Group.objects.get_or_create(name=teacher_group_name())
    approver, _ = Group.objects.get_or_create(name=approver_group_name())
    return teacher, approver


def domain_config():
    """Core DomainConfig from EDUASSESS_DOMAIN_TRAITS setting or examples.

    Setting shape: ``{"affective": [...], "psychomotor": [...]}``.
    Example traits are labelled examples in the core, not a national
    standard; schools configure their own lists here.
    """
    from eduassess.domains import DomainConfig

    configured = _setting("EDUASSESS_DOMAIN_TRAITS", None) or {}
    kwargs = {}
    if configured.get("affective"):
        kwargs["affective_traits"] = tuple(configured["affective"])
    if configured.get("psychomotor"):
        kwargs["psychomotor_traits"] = tuple(configured["psychomotor"])
    return DomainConfig(**kwargs)


def promotion_rules():
    """Core PromotionRules from EDUASSESS_PROMOTION_RULES setting.

    Setting shape: ``{"min_average": 40, "max_failed_subjects": 2,
    "pass_mark": 40, "core_subjects": ["Mathematics", "English"],
    "core_pass_mark": 40}``. Defaults are examples only.
    """
    from eduassess.domains import PromotionRules

    configured = dict(_setting("EDUASSESS_PROMOTION_RULES", None) or {})
    if "core_subjects" in configured:
        configured["core_subjects"] = tuple(configured["core_subjects"])
    return PromotionRules(**configured)


def dry_run_csv(text: str) -> dict:
    """Validate CSV text without importing: row errors, counts, valid flag."""
    from eduassess.csv_io import validate_students_csv

    return validate_students_csv(text)


def report_extras(db_student, term: Optional[str] = None,
                  session: Optional[str] = ""):
    """Core ReportCardExtras from stored rows for one term/session.

    Only a *finalized* promotion decision is included; drafts and
    unresolved reviews never print. Domain ratings for traits no
    longer in the school's configured list are omitted rather than
    crashing the report card.
    """
    from eduassess.domains import (
        AttendanceSummary, DomainRating as CoreDomainRating,
        PromotionDecision as CorePromotionDecision, Remark as CoreRemark,
        ReportCardExtras,
    )

    from .models import Attendance, DomainRating, PromotionDecision, Remark

    term = normalise_term(term)
    session = normalise_session(session)
    config = domain_config()

    attendance = None
    row = Attendance.objects.filter(
        student=db_student, term=term, session=session
    ).first()
    if row is not None:
        attendance = AttendanceSummary(
            days_present=row.days_present,
            days_absent=row.days_absent,
            total_days=row.total_days,
        )

    ratings = []
    for rating in DomainRating.objects.filter(
        student=db_student, term=term, session=session
    ).select_related("rated_by"):
        if rating.trait not in config.traits_for(rating.domain):
            continue
        ratings.append(CoreDomainRating(
            domain=rating.domain,
            trait=rating.trait,
            rating=rating.rating,
            rated_by=_actor_label(rating.rated_by),
        ))

    remarks = [
        CoreRemark(role=r.role, text=r.text, author=r.author_label)
        for r in Remark.objects.filter(
            student=db_student, term=term, session=session
        )
    ]

    promotion = None
    decision_row = PromotionDecision.objects.filter(
        student=db_student, term=term, session=session, finalized=True
    ).first()
    if decision_row is not None:
        promotion = CorePromotionDecision(
            decision=decision_row.decision,
            reasons=tuple(decision_row.reasons or ()),
            average=decision_row.average,
            failed_subjects=tuple(decision_row.failed_subjects or ()),
        )

    return ReportCardExtras(
        attendance=attendance,
        domain_ratings=tuple(ratings),
        remarks=tuple(remarks),
        promotion=promotion,
        domain_config=config,
    )


def compute_promotion(db_student, term: Optional[str] = None,
                      session: Optional[str] = "", actor=None,
                      config: Optional[GradingConfig] = None,
                      rules=None):
    """Run the core promotion engine and store the draft decision.

    A finalized decision is never overwritten by recomputation; the
    existing row is returned unchanged.
    """
    from eduassess.domains import evaluate_promotion

    from .models import PromotionDecision

    term = normalise_term(term)
    session = normalise_session(session)
    existing = PromotionDecision.objects.filter(
        student=db_student, term=term, session=session
    ).first()
    if existing is not None and existing.finalized:
        return existing
    result = result_for_student(db_student, term, config, session=session)
    decision = evaluate_promotion(result, rules or promotion_rules())
    row, _created = PromotionDecision.objects.update_or_create(
        student=db_student, term=term, session=session,
        defaults={
            "decision": decision.decision,
            "reasons": list(decision.reasons),
            "average": decision.average,
            "failed_subjects": list(decision.failed_subjects),
            "finalized": False,
            "decided_by": None,
            "finalized_at": None,
        },
    )
    _write_audit(
        "promotion_computed", actor=actor, student=db_student,
        detail=f"{session} {term}: {decision.decision} - "
               + " ".join(decision.reasons),
    )
    return row


def finalize_promotion(decision_row, user, override_decision: Optional[str] = None,
                       note: str = ""):
    """Finalize a promotion decision (approver-gated when configured).

    A ``review`` decision cannot be finalized as-is: the approver must
    pass ``override_decision`` of ``promoted``/``not_promoted``, which
    is recorded in the reasons with their name. Finalized decisions
    cannot be re-finalized.
    """
    from django.utils import timezone

    refusal = can_finalize_promotion(user)
    if refusal:
        raise PermissionError(refusal)
    if decision_row.finalized:
        raise ValueError("promotion decision is already finalized")
    decision = override_decision or decision_row.decision
    if decision not in ("promoted", "not_promoted"):
        raise ValueError(
            "a review decision needs an approver override of "
            "'promoted' or 'not_promoted' before it can be finalized"
        )
    reasons = list(decision_row.reasons or [])
    if override_decision and override_decision != decision_row.decision:
        reasons.append(
            f"Approver {_actor_label(user)} recorded the final decision "
            f"as {override_decision}."
            + (f" Note: {note.strip()}" if note.strip() else "")
        )
    decision_row.decision = decision
    decision_row.reasons = reasons
    decision_row.finalized = True
    decision_row.decided_by = user
    decision_row.finalized_at = timezone.now()
    decision_row.save(update_fields=[
        "decision", "reasons", "finalized", "decided_by",
        "finalized_at", "updated_at",
    ])
    _write_audit(
        "promotion_finalized", actor=user, student=decision_row.student,
        detail=f"{decision_row.session} {decision_row.term}: {decision}",
    )
    return decision_row


def promotion_list(term: Optional[str] = None, session: Optional[str] = "",
                   school_class_id=None) -> list:
    """Stored promotion decisions for a period, as JSON-ready dicts."""
    from .models import PromotionDecision

    term = normalise_term(term)
    session = normalise_session(session)
    rows = (
        PromotionDecision.objects.filter(term=term, session=session)
        .select_related("student", "student__school_class", "decided_by")
        .order_by("student__full_name")
    )
    if school_class_id:
        rows = rows.filter(student__school_class_id=school_class_id)
    return [
        {
            "student_id": row.student.student_id,
            "name": row.student.full_name,
            "class_name": (
                row.student.school_class.name
                if row.student.school_class_id else ""
            ),
            "term": row.term,
            "session": row.session,
            "decision": row.decision,
            "reasons": list(row.reasons or []),
            "average": row.average,
            "failed_subjects": list(row.failed_subjects or []),
            "finalized": row.finalized,
            "decided_by": _actor_label(row.decided_by),
        }
        for row in rows
    ]


def transcript_for_student(db_student, config: Optional[GradingConfig] = None):
    """Core cumulative Transcript across every recorded term/session."""
    from eduassess.transcript import build_transcript

    periods = (
        db_student.scores.values_list("session", "term")
        .distinct()
        .order_by("session", "term")
    )
    results = [
        result_for_student(db_student, term, config, session=session)
        for session, term in periods
    ]
    if not results:
        results = [result_for_student(db_student, DEFAULT_TERM, config)]
    return build_transcript(results)


# ---------------------------------------------------------------------------
# v0.6: guardian access links, API keys, notification outbox, dashboard
# ---------------------------------------------------------------------------
#
# Secret-handling rules for everything below:
# * Raw guardian tokens and API keys exist only in the return value of
#   the issuing function (shown once to staff). The database stores
#   only their SHA-256 hash (core ``eduassess.access.hash_token``),
#   and audit-log details never contain a raw secret or a full hash.
# * Guardian tokens are additionally wrapped with Django signing
#   (salt ``eduassess-guardian``) for tamper evidence: a modified
#   token fails unsigning before any database lookup, and every
#   failure mode resolves to ``None`` with no distinction leaked.
# * Notifications are only ever queued. EduAssess sends nothing; a
#   channel counts as configured only when the school sets
#   ``EDUASSESS_NOTIFICATION_<CHANNEL>_CONFIGURED`` and wires its own
#   sender to drain the outbox.

GUARDIAN_TOKEN_PREFIX = "gdl_"
API_KEY_PREFIX = "eak_"
GUARDIAN_SIGNING_SALT = "eduassess-guardian"
API_KEY_SCOPES = ("read", "generate")
NOTIFICATION_CHANNELS = ("email", "sms", "whatsapp")
NOTIFICATION_OPEN_STATUSES = ("pending", "not_configured")


def _aware(value):
    """Return ``value`` as an aware datetime (naive is read as UTC).

    Django returns naive datetimes when ``USE_TZ`` is off; the core
    token helpers require aware values and refuse to guess, so the
    bridge states the assumption explicitly here.
    """
    from datetime import timezone as dt_timezone

    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=dt_timezone.utc)
    return value


def _generate_token(prefix: str) -> str:
    """Raw token with ``prefix``, via the core generator."""
    from eduassess.access import generate_token

    return generate_token(prefix)


def _hash_token(raw: str) -> str:
    """SHA-256 hex digest of a raw token/key, via the core."""
    from eduassess.access import hash_token

    return hash_token(raw)


def _token_expiry(days: int, now):
    """Aware expiry datetime ``days`` (1..365) after ``now``, via core."""
    from eduassess.access import token_expiry

    return token_expiry(_aware(now), days)


def _is_token_valid(row, now) -> bool:
    """Expiry/revocation check for a guardian link row, via the core."""
    from eduassess.access import is_token_valid

    return is_token_valid(
        _aware(row.expires_at), _aware(row.revoked_at), _aware(now)
    )


def _guardian_signer():
    from django.core import signing

    return signing.Signer(salt=GUARDIAN_SIGNING_SALT)


def issue_guardian_link(student, term=None, session="", days=30,
                        actor=None, label=""):
    """Issue a guardian link for one student's term report.

    Returns ``(row, signed_token)``. The signed token is shown once;
    only the hash of the raw token inside it is stored, so it cannot
    be recovered later -- revoke and re-issue instead.
    """
    from django.utils import timezone

    from .models import GuardianAccessLink

    if student is None or not getattr(student, "pk", None):
        raise ValueError("a saved student is required to issue a guardian link")
    if isinstance(days, bool) or not isinstance(days, int) or not 1 <= days <= 365:
        raise ValueError("guardian link validity must be 1..365 days")
    term = normalise_term(term)
    session = normalise_session(session)
    label = (label or "").strip()[:100]
    raw_token = _generate_token(GUARDIAN_TOKEN_PREFIX)
    row = GuardianAccessLink.objects.create(
        student=student,
        term=term,
        session=session,
        label=label,
        token_hash=_hash_token(raw_token),
        expires_at=_token_expiry(days, timezone.now()),
        created_by=actor if getattr(actor, "pk", None) else None,
    )
    _write_audit(
        "guardian_link_issued",
        actor=actor,
        student=student,
        detail=(
            f"Guardian link #{row.pk} issued for {session} {term}, "
            f"expires {row.expires_at.isoformat()}."
            + (f" Label: {label}." if label else "")
        ),
    )
    return row, _guardian_signer().sign(raw_token)


def resolve_guardian_link(signed_token, record_access=True):
    """Resolve a signed guardian token to its row, or ``None``.

    Bad signature, unknown token, expiry and revocation all return
    ``None`` indistinguishably. On success (and ``record_access``)
    the access is counted and audited as ``guardian_link_accessed``.
    """
    from django.core import signing
    from django.db.models import F
    from django.utils import timezone

    from .models import GuardianAccessLink

    if not signed_token or not isinstance(signed_token, str):
        return None
    try:
        raw_token = _guardian_signer().unsign(signed_token.strip())
    except (signing.BadSignature, ValueError):
        return None
    row = (
        GuardianAccessLink.objects.select_related("student")
        .filter(token_hash=_hash_token(raw_token))
        .first()
    )
    if row is None:
        return None
    now = timezone.now()
    if not _is_token_valid(row, now):
        return None
    if record_access:
        GuardianAccessLink.objects.filter(pk=row.pk).update(
            access_count=F("access_count") + 1, last_accessed_at=now
        )
        row.access_count = (row.access_count or 0) + 1
        row.last_accessed_at = now
        _write_audit(
            "guardian_link_accessed",
            student=row.student,
            detail=(
                f"Guardian link #{row.pk} accessed for "
                f"{row.session} {row.term} (access #{row.access_count})."
            ),
        )
    return row


def revoke_guardian_link(row, actor=None):
    """Revoke a guardian link. Idempotent; returns the row."""
    from django.utils import timezone

    if row.revoked_at is not None:
        return row
    row.revoked_at = timezone.now()
    row.save(update_fields=["revoked_at"])
    _write_audit(
        "guardian_link_revoked",
        actor=actor,
        student=row.student,
        detail=f"Guardian link #{row.pk} revoked for {row.session} {row.term}.",
    )
    return row


def create_api_key(name, scope="read", actor=None):
    """Create an API key. Returns ``(row, raw_key)``; raw shown once.

    Only the hash and a short identifying prefix are stored; the raw
    key is never logged.
    """
    from .models import ApiKey

    name = (name or "").strip()[:100]
    if not name:
        raise ValueError("an API key name is required")
    scope = (scope or "").strip().lower()
    if scope not in API_KEY_SCOPES:
        raise ValueError(
            f"unknown API key scope: {scope!r} (expected one of {API_KEY_SCOPES})"
        )
    raw_key = _generate_token(API_KEY_PREFIX)
    row = ApiKey.objects.create(
        name=name,
        prefix=raw_key[:12],
        key_hash=_hash_token(raw_key),
        scope=scope,
        created_by=actor if getattr(actor, "pk", None) else None,
    )
    _write_audit(
        "api_key_created",
        actor=actor,
        detail=(
            f"API key '{name}' ({row.prefix}...) created "
            f"with scope '{scope}'."
        ),
    )
    return row, raw_key


def authenticate_api_key(raw):
    """Resolve a raw API key to its active row, or ``None``.

    Unknown and revoked keys both return ``None``. Successful use
    stamps ``last_used_at`` (no audit row: too noisy per request).
    """
    from django.utils import timezone

    from .models import ApiKey

    if not raw or not isinstance(raw, str):
        return None
    row = ApiKey.objects.filter(key_hash=_hash_token(raw.strip())).first()
    if row is None or not row.is_active:
        return None
    row.last_used_at = timezone.now()
    row.save(update_fields=["last_used_at"])
    return row


def revoke_api_key(row, actor=None):
    """Revoke an API key. Idempotent; returns the row."""
    from django.utils import timezone

    if row.revoked_at is not None:
        return row
    row.revoked_at = timezone.now()
    row.save(update_fields=["revoked_at"])
    _write_audit(
        "api_key_revoked",
        actor=actor,
        detail=f"API key '{row.name}' ({row.prefix}...) revoked.",
    )
    return row


def api_key_allows(row, scope) -> bool:
    """True if ``row`` may act at ``scope``; generate implies read.

    Pure helper: ``row`` may be an ``ApiKey`` row, a mapping, or
    ``None``. Revoked keys and unknown scopes allow nothing.
    """
    if row is None:
        return False
    wanted = (scope or "").strip().lower()
    if wanted not in API_KEY_SCOPES:
        return False
    if _row_value(row, "revoked_at", None) is not None:
        return False
    granted = str(_row_value(row, "scope", "") or "").strip().lower()
    if granted == "generate":
        return True
    return granted == "read" and wanted == "read"


def notification_channel_configured(channel) -> bool:
    """True only if the school marked ``channel`` configured.

    Setting: ``EDUASSESS_NOTIFICATION_<CHANNEL>_CONFIGURED`` (default
    ``False``). Marking a channel configured is the school's promise
    that its own sender drains the outbox; EduAssess still sends
    nothing itself. Unknown channels raise ``ValueError``.
    """
    channel = (channel or "").strip().lower()
    if channel not in NOTIFICATION_CHANNELS:
        raise ValueError(
            f"unknown notification channel: {channel!r} "
            f"(expected one of {NOTIFICATION_CHANNELS})"
        )
    setting_name = f"EDUASSESS_NOTIFICATION_{channel.upper()}_CONFIGURED"
    try:
        return bool(_setting(setting_name, False))
    except Exception:
        return False


def _render_notification(channel, student_name, term, session,
                         school_name, report_url) -> tuple:
    """``(subject, body)`` for a report notification, via the core.

    The core template requires a session label; a blank session (the
    pre-v0.3 unspecified period) is rendered as "current session"
    rather than inventing a session name.
    """
    from eduassess.access import render_notification_template

    subject, body = render_notification_template(
        channel=channel,
        student_name=student_name,
        term=term,
        session=session or "current session",
        school_name=school_name,
        report_url=report_url,
    )
    return subject.strip()[:200], body.strip()


def queue_report_notification(student, term=None, session="",
                              channel="email", recipient="",
                              actor=None, report_url=""):
    """Queue a report notification in the outbox. Never sends.

    Status is ``pending`` only when the channel is marked configured
    and a recipient was supplied; otherwise ``not_configured`` with
    ``detail`` honestly saying why nothing will be delivered until
    the school configures a sender. Returns the outbox row.
    """
    from .models import NotificationOutbox

    if student is None or not getattr(student, "pk", None):
        raise ValueError("a saved student is required to queue a notification")
    channel = (channel or "").strip().lower()
    if channel not in NOTIFICATION_CHANNELS:
        raise ValueError(
            f"unknown notification channel: {channel!r} "
            f"(expected one of {NOTIFICATION_CHANNELS})"
        )
    term = normalise_term(term)
    session = normalise_session(session)
    recipient = (recipient or "").strip()[:254]
    try:
        school_name = _setting("EDUASSESS_SCHOOL_NAME", "School") or "School"
    except Exception:
        school_name = "School"
    subject, body = _render_notification(
        channel=channel,
        student_name=student.full_name,
        term=term,
        session=session,
        school_name=str(school_name),
        report_url=(report_url or "").strip(),
    )
    configured = notification_channel_configured(channel)
    if configured and recipient:
        status = NotificationOutbox.Status.PENDING
        detail = (
            f"Queued for the school's {channel} sender; "
            "EduAssess does not send notifications itself."
        )
    elif configured:
        status = NotificationOutbox.Status.NOT_CONFIGURED
        detail = (
            f"{channel} is marked configured but no recipient was "
            "supplied; nothing was sent."
        )
    else:
        status = NotificationOutbox.Status.NOT_CONFIGURED
        detail = (
            f"{channel} notifications are not configured (set "
            f"EDUASSESS_NOTIFICATION_{channel.upper()}_CONFIGURED and "
            "wire a sender to drain the outbox); queued only, "
            "nothing was sent."
            + ("" if recipient else " No recipient was supplied.")
        )
    row = NotificationOutbox.objects.create(
        student=student,
        channel=channel,
        recipient=recipient,
        subject=subject,
        body=body,
        status=status,
        term=term,
        session=session,
        detail=detail,
        created_by=actor if getattr(actor, "pk", None) else None,
    )
    _write_audit(
        "notification_queued",
        actor=actor,
        student=student,
        detail=(
            f"Queued {channel} report notification #{row.pk} for "
            f"{session} {term}; status {status}. Nothing sent by EduAssess."
        ),
    )
    return row


def pending_notifications(limit=100):
    """Open outbox rows (pending/not_configured), oldest first."""
    from .models import NotificationOutbox

    rows = (
        NotificationOutbox.objects.filter(
            status__in=NOTIFICATION_OPEN_STATUSES
        )
        .select_related("student")
        .order_by("created_at", "id")
    )
    if limit is None:
        return rows
    limit = int(limit)
    if limit <= 0:
        raise ValueError("limit must be a positive integer")
    return rows[:limit]


def _grade_distribution(results) -> dict:
    """Grade -> count across every subject result. Pure helper."""
    counts = {}
    for result in results:
        for subject in getattr(result, "subjects", ()) or ():
            grade = _row_value(subject, "grade", None)
            if grade:
                counts[str(grade)] = counts.get(str(grade), 0) + 1
    return dict(sorted(counts.items()))


def dashboard_data(term=None, session="") -> dict:
    """Staff dashboard aggregates for one term/session.

    Counts and analytics are computed from real rows/core results;
    ``ai_usage`` is :func:`ai_usage_summary` (provider-reported
    figures only, ``None`` when unknown).
    """
    from .models import AuditLog, CommentApproval, SchoolClass, Student

    term = normalise_term(term)
    session = normalise_session(session)
    results = ranked_results(term, session=session)
    recent_audit = [
        {
            "action": entry.action,
            "actor_label": (
                entry.actor_label
                or (str(entry.actor) if entry.actor_id else "system")
            ),
            "detail": entry.detail,
            "created_at": entry.created_at.isoformat(),
        }
        for entry in AuditLog.objects.select_related("actor")
        .order_by("-created_at", "-id")[:10]
    ]
    return {
        "term": term,
        "session": session,
        "class_count": SchoolClass.objects.count(),
        "student_count": Student.objects.filter(is_active=True).count(),
        "pending_approvals": CommentApproval.objects.filter(
            term=term, session=session, status=STATUS_PENDING
        ).count(),
        "approved_comments": CommentApproval.objects.filter(
            term=term, session=session, status__in=PRINTABLE_STATUSES
        ).count(),
        "ai_usage": ai_usage_summary(),
        "recent_audit": recent_audit,
        "subject_analytics": get_subject_analytics(results),
        "grade_distribution": _grade_distribution(results),
        "summary": summarise(results),
    }
