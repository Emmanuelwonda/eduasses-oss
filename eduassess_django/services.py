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
    """Weighted totals/grades/average for one student, via the core.

    With no explicit ``config`` the school's effective settings are
    used (v0.7 ``SchoolSettings`` row, else Django settings, else the
    core defaults -- see :func:`grading_config`).
    """
    return student_result(core_student, config or grading_config())


def compute_ranked(core_students: Iterable[CoreStudent],
                   config: Optional[GradingConfig] = None) -> list:
    """Rank students by average via the core gradebook."""
    return rank_students(list(core_students), config or grading_config())


def summarise(results) -> dict:
    """Class summary dict via the core gradebook."""
    return class_summary(list(results))


def result_to_dict(result, term: str = "", session: str = "",
                   moderated_subjects=None,
                   component_subjects=None) -> dict:
    """JSON-serialisable dict for one core ``StudentResult``.

    v1.3 moderation marker (additive, present only when it applies
    so the frozen shape is unchanged for unmoderated results): a
    subject whose score carries an *approved* moderation record gets
    ``"moderated": True``, and the result gets a top-level
    ``"moderated_subjects"`` list. ``moderated_subjects`` may be
    passed by callers that already hold the period's marker map
    (see :func:`moderated_subject_map`); when omitted it is looked
    up for this student/period, and any lookup failure (no Django,
    table absent) simply means no marker.
    """
    period_term = getattr(result, "term", "") or term
    period_session = getattr(result, "session", "") or session
    if moderated_subjects is None:
        moderated_subjects = moderated_subject_map(
            period_term, period_session,
            student_ids=[result.student_id],
        ).get(result.student_id, set())
    moderated = set(moderated_subjects or ())
    # v1.5: subjects whose CA is derived from recorded component
    # scores (derived CA wins over manual CA) are labelled
    # "ca_source": "components", present only when it applies.
    if component_subjects is None:
        component_subjects = component_subject_map(
            period_term, period_session,
            student_ids=[result.student_id],
        ).get(result.student_id, set())
    derived = set(component_subjects or ())
    subjects = []
    for s in result.subjects:
        entry = {"subject": s.subject, "total": s.total, "grade": s.grade}
        if s.subject in moderated:
            entry["moderated"] = True
        if s.subject in derived:
            entry["ca_source"] = "components"
        subjects.append(entry)
    data = {
        "student_id": result.student_id,
        "name": result.name,
        "class_name": result.class_name,
        "term": period_term,
        "session": period_session,
        "subjects": subjects,
        "total": round(sum(s["total"] for s in subjects), 2),
        "average": result.average,
        "position": result.position,
    }
    marked = [s["subject"] for s in subjects if s.get("moderated")]
    if marked:
        data["moderated_subjects"] = marked
    derived_marked = [
        s["subject"] for s in subjects
        if s.get("ca_source") == "components"
    ]
    if derived_marked:
        data["ca_derived_subjects"] = derived_marked
    return data


def get_broadsheet(results) -> dict:
    """Class broadsheet dict via the core (v0.3 ``eduassess.broadsheet``)."""
    from eduassess.broadsheet import broadsheet

    return broadsheet(list(results))


def get_subject_analytics(results, config: Optional[GradingConfig] = None,
                          pass_mark: float = 40.0) -> dict:
    """Per-subject analytics via the core (v0.3 ``eduassess.broadsheet``)."""
    from eduassess.broadsheet import subject_analytics

    return subject_analytics(
        list(results), config=config or grading_config(), pass_mark=pass_mark
    )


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
    # Mock and template (v1.1) suggestions are not AI calls and never
    # count against the monthly cap or the usage summary.
    return CommentApproval.objects.filter(
        created_at__year=now.year, created_at__month=now.month,
    ).exclude(provider="mock").exclude(provider="template").count()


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
    ).exclude(provider="mock").exclude(provider="template")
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


def moderated_subject_map(term: Optional[str] = None,
                          session: Optional[str] = "",
                          student_ids=None) -> dict:
    """``{student_id: {subject_name, ...}}`` for approved moderations.

    v1.3: only ``approved`` ``ModerationRecord`` rows mark a subject
    as moderated (proposed/rejected/reversed do not). Keyed by the
    school's ``student_id`` string, matching core results/broadsheet
    rows. Any failure -- no Django, settings unconfigured, table not
    migrated yet -- returns ``{}`` so pure-helper callers and
    pre-v1.3 installations simply show no marker.
    """
    try:
        from .models import ModerationRecord

        rows = ModerationRecord.objects.filter(
            status=ModerationRecord.Status.APPROVED,
            term=normalise_term(term),
            session=normalise_session(session),
        )
        if student_ids is not None:
            rows = rows.filter(student__student_id__in=list(student_ids))
        markers = {}
        for student_id, subject_name in rows.values_list(
            "student__student_id", "subject__name"
        ):
            markers.setdefault(student_id, set()).add(subject_name)
        return markers
    except Exception:
        return {}


def annotate_broadsheet_moderation(sheet, term: Optional[str] = None,
                                   session: Optional[str] = "") -> dict:
    """Add v1.3 ``moderated_subjects`` to broadsheet rows that have any.

    Additive and present-only-when-applicable, so the frozen
    broadsheet shape is unchanged for unmoderated cohorts. Rows are
    copied before annotation; the core's dict is never mutated.
    """
    markers = moderated_subject_map(term, session)
    if not markers:
        return sheet
    rows = []
    for row in sheet.get("rows", []):
        marked = sorted(
            markers.get(row.get("student_id"), set())
            & set((row.get("scores") or {}).keys())
        )
        if marked:
            row = dict(row)
            row["moderated_subjects"] = marked
        rows.append(row)
    annotated = dict(sheet)
    annotated["rows"] = rows
    return annotated


# --- v1.5 CA components -----------------------------------------------------
#
# Precedence: any recorded ComponentScore for a student/subject/
# term/session means the CA total derived from components (core
# eduassess.components.derive_ca_total; missing components excluded
# and weights renormalised, never zero) wins over the manually
# entered CA mark, and the subject is labelled ca_source=
# "components". No component scores = manual CA, exactly as before.

def configured_components() -> tuple:
    """Core AssessmentComponents from the stored configuration.

    Empty tuple when none are configured (or the table is
    unavailable, e.g. pre-v1.5 database): manual CA applies.
    """
    try:
        from eduassess.components import AssessmentComponent

        from .models import AssessmentComponent as ComponentRow

        return tuple(
            AssessmentComponent(
                name=row.name, max_score=row.max_score,
                weight=row.weight,
            )
            for row in ComponentRow.objects.all()
        )
    except Exception:
        return ()


def component_subject_map(term: Optional[str] = None,
                          session: Optional[str] = "",
                          student_ids=None) -> dict:
    """``{student_id: {subject_name, ...}}`` with component scores.

    The v1.5 twin of :func:`moderated_subject_map`: only subjects
    with at least one recorded component score in the period are
    marked (their CA is derived). Any failure returns ``{}``.
    """
    try:
        from .models import ComponentScore

        rows = ComponentScore.objects.filter(
            term=normalise_term(term),
            session=normalise_session(session),
        )
        if student_ids is not None:
            rows = rows.filter(student__student_id__in=list(student_ids))
        markers = {}
        for student_id, subject_name in rows.values_list(
            "student__student_id", "subject__name"
        ).distinct():
            markers.setdefault(student_id, set()).add(subject_name)
        return markers
    except Exception:
        return {}


def annotate_broadsheet_components(sheet, term: Optional[str] = None,
                                   session: Optional[str] = "") -> dict:
    """Add v1.5 ``ca_derived_subjects`` to broadsheet rows that have any.

    Additive and present-only-when-applicable, like the moderation
    annotation; rows are copied, never mutated.
    """
    markers = component_subject_map(term, session)
    if not markers:
        return sheet
    rows = []
    for row in sheet.get("rows", []):
        marked = sorted(
            markers.get(row.get("student_id"), set())
            & set((row.get("scores") or {}).keys())
        )
        if marked:
            row = dict(row)
            row["ca_derived_subjects"] = marked
        rows.append(row)
    annotated = dict(sheet)
    annotated["rows"] = rows
    return annotated


def _component_scores_by_subject(db_student, term, session) -> dict:
    """``{subject_id: {component_name: score}}`` for one student/period."""
    prefetched = getattr(
        db_student, "_prefetched_objects_cache", {}
    ).get("component_scores")
    if prefetched is not None:
        rows = [
            row for row in prefetched
            if row.term == term and row.session == session
        ]
    elif getattr(db_student, "pk", None) is None:
        return {}
    else:
        try:
            rows = list(
                db_student.component_scores.filter(
                    term=term, session=session
                ).select_related("component")
            )
        except Exception:
            return {}
    grouped = {}
    for row in rows:
        grouped.setdefault(row.subject_id, {})[row.component.name] = (
            row.score
        )
    return grouped


def registered_subject_ids(db_student, term: Optional[str] = None,
                           session: Optional[str] = ""):
    """Registered ``Subject`` pks for a student/period, or ``None``.

    ``None`` means *no* registrations exist for the student in that
    term/session, which is the pre-v1.2 legacy behaviour: every
    scored subject counts. A non-empty set means only those subjects
    count (see ``student_to_core``). Reads the
    ``subject_registrations`` prefetch cache when present
    (``ranked_results`` prefetches this period's registrations, so
    the cohort path stays one query); a prefetch that does not cover
    the requested period would read as ``None``, the same caveat the
    scores prefetch already carries.
    """
    term = normalise_term(term)
    session = normalise_session(session)
    prefetched = getattr(
        db_student, "_prefetched_objects_cache", {}
    ).get("subject_registrations")
    if prefetched is not None:
        ids = {
            row.subject_id for row in prefetched
            if row.term == term and row.session == session
        }
        return ids or None
    if getattr(db_student, "pk", None) is None:
        return None
    from .models import StudentSubjectRegistration

    ids = set(
        StudentSubjectRegistration.objects.filter(
            student=db_student, term=term, session=session
        ).values_list("subject_id", flat=True)
    )
    return ids or None


def derived_attendance_summary(db_student, term: Optional[str] = None,
                               session: Optional[str] = ""):
    """Core ``AttendanceSummary`` derived from daily register records.

    Counting rules (v1.2): ``days_present`` = present + late (a late
    student was at school), ``days_absent`` = absent, and excused
    days count toward ``total_days`` only -- neither present nor
    absent, so they lower the percentage without being recorded as
    absence. ``total_days`` is every daily record stored for the
    student in the term/session. Returns ``None`` when there are no
    daily records. An explicit ``Attendance`` summary row for the
    period takes precedence over this derivation (see
    ``report_extras``); this function only derives.
    """
    from eduassess.domains import AttendanceSummary

    if getattr(db_student, "pk", None) is None:
        return None
    from django.db.models import Count

    from .models import AttendanceRecord

    term = normalise_term(term)
    session = normalise_session(session)
    counts = {
        row["status"]: row["n"]
        for row in AttendanceRecord.objects.filter(
            student=db_student, term=term, session=session
        ).values("status").annotate(n=Count("id"))
    }
    total = sum(counts.values())
    if not total:
        return None
    return AttendanceSummary(
        days_present=counts.get("present", 0) + counts.get("late", 0),
        days_absent=counts.get("absent", 0),
        total_days=total,
    )


def student_to_core(db_student, term: Optional[str] = None,
                    session: Optional[str] = "",
                    components=None) -> CoreStudent:
    """Convert one ``Student`` row (plus its scores for term/session) to core.

    v1.2: when subject registrations exist for the student in this
    term/session, score rows in unregistered subjects are excluded
    here, so results, broadsheet, analytics and report cards all
    count registered subjects only. The score rows themselves stay
    stored. With no registrations, behaviour is exactly pre-v1.2.

    v1.5: when component scores are recorded for a subject, the CA
    derived from them (scaled to that score row's CA maximum) wins
    over the manual CA mark. ``components`` may carry the configured
    core components (``ranked_results`` fetches them once for the
    cohort); when omitted they are read from the database.
    """
    term = normalise_term(term)
    session = normalise_session(session)
    prefetched = getattr(
        db_student, "_prefetched_objects_cache", {}
    ).get("scores")
    if prefetched is not None:
        # ranked_results prefetches this period's scores (with subject)
        # for the whole cohort in one query; filtering here in Python
        # keeps an unfiltered prefetch correct too, and avoids one
        # score query per student (the old N+1).
        rows = [
            row for row in prefetched
            if row.term == term and row.session == session
        ]
        rows.sort(key=lambda row: row.subject.name)
    else:
        rows = (
            db_student.scores.filter(term=term, session=session)
            .select_related("subject")
            .order_by("subject__name")
        )
    rows = list(rows)
    registered = registered_subject_ids(db_student, term, session)
    if registered is not None:
        rows = [row for row in rows if row.subject_id in registered]
    # v1.5 derived-CA precedence (see configured_components).
    if components is None:
        components = configured_components()
    if components and rows:
        from eduassess.components import derive_ca_total

        by_subject = _component_scores_by_subject(
            db_student, term, session
        )
        if by_subject:
            derived_rows = []
            for row in rows:
                recorded = by_subject.get(row.subject_id)
                if not recorded:
                    derived_rows.append(row)
                    continue
                derived = derive_ca_total(
                    recorded, components, row.ca_max
                )
                if derived is None:
                    derived_rows.append(row)
                    continue
                derived_rows.append({
                    "subject": row.subject.name,
                    "ca_score": derived.total,
                    "exam_score": row.exam_score,
                    "ca_max": row.ca_max,
                    "exam_max": row.exam_max,
                })
            rows = derived_rows
    class_name = db_student.school_class.name if db_student.school_class_id else ""
    return score_rows_to_core_student(
        db_student.student_id, db_student.full_name, class_name, rows,
        term=term, session=session,
    )


def ranked_results(term: Optional[str] = None, school_class_id=None,
                   config: Optional[GradingConfig] = None,
                   session: Optional[str] = "", user=None) -> list:
    """Ranked core results for active students, optionally per class.

    Students with no scores in the term are included with average 0.0
    so staff can see who is missing marks; ranking is the core's.
    ``user`` (v1.1, additive): when teacher-scope enforcement is on
    and the user is a non-exempt staff user, only their assigned
    classes are included (intersected with ``school_class_id``).
    ``user=None`` (system/API-key callers) is unaffected.
    """
    from django.db.models import Prefetch

    from .models import (
        ComponentScore, Score, Student, StudentSubjectRegistration,
    )

    term = normalise_term(term)
    session = normalise_session(session)
    students = (
        Student.objects.filter(is_active=True)
        .select_related("school_class")
        .prefetch_related(
            Prefetch(
                "scores",
                queryset=(
                    Score.objects.filter(term=term, session=session)
                    .select_related("subject")
                    .order_by("subject__name")
                ),
            ),
            # v1.2: this period's subject registrations, so
            # student_to_core's registered-only filtering does not
            # become one query per student.
            Prefetch(
                "subject_registrations",
                queryset=StudentSubjectRegistration.objects.filter(
                    term=term, session=session
                ),
            ),
            # v1.5: this period's CA component scores, so derived-CA
            # precedence does not become one query per student.
            Prefetch(
                "component_scores",
                queryset=(
                    ComponentScore.objects.filter(
                        term=term, session=session
                    ).select_related("component")
                ),
            ),
        )
    )
    if school_class_id:
        students = students.filter(school_class_id=school_class_id)
    if teacher_scope_applies(user):
        students = students.filter(
            school_class_id__in=assigned_class_ids(user)
        )
    components = configured_components()
    core_students = [
        student_to_core(s, term, session, components=components)
        for s in students
    ]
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
                         session: Optional[str] = "", source: str = "csv") -> dict:
    """Persist core students/scores parsed from CSV/XLSX. Returns counts.

    ``source`` (``"csv"`` default, ``"xlsx"`` from the spreadsheet
    import) only labels the audit action: ``csv_import``/``xlsx_import``.

    Existing students (by ``student_id``), subjects (by name) and
    scores (by student/subject/term/session) are updated rather than
    duplicated, so re-importing a corrected CSV is safe. A term/session
    carried on a core student (from the CSV's term/session columns)
    wins over the ``term``/``session`` arguments, which are fallbacks.

    v1.5: ``component:<name>`` CSV columns (carried as
    ``SubjectScore.component_scores``) import as ComponentScore rows
    -- the component must already be configured in school settings,
    because the CSV carries no maximum/weight; an unknown component
    name or an out-of-range mark rejects the whole import before
    anything is written. A ``credit_units`` column sets the
    subject's credit units (absent/blank leaves stored units alone).
    Counts gain a ``component_scores`` key.
    """
    from django.db import transaction

    from .models import (
        AssessmentComponent, ComponentScore, SchoolClass, Score,
        Student, Subject,
    )

    fallback_term = normalise_term(term)
    fallback_session = normalise_session(session)
    # v1.1 teacher scope: validate every row before writing anything,
    # so a rejected import imports nothing at all. No-op when
    # enforcement is off, the actor is exempt, or the actor is not a
    # staff user (system/API-key imports are unaffected).
    validate_import_scope(
        core_students, actor, term=fallback_term, session=fallback_session
    )
    # v1.5: validate component columns before writing anything.
    component_by_key = {
        row.name.casefold(): row
        for row in AssessmentComponent.objects.all()
    }
    for core_student in core_students:
        for score in core_student.scores:
            for name, value in getattr(score, "component_scores", ()):
                component = component_by_key.get(name.casefold())
                if component is None:
                    raise ValueError(
                        f"unknown CA component {name!r}: configure it "
                        "in school settings before importing "
                        "component columns (nothing was imported)"
                    )
                if not 0 <= value <= component.max_score:
                    raise ValueError(
                        f"component {component.name!r} score {value:g} "
                        f"for student {core_student.student_id} is "
                        f"outside 0..{component.max_score:g} "
                        "(nothing was imported)"
                    )
    counts = {
        "students": 0, "scores": 0, "classes": 0, "subjects": 0,
        "component_scores": 0,
    }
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
                units = getattr(score, "credit_units", None)
                if units is not None:
                    subject, created = Subject.objects.update_or_create(
                        name=score.subject,
                        defaults={"credit_units": units},
                    )
                else:
                    subject, created = Subject.objects.get_or_create(
                        name=score.subject
                    )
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
                for name, value in getattr(
                    score, "component_scores", ()
                ):
                    ComponentScore.objects.update_or_create(
                        student=student,
                        subject=subject,
                        component=component_by_key[name.casefold()],
                        term=term,
                        session=session,
                        defaults={"score": value},
                    )
                    counts["component_scores"] += 1
        _write_audit(
            f"{source}_import" if source in ("csv", "xlsx") else "csv_import",
            actor=actor,
            detail=(
                f"Imported {counts['scores']} score(s) for "
                f"{counts['students']} student(s), period(s) "
                f"{sorted(periods)}."
            ),
        )
    # Scores changed: invalidate cached broadsheet/analytics.
    bump_cache_version()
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
                 config: Optional[GradingConfig] = None,
                 user=None) -> list:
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
        term, school_class_id=school_class_id, config=config, session=session,
        user=user,
    )
    db_by_student_id = {
        s.student_id: s
        for s in Student.objects.filter(
            student_id__in=[r.student_id for r in results]
        ).select_related("school_class")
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
        entry_kwargs = {}
        # v1.1: explicit secret-derived verification code per entry,
        # when the core BulkEntry accepts one (it does from v1.1).
        import dataclasses

        if dataclasses.is_dataclass(BulkEntry) and "verification_code" in {
            f.name for f in dataclasses.fields(BulkEntry)
        }:
            try:
                entry_kwargs["verification_code"] = report_verification_code(
                    result, term, session
                )
            except ImportError:
                entry_kwargs = {}
        entries.append(BulkEntry(
            result, workflow,
            scores=raw_scores.get(db_student.pk) if db_student else None,
            extras=(
                report_extras(db_student, term, session)
                if db_student else None
            ),
            **entry_kwargs,
        ))
    return entries


def build_bulk_zip(term: Optional[str] = None, session: Optional[str] = "",
                   school_class_id=None, school_name: str = "",
                   config: Optional[GradingConfig] = None,
                   branding=None, layout=None, user=None):
    """Return ``(zip_bytes, manifest)`` of approved-only report PDFs.

    Branding/layout default to the school's effective branding/layout
    (v0.8) and are passed to the core bulk builder when it accepts
    them; ``school_name`` still overrides the printed name for
    backwards compatibility with pre-v0.8 callers.
    """
    import inspect

    from eduassess.bulk import build_bulk_report_zip

    if branding is None:
        branding = effective_branding()
    if layout is None:
        layout = effective_layout()
    entries = bulk_entries(
        term, session=session, school_class_id=school_class_id, config=config,
        user=user,
    )
    kwargs = {
        "school_name": school_name or branding.name,
        "term": normalise_term(term),
    }
    params = inspect.signature(build_bulk_report_zip).parameters
    if "branding" in params:
        kwargs["branding"] = branding
    if "layout" in params:
        kwargs["layout"] = layout
    if "verification_secret" in params:
        # v1.1: printed codes are derived with the school secret
        # (EDUASSESS_VERIFICATION_SECRET or SECRET_KEY), matching the
        # single-report and guardian codes. Per-entry explicit codes
        # set in bulk_entries carry the same derivation.
        kwargs["verification_secret"] = verification_secret()
    if "session" in params:
        kwargs["session"] = normalise_session(session)
    return build_bulk_report_zip(entries, **kwargs)


# ---------------------------------------------------------------------------
# v0.4: report-card domains, roles, promotion, transcript, CSV dry run
# ---------------------------------------------------------------------------

TEACHER_GROUP_DEFAULT = "EduAssess Teachers"
APPROVER_GROUP_DEFAULT = "EduAssess Approvers"
# v1.9: clinic (health) role. Membership is the only way in besides
# superuser -- being staff (or a teacher/approver) is NOT enough.
HEALTH_GROUP_DEFAULT = "EduAssess Health"


def _setting(name, default=None):
    try:
        from django.conf import settings

        return getattr(settings, name, default)
    except Exception:
        # No Django installed, or settings not configured: the pure
        # helpers fall back to their defaults instead of crashing.
        return default


def teacher_group_name() -> str:
    return _setting("EDUASSESS_TEACHER_GROUP", TEACHER_GROUP_DEFAULT)


def approver_group_name() -> str:
    return _setting("EDUASSESS_APPROVER_GROUP", APPROVER_GROUP_DEFAULT)


def health_group_name() -> str:
    """Auth group whose members may see clinic records (v1.9)."""
    return _setting("EDUASSESS_HEALTH_GROUP", HEALTH_GROUP_DEFAULT)


def is_health_staff(user) -> bool:
    """Superusers and health-group members only (v1.9 clinic).

    Staff status alone is deliberately NOT enough: clinic staff
    notes are health-role-only, so a teacher/approver who is not in
    the health group gets no clinic access.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    return health_group_name() in _user_group_names(user)


def currency_label() -> str:
    """School-configured fee currency label (v1.9), or ``""``.

    Resolution: ``SchoolSettings.currency_label`` row, then the
    ``EDUASSESS_CURRENCY_LABEL`` Django setting, then ``""``. It is
    a printed label only -- amounts are never converted.
    """
    row = school_settings_row()
    if row is not None:
        label = (getattr(row, "currency_label", "") or "").strip()
        if label:
            return label
    return str(_setting("EDUASSESS_CURRENCY_LABEL", "") or "").strip()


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


def can_decide_moderation(user, proposer_id=None,
                          separation_enabled=None,
                          require_approver=None) -> Optional[str]:
    """None if ``user`` may approve/reject/reverse a moderation, else why.

    v1.3, mirroring :func:`can_decide_comment`: staff may decide by
    default; with ``EDUASSESS_REQUIRE_APPROVER_GROUP`` only approvers
    may; with ``EDUASSESS_SEPARATION_OF_DUTIES`` the staff member who
    proposed the change cannot decide it themselves -- another
    approver must. The same gate covers reversing an approved
    record, so undoing a moderation is never easier than approving
    one.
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
            "may decide score moderations"
        )
    if separation_enabled is None:
        separation_enabled = separation_of_duties_enabled()
    if (
        separation_enabled
        and proposer_id is not None
        and getattr(user, "pk", None) == proposer_id
    ):
        return (
            "separation of duties: the staff member who proposed this "
            "moderation cannot decide it; another approver must decide"
        )
    return None


def ensure_role_groups():
    """Create the teacher/approver/health auth groups if missing.

    Returns ``(teacher, approver)`` as before (existing callers
    unpack two); the v1.9 health group is created alongside so
    clinic access can be granted in the admin, and is available
    via :func:`health_group_name`.
    """
    from django.contrib.auth.models import Group

    teacher, _ = Group.objects.get_or_create(name=teacher_group_name())
    approver, _ = Group.objects.get_or_create(name=approver_group_name())
    Group.objects.get_or_create(name=health_group_name())
    return teacher, approver


def domain_config():
    """Core DomainConfig from the school's effective domain traits.

    Resolution order (v0.7): ``SchoolSettings.domain_traits`` row,
    then the ``EDUASSESS_DOMAIN_TRAITS`` Django setting, then the
    core example traits. Shape either way:
    ``{"affective": [...], "psychomotor": [...]}``. Example traits
    are labelled examples in the core, not a national standard;
    schools configure their own lists.
    """
    from eduassess.domains import DomainConfig

    configured = effective_school_settings()["domain_traits"] or {}
    kwargs = {}
    if configured.get("affective"):
        kwargs["affective_traits"] = tuple(configured["affective"])
    if configured.get("psychomotor"):
        kwargs["psychomotor_traits"] = tuple(configured["psychomotor"])
    return DomainConfig(**kwargs)


def promotion_rules():
    """Core PromotionRules from the school's effective promotion rules.

    Resolution order (v0.7): ``SchoolSettings.promotion_rules`` row,
    then the ``EDUASSESS_PROMOTION_RULES`` Django setting, then the
    core defaults. Shape either way: ``{"min_average": 40,
    "max_failed_subjects": 2, "pass_mark": 40, "core_subjects":
    ["Mathematics", "English"], "core_pass_mark": 40}``. Defaults
    are examples only.
    """
    from eduassess.domains import PromotionRules

    configured = dict(effective_school_settings()["promotion_rules"] or {})
    if "core_subjects" in configured:
        configured["core_subjects"] = tuple(configured["core_subjects"])
    return PromotionRules(**configured)


def _parsed_core_students_csv(text: str) -> list:
    """Core students parsed from CSV text, skipping error rows.

    Uses the core parser's error-collecting internal so a dry run can
    still warn about the rows that *did* parse; returns ``[]`` if
    that internal is unavailable in this core checkout.
    """
    try:
        from eduassess.csv_io import _parse_students_csv
    except ImportError:
        return []
    students, _errors, _rows = _parse_students_csv(text)
    return students


def _registration_warnings(core_students, term=None, session="") -> list:
    """Advisory warnings for scores in unregistered subjects (v1.2).

    One warning per parsed score whose subject is not registered for
    that student in the row's term/session (the file's own
    term/session win; ``term``/``session`` are the same fallbacks the
    import uses). Students with no registrations in the period get
    no warnings (legacy behaviour: every subject counts). Warnings
    never affect ``valid``: the score still imports and is stored,
    it just will not count toward results while registrations exist
    without it. Shape: ``{"student_id", "subject", "term",
    "session", "message"}`` -- no line number, because the core
    parser aggregates rows per student before this check.

    Advisory only: with Django unconfigured, the app registry not
    ready, or the registration table unavailable, this returns
    ``[]`` rather than breaking a dry run that previously needed no
    database at all.
    """
    if not core_students:
        return []
    try:
        from django.apps import apps
        from django.conf import settings

        if not settings.configured or not apps.ready:
            return []
        from .models import StudentSubjectRegistration

        registered = {}
        rows = StudentSubjectRegistration.objects.filter(
            student__student_id__in=[s.student_id for s in core_students]
        ).values_list(
            "student__student_id", "subject__name", "term", "session"
        )
        for student_id, subject_name, reg_term, reg_session in rows:
            registered.setdefault(
                (student_id, reg_term, reg_session), set()
            ).add(subject_name)
    except Exception:
        return []
    fallback_term = normalise_term(term)
    fallback_session = normalise_session(session)
    warnings = []
    for core_student in core_students:
        row_term = normalise_term(
            getattr(core_student, "term", "") or fallback_term
        )
        row_session = normalise_session(
            getattr(core_student, "session", "") or fallback_session
        )
        subjects = registered.get(
            (core_student.student_id, row_term, row_session)
        )
        if not subjects:
            continue  # no registrations: legacy, nothing to warn about
        for score in core_student.scores:
            if score.subject not in subjects:
                period = f"{row_session} {row_term}".strip()
                warnings.append({
                    "student_id": core_student.student_id,
                    "subject": score.subject,
                    "term": row_term,
                    "session": row_session,
                    "message": (
                        f"subject {score.subject!r} is not registered "
                        f"for student {core_student.student_id!r} "
                        f"({period}); the score will be stored but "
                        "will not count toward results unless the "
                        "subject is registered"
                    ),
                })
    return warnings


def _component_warnings(core_students) -> list:
    """Advisory warnings for unconfigured ``component:`` columns (v1.5).

    The import itself rejects unknown components before writing; the
    dry run flags them as warnings (never affecting ``valid``, like
    the registration warnings) so staff see the problem first.
    """
    names = {
        name
        for student in core_students or []
        for score in student.scores
        for name, _value in getattr(score, "component_scores", ())
    }
    if not names:
        return []
    try:
        from django.apps import apps
        from django.conf import settings

        if not settings.configured or not apps.ready:
            return []
        from .models import AssessmentComponent

        configured = {
            name.casefold()
            for name in AssessmentComponent.objects.values_list(
                "name", flat=True
            )
        }
    except Exception:
        return []
    return [
        {
            "student_id": "",
            "subject": "",
            "term": "",
            "session": "",
            "message": (
                f"CA component {name!r} is not configured in school "
                "settings; importing this file will be rejected "
                "until it is configured (the CSV carries no "
                "maximum/weight for it)"
            ),
        }
        for name in sorted(names)
        if name.casefold() not in configured
    ]


def dry_run_csv(text: str, term=None, session="") -> dict:
    """Validate CSV text without importing: row errors, counts, valid flag.

    Additive v1.2 key: ``warnings`` (see ``_registration_warnings``)
    flags scores in subjects the student is not registered for in
    that term/session. ``term``/``session`` are fallbacks for rows
    without their own, matching the import. Warnings never make
    ``valid`` False.
    """
    from eduassess.csv_io import validate_students_csv

    report = validate_students_csv(text)
    parsed = _parsed_core_students_csv(text)
    report["warnings"] = _registration_warnings(
        parsed, term=term, session=session
    ) + _component_warnings(parsed)
    return report


def report_extras(db_student, term: Optional[str] = None,
                  session: Optional[str] = ""):
    """Core ReportCardExtras from stored rows for one term/session.

    Only a *finalized* promotion decision is included; drafts and
    unresolved reviews never print. Domain ratings for traits no
    longer in the school's configured list are omitted rather than
    crashing the report card. Attendance precedence (v1.2): an
    explicit ``Attendance`` summary row wins; otherwise the summary
    is derived from daily ``AttendanceRecord`` rows (see
    ``derived_attendance_summary`` for the counting rules).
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
        # Precedence (v1.2): an explicit term summary recorded by
        # hand wins over the daily register derivation below.
        attendance = AttendanceSummary(
            days_present=row.days_present,
            days_absent=row.days_absent,
            total_days=row.total_days,
        )
    else:
        attendance = derived_attendance_summary(db_student, term, session)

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
                   school_class_id=None, user=None) -> list:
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
    if teacher_scope_applies(user):
        rows = rows.filter(
            student__school_class_id__in=assigned_class_ids(user)
        )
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
    """Core cumulative Transcript across every recorded term/session.

    v1.5: when subjects carry credit units, the transcript gains a
    semester-GPA section per term and a CGPA; with no units it is
    exactly the pre-v1.5 transcript.
    """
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
    units = subject_credit_units()
    if units:
        return build_transcript(
            results, credit_units=units,
            grade_point_scale=grade_point_scale(),
        )
    return build_transcript(results)


# --- v1.5 tertiary GPA summary + intervention list -------------------------
#
# Staff-only surfaces (the views enforce it; guardians never see
# either). GPA figures come from the core (eduassess.gpa) over the
# ordinary ranked results, so component-derived CA and registered-
# subject filtering already apply. Intervention flags come from the
# core rules (eduassess.intervention) over current-period subject
# totals, recorded term averages and attendance (explicit summary
# wins over the daily register, the established precedence).

def class_gpa_summary_data(term=None, session="", school_class_id=None,
                           user=None) -> dict:
    """Per-student semester GPA + class summary for a period.

    ``has_credit_units`` is False when no subject carries units --
    callers show the not-configured state and behaviour is otherwise
    unchanged. Students with no unit-bearing subjects get
    ``gpa: None`` (no data, never 0) and stay out of the summary
    denominator, which is stated in ``summary``.
    """
    from eduassess.gpa import (
        CourseResult, class_gpa_summary, semester_gpa,
    )

    term = normalise_term(term)
    session = normalise_session(session)
    units = subject_credit_units()
    scale = grade_point_scale()
    results = ranked_results(
        term, school_class_id=school_class_id, session=session,
        user=user,
    )
    rows = []
    for result in results:
        semester = semester_gpa(
            [
                CourseResult(
                    subject=s.subject, total=s.total,
                    credit_units=units.get(s.subject),
                )
                for s in result.subjects
            ],
            scale,
        )
        rows.append({
            "student_id": result.student_id,
            "name": result.name,
            "class_name": result.class_name,
            "average": result.average if result.subjects else None,
            "gpa": semester.gpa,
            "credit_units": semester.total_credit_units,
            "quality_points": round(semester.quality_points, 4),
            "excluded_subjects": list(semester.excluded_subjects),
        })
    return {
        "term": term,
        "session": session,
        "has_credit_units": bool(units),
        "scale_is_example": not (
            effective_school_settings().get("gpa_scale")
        ),
        "rows": rows,
        "summary": class_gpa_summary([row["gpa"] for row in rows]),
    }


def _attendance_for_students(student_pks, term, session) -> dict:
    """``{student_pk: (present, total)}``; explicit summary wins.

    Present counts present + late from the daily register (the
    established counting rules); an explicit ``Attendance`` summary
    row for the period takes precedence over the register.
    """
    from django.db.models import Count

    from .models import Attendance, AttendanceRecord

    attendance = {}
    register = {}
    for row in AttendanceRecord.objects.filter(
        student_id__in=student_pks, term=term, session=session
    ).values("student_id", "status").annotate(n=Count("id")):
        entry = register.setdefault(row["student_id"], [0, 0])
        entry[1] += row["n"]
        if row["status"] in ("present", "late"):
            entry[0] += row["n"]
    for pk, (present, total) in register.items():
        if total:
            attendance[pk] = (present, total)
    for row in Attendance.objects.filter(
        student_id__in=student_pks, term=term, session=session
    ):
        attendance[row.student_id] = (row.days_present, row.total_days)
    return attendance


def intervention_list_data(term=None, session="", school_class_id=None,
                           user=None) -> dict:
    """Flagged students with reasons + denominators for a period.

    Trend inputs are the recorded term averages up to and including
    the selected period (chronological by session/term label);
    students with no scores in a term contribute no average for it.
    ``students_assessed`` is the ranked cohort size for the period.
    """
    from eduassess.intervention import (
        InterventionStudent, TermAverage, flag_interventions,
    )

    from .models import Score, Student

    term = normalise_term(term)
    session = normalise_session(session)
    rules = intervention_rules()
    results = ranked_results(
        term, school_class_id=school_class_id, session=session,
        user=user,
    )
    students_by_id = {
        row.student_id: row
        for row in Student.objects.filter(
            student_id__in=[r.student_id for r in results]
        )
    }
    # Recorded periods up to the selected one, for trend averages.
    periods = sorted({
        (row_session, row_term)
        for row_session, row_term in Score.objects.filter(
            student__student_id__in=[r.student_id for r in results]
        ).values_list("session", "term").distinct()
        if (row_session, row_term) <= (session, term)
    })
    if (session, term) not in periods:
        periods.append((session, term))
        periods.sort()
    averages = {}  # student_id -> [TermAverage]
    for period_session, period_term in periods:
        if (period_session, period_term) == (session, term):
            period_results = results
        else:
            period_results = ranked_results(
                period_term, school_class_id=school_class_id,
                session=period_session, user=user,
            )
        for result in period_results:
            if result.subjects:
                averages.setdefault(result.student_id, []).append(
                    TermAverage(
                        session=period_session, term=period_term,
                        average=result.average,
                    )
                )
    attendance = _attendance_for_students(
        [row.pk for row in students_by_id.values()], term, session
    )
    inputs = []
    for result in results:
        db_student = students_by_id.get(result.student_id)
        present_total = (
            attendance.get(db_student.pk) if db_student else None
        )
        inputs.append(InterventionStudent(
            student_id=result.student_id,
            name=result.name,
            class_name=result.class_name,
            subject_totals=tuple(
                (s.subject, s.total) for s in result.subjects
            ),
            term_averages=tuple(averages.get(result.student_id, ())),
            attendance_present=(
                present_total[0] if present_total else None
            ),
            attendance_total=(
                present_total[1] if present_total else None
            ),
        ))
    flags = flag_interventions(inputs, rules)
    return {
        "term": term,
        "session": session,
        "rules": rules.to_dict(),
        "rules_are_examples": not (
            effective_school_settings().get("intervention_rules")
        ),
        "students_assessed": len(results),
        "flagged": len(flags),
        "flags": [flag.to_dict() for flag in flags],
    }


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
        GuardianAccessLink.objects.select_related(
            "student", "student__school_class"
        )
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


def dashboard_data(term=None, session="", user=None) -> dict:
    """Staff dashboard aggregates for one term/session.

    Counts and analytics are computed from real rows/core results;
    ``ai_usage`` is :func:`ai_usage_summary` (provider-reported
    figures only, ``None`` when unknown).
    """
    from .models import AuditLog, CommentApproval, SchoolClass, Student

    term = normalise_term(term)
    session = normalise_session(session)
    results = ranked_results(term, session=session, user=user)
    scoped = teacher_scope_applies(user)
    class_ids = assigned_class_ids(user) if scoped else None
    audit_qs = AuditLog.objects.select_related("actor")
    if scoped:
        from django.db.models import Q as _Q

        audit_qs = audit_qs.filter(
            _Q(student__school_class_id__in=class_ids)
            | _Q(actor_id=getattr(user, "pk", None))
        )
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
        for entry in audit_qs.order_by("-created_at", "-id")[:10]
    ]
    classes_qs = SchoolClass.objects.all()
    students_qs = Student.objects.filter(is_active=True)
    pending_qs = CommentApproval.objects.filter(
        term=term, session=session, status=STATUS_PENDING
    )
    approved_qs = CommentApproval.objects.filter(
        term=term, session=session, status__in=PRINTABLE_STATUSES
    )
    if scoped:
        classes_qs = classes_qs.filter(pk__in=class_ids)
        students_qs = students_qs.filter(school_class_id__in=class_ids)
        pending_qs = pending_qs.filter(
            student__school_class_id__in=class_ids
        )
        approved_qs = approved_qs.filter(
            student__school_class_id__in=class_ids
        )
    return {
        "term": term,
        "session": session,
        "class_count": classes_qs.count(),
        "student_count": students_qs.count(),
        "pending_approvals": pending_qs.count(),
        "approved_comments": approved_qs.count(),
        "ai_usage": ai_usage_summary(),
        "recent_audit": recent_audit,
        "subject_analytics": get_subject_analytics(results),
        "grade_distribution": _grade_distribution(results),
        "summary": summarise(results),
    }


# ---------------------------------------------------------------------------
# v0.7: school settings, score-entry grid, XLSX rows, backup/restore,
# audit viewer helpers, health check
# ---------------------------------------------------------------------------
#
# School settings resolution order, for every value:
#   1. the SchoolSettings singleton row (edited on the school-settings
#      page), when it exists -- JSON fields only when non-empty;
#   2. Django settings (EDUASSESS_CA_WEIGHT / EDUASSESS_EXAM_WEIGHT /
#      EDUASSESS_CA_MAX / EDUASSESS_EXAM_MAX / EDUASSESS_GRADE_BANDS /
#      EDUASSESS_DOMAIN_TRAITS / EDUASSESS_PROMOTION_RULES);
#   3. the core defaults (GradingConfig 40/60 weights, EXAMPLE_BANDS,
#      example domain traits, example promotion rules; score
#      maximums 40/60 as on the Score model).
# With no row and no Django settings the behaviour is exactly the
# pre-v0.7 behaviour.

DEFAULT_CA_WEIGHT = 40.0
DEFAULT_EXAM_WEIGHT = 60.0
DEFAULT_CA_MAX = 40.0
DEFAULT_EXAM_MAX = 60.0

_PROMOTION_NUMERIC_KEYS = ("min_average", "pass_mark", "core_pass_mark")
_PROMOTION_KEYS = _PROMOTION_NUMERIC_KEYS + ("max_failed_subjects", "core_subjects")
_DOMAIN_KEYS = ("affective", "psychomotor")


def default_grade_bands() -> list:
    """Core EXAMPLE_BANDS as JSON-ready dicts (examples, not a standard)."""
    from eduassess.models import EXAMPLE_BANDS

    return [
        {"label": band.label, "minimum": band.minimum, "maximum": band.maximum}
        for band in EXAMPLE_BANDS
    ]


def _is_number(value) -> bool:
    import math

    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def validate_grade_bands(value) -> list:
    """Normalise grade bands to ``[{label, minimum, maximum}, ...]``.

    Accepts dicts (``label``/``minimum``|``min``/``maximum``|``max``)
    or ``[label, minimum, maximum]`` triples. An empty list means
    "use the defaults" and normalises to ``[]``. Otherwise bands must
    be sorted by minimum, highest first (A band first, as in the core
    examples), must not overlap, and must lie within 0..100. Raises
    ``ValueError`` with a staff-readable message.
    """
    if value is None or value == []:
        return []
    if not isinstance(value, (list, tuple)):
        raise ValueError("grade bands must be a list of bands")
    bands = []
    labels = set()
    for entry in value:
        if isinstance(entry, Mapping):
            label = entry.get("label", entry.get("grade", ""))
            minimum = entry.get("minimum", entry.get("min"))
            maximum = entry.get("maximum", entry.get("max"))
        elif isinstance(entry, (list, tuple)) and len(entry) == 3:
            label, minimum, maximum = entry
        else:
            raise ValueError(
                "each grade band must be {label, minimum, maximum}"
            )
        label = str(label or "").strip()
        if not label:
            raise ValueError("grade band label must not be empty")
        if label in labels:
            raise ValueError(f"duplicate grade band label {label!r}")
        labels.add(label)
        if not _is_number(minimum) or not _is_number(maximum):
            raise ValueError(
                f"grade band {label!r} minimum/maximum must be numbers"
            )
        minimum, maximum = float(minimum), float(maximum)
        if not 0 <= minimum <= 100 or not 0 <= maximum <= 100:
            raise ValueError(
                f"grade band {label!r} bounds must be within 0..100"
            )
        if minimum > maximum:
            raise ValueError(
                f"grade band {label!r} minimum exceeds its maximum"
            )
        bands.append(
            {"label": label, "minimum": minimum, "maximum": maximum}
        )
    minimums = [band["minimum"] for band in bands]
    if minimums != sorted(minimums, reverse=True):
        raise ValueError(
            "grade bands must be sorted by minimum, highest first "
            "(e.g. A 70-100 before B 60-69.99)"
        )
    for higher, lower in zip(bands, bands[1:]):
        if lower["maximum"] >= higher["minimum"]:
            raise ValueError(
                f"grade bands {higher['label']!r} and {lower['label']!r} "
                "overlap"
            )
    return bands


def validate_domain_traits(value) -> dict:
    """Normalise domain traits; ``{}`` means "use the defaults".

    Shape: ``{"affective": [...], "psychomotor": [...]}`` -- either
    key may be omitted, but a present list must hold non-empty,
    duplicate-free trait names.
    """
    if value is None or value == {}:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(
            'domain traits must be an object like '
            '{"affective": [...], "psychomotor": [...]}'
        )
    unknown = set(value) - set(_DOMAIN_KEYS)
    if unknown:
        raise ValueError(
            f"unknown domain trait key(s): {sorted(unknown)} "
            f"(allowed: {list(_DOMAIN_KEYS)})"
        )
    cleaned = {}
    for domain in _DOMAIN_KEYS:
        if domain not in value:
            continue
        traits = value[domain]
        if not isinstance(traits, (list, tuple)) or not traits:
            raise ValueError(
                f"{domain} traits must be a non-empty list of names"
            )
        names = []
        for trait in traits:
            if not isinstance(trait, str) or not trait.strip():
                raise ValueError(
                    f"{domain} traits must be non-empty strings"
                )
            names.append(trait.strip())
        if len(set(names)) != len(names):
            raise ValueError(f"{domain} traits contain duplicates")
        cleaned[domain] = names
    return cleaned


def validate_promotion_rules(value) -> dict:
    """Normalise promotion rules; ``{}`` means "use the defaults".

    Known keys only: ``min_average``/``pass_mark``/``core_pass_mark``
    (numbers 0..100), ``max_failed_subjects`` (whole number >= 0),
    ``core_subjects`` (non-empty subject names, no duplicates).
    """
    if value is None or value == {}:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError("promotion rules must be an object of rule values")
    unknown = set(value) - set(_PROMOTION_KEYS)
    if unknown:
        raise ValueError(
            f"unknown promotion rule key(s): {sorted(unknown)} "
            f"(allowed: {list(_PROMOTION_KEYS)})"
        )
    cleaned = {}
    for key in _PROMOTION_NUMERIC_KEYS:
        if key in value:
            if not _is_number(value[key]) or not 0 <= value[key] <= 100:
                raise ValueError(f"{key} must be a number within 0..100")
            cleaned[key] = float(value[key])
    if "max_failed_subjects" in value:
        limit = value["max_failed_subjects"]
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
            raise ValueError(
                "max_failed_subjects must be a whole number >= 0"
            )
        cleaned["max_failed_subjects"] = limit
    if "core_subjects" in value:
        subjects = value["core_subjects"]
        if not isinstance(subjects, (list, tuple)):
            raise ValueError("core_subjects must be a list of subject names")
        names = []
        for subject in subjects:
            if not isinstance(subject, str) or not subject.strip():
                raise ValueError(
                    "core_subjects must be non-empty subject names"
                )
            names.append(subject.strip())
        if len(set(names)) != len(names):
            raise ValueError("core_subjects contains duplicates")
        cleaned["core_subjects"] = names
    return cleaned


def validate_gpa_scale(value) -> list:
    """Normalise a grade-point scale to JSON-ready dicts (v1.5).

    ``[]``/``None`` means "use the core example 5.0 scale" (labelled
    an example, not any institution's scale). Otherwise the core
    rules apply: unique labels, bounds within 0..100, no overlaps,
    points not negative.
    """
    if value is None or value == []:
        return []
    from eduassess.gpa import grade_point_scale_from_dicts

    return [
        band.to_dict()
        for band in grade_point_scale_from_dicts(value)
    ]


def validate_intervention_rules(value) -> dict:
    """Normalise intervention thresholds (v1.5); ``{}`` = examples.

    Known keys only (``core_subjects``, ``core_pass_mark``,
    ``decline_points``, ``attendance_min_percent``); the core
    ``InterventionRules`` validation is the rule set.
    """
    if value is None or value == {}:
        return {}
    from eduassess.intervention import intervention_rules_from_dict

    rules = intervention_rules_from_dict(value)
    cleaned = {}
    if "core_subjects" in value:
        cleaned["core_subjects"] = list(rules.core_subjects)
    for key in ("core_pass_mark", "decline_points",
                "attendance_min_percent"):
        if key in value:
            cleaned[key] = getattr(rules, key)
    return cleaned


def school_settings_errors(values) -> dict:
    """Field -> [messages] for school-settings values; ``{}`` if valid.

    ``values`` is a mapping with any of ``ca_weight``, ``exam_weight``,
    ``ca_max``, ``exam_max``, ``grade_bands``, ``domain_traits``,
    ``promotion_rules``. Pure: used by the model, the form, backup
    restore and the tests, so the rules cannot drift.
    """
    errors = {}

    def add(field, message):
        errors.setdefault(field, []).append(message)

    ca_weight = values.get("ca_weight", DEFAULT_CA_WEIGHT)
    exam_weight = values.get("exam_weight", DEFAULT_EXAM_WEIGHT)
    for field, weight in (("ca_weight", ca_weight),
                          ("exam_weight", exam_weight)):
        if not _is_number(weight) or not 0 <= weight <= 100:
            add(field, "Weight must be a number within 0..100.")
    if (
        _is_number(ca_weight) and _is_number(exam_weight)
        and abs((ca_weight + exam_weight) - 100.0) > 1e-6
    ):
        add(
            "exam_weight",
            "CA weight + exam weight must equal 100 "
            f"(currently {ca_weight} + {exam_weight}).",
        )
    for field in ("ca_max", "exam_max"):
        maximum = values.get(field, DEFAULT_CA_MAX if field == "ca_max"
                             else DEFAULT_EXAM_MAX)
        if not _is_number(maximum) or maximum <= 0:
            add(field, "Maximum mark must be a positive number.")
    for field, validator in (
        ("grade_bands", validate_grade_bands),
        ("domain_traits", validate_domain_traits),
        ("promotion_rules", validate_promotion_rules),
        # v1.5: grade-point scale + intervention thresholds.
        ("gpa_scale", validate_gpa_scale),
        ("intervention_rules", validate_intervention_rules),
    ):
        if field in values:
            try:
                validator(values[field])
            except ValueError as exc:
                add(field, str(exc))
    if any(field in values for field in BRANDING_LAYOUT_FIELDS):
        for field, messages in branding_layout_errors(values).items():
            for message in messages:
                add(field, message)
    return errors


def clean_school_settings(values) -> dict:
    """Validated, normalised school-settings dict; raises ``ValueError``."""
    errors = school_settings_errors(values)
    if errors:
        raise ValueError(
            "; ".join(
                f"{field}: {message}"
                for field, messages in errors.items()
                for message in messages
            )
        )
    cleaned = {
        "ca_weight": float(values.get("ca_weight", DEFAULT_CA_WEIGHT)),
        "exam_weight": float(values.get("exam_weight", DEFAULT_EXAM_WEIGHT)),
        "ca_max": float(values.get("ca_max", DEFAULT_CA_MAX)),
        "exam_max": float(values.get("exam_max", DEFAULT_EXAM_MAX)),
        "grade_bands": validate_grade_bands(values.get("grade_bands")),
        "domain_traits": validate_domain_traits(values.get("domain_traits")),
        "promotion_rules": validate_promotion_rules(
            values.get("promotion_rules")
        ),
    }
    # v1.5 GPA scale / intervention rules likewise: included only
    # when supplied, so restoring a pre-v1.5 backup leaves the
    # stored values untouched instead of resetting them.
    if "gpa_scale" in values:
        cleaned["gpa_scale"] = validate_gpa_scale(values.get("gpa_scale"))
    if "intervention_rules" in values:
        cleaned["intervention_rules"] = validate_intervention_rules(
            values.get("intervention_rules")
        )
    # v1.9 fee currency label likewise: only when supplied, so a
    # pre-v1.9 backup leaves the stored label untouched.
    if "currency_label" in values:
        label = values.get("currency_label")
        if label is None:
            label = ""
        if not isinstance(label, str) or len(label.strip()) > 20:
            raise ValueError(
                "currency_label must be a string of at most 20 "
                "characters"
            )
        cleaned["currency_label"] = label.strip()
    # Branding/layout are included only when the caller supplied any
    # of them, so restoring a pre-v0.8 backup (which has none) leaves
    # the stored branding untouched instead of resetting it.
    if any(field in values for field in BRANDING_LAYOUT_FIELDS):
        cleaned.update(clean_branding_layout(values))
    return cleaned


def school_settings_row():
    """The SchoolSettings singleton row, or ``None``.

    ``None`` covers "no row yet" and "table/app unavailable" (e.g.
    pure-helper use without Django): callers fall back to Django
    settings/defaults either way, preserving pre-v0.7 behaviour.
    """
    try:
        from .models import SchoolSettings

        return SchoolSettings.objects.order_by("pk").first()
    except Exception:
        return None


def effective_school_settings() -> dict:
    """Merged school settings: DB row > Django settings > defaults.

    Returns weights/maximums as floats, ``grade_bands`` as a list of
    dicts (defaults filled in), ``domain_traits``/``promotion_rules``
    as dicts (possibly ``{}`` = core defaults), and ``source``
    (``"database"``, ``"django_settings"`` or ``"defaults"``) naming
    where the weights came from. Invalid configured values raise
    ``ValueError`` -- misconfiguration is loud, never silently
    replaced with different grading rules.
    """
    values = {
        "ca_weight": _setting("EDUASSESS_CA_WEIGHT", DEFAULT_CA_WEIGHT),
        "exam_weight": _setting("EDUASSESS_EXAM_WEIGHT", DEFAULT_EXAM_WEIGHT),
        "ca_max": _setting("EDUASSESS_CA_MAX", DEFAULT_CA_MAX),
        "exam_max": _setting("EDUASSESS_EXAM_MAX", DEFAULT_EXAM_MAX),
        "grade_bands": _setting("EDUASSESS_GRADE_BANDS", None),
        "domain_traits": _setting("EDUASSESS_DOMAIN_TRAITS", None),
        "promotion_rules": _setting("EDUASSESS_PROMOTION_RULES", None),
        # v1.5 (additive keys; empty = labelled core examples).
        "gpa_scale": _setting("EDUASSESS_GPA_SCALE", None),
        "intervention_rules": _setting(
            "EDUASSESS_INTERVENTION_RULES", None
        ),
    }
    source = (
        "django_settings"
        if any(
            _setting(name, None) is not None
            for name in (
                "EDUASSESS_CA_WEIGHT", "EDUASSESS_EXAM_WEIGHT",
                "EDUASSESS_CA_MAX", "EDUASSESS_EXAM_MAX",
                "EDUASSESS_GRADE_BANDS", "EDUASSESS_DOMAIN_TRAITS",
                "EDUASSESS_PROMOTION_RULES",
            )
        )
        else "defaults"
    )
    row = school_settings_row()
    if row is not None:
        source = "database"
        values["ca_weight"] = row.ca_weight
        values["exam_weight"] = row.exam_weight
        values["ca_max"] = row.ca_max
        values["exam_max"] = row.exam_max
        if row.grade_bands:
            values["grade_bands"] = row.grade_bands
        # JSON dicts merge per key so a row can override one domain /
        # one promotion rule without restating the rest.
        if row.domain_traits:
            merged = dict(values["domain_traits"] or {})
            merged.update(row.domain_traits)
            values["domain_traits"] = merged
        if row.promotion_rules:
            merged = dict(values["promotion_rules"] or {})
            merged.update(row.promotion_rules)
            values["promotion_rules"] = merged
        if getattr(row, "gpa_scale", None):
            values["gpa_scale"] = row.gpa_scale
        if getattr(row, "intervention_rules", None):
            merged = dict(values["intervention_rules"] or {})
            merged.update(row.intervention_rules)
            values["intervention_rules"] = merged
    cleaned = clean_school_settings(values)
    cleaned.setdefault("gpa_scale", [])
    cleaned.setdefault("intervention_rules", {})
    if not cleaned["grade_bands"]:
        cleaned["grade_bands"] = default_grade_bands()
    cleaned["source"] = source
    # Branding/layout are deliberately not merged in here: this dict
    # drives grading, and a branding misconfiguration must not break
    # grade computation. Use effective_branding()/effective_layout().
    return cleaned


def grading_config() -> GradingConfig:
    """Core GradingConfig from the effective school settings."""
    from eduassess.models import GradeBand

    effective = effective_school_settings()
    return GradingConfig(
        ca_weight=effective["ca_weight"],
        exam_weight=effective["exam_weight"],
        bands=tuple(
            GradeBand(band["label"], band["minimum"], band["maximum"])
            for band in effective["grade_bands"]
        ),
    )


def score_maximums() -> tuple:
    """Effective ``(ca_max, exam_max)`` for new score entry."""
    effective = effective_school_settings()
    return effective["ca_max"], effective["exam_max"]


def grade_point_scale() -> tuple:
    """Effective core grade-point scale (v1.5).

    The school's configured scale, or the labelled core example 5.0
    scale when none is configured.
    """
    from eduassess.gpa import (
        EXAMPLE_GRADE_POINT_SCALE, grade_point_scale_from_dicts,
    )

    configured = effective_school_settings().get("gpa_scale") or []
    if not configured:
        return EXAMPLE_GRADE_POINT_SCALE
    return grade_point_scale_from_dicts(configured)


def intervention_rules():
    """Effective core InterventionRules (v1.5; examples by default)."""
    from eduassess.intervention import intervention_rules_from_dict

    return intervention_rules_from_dict(
        effective_school_settings().get("intervention_rules") or {}
    )


def subject_credit_units() -> dict:
    """``{subject_name: credit_units}`` for subjects carrying units."""
    try:
        from .models import Subject

        return {
            name: units
            for name, units in Subject.objects.filter(
                credit_units__isnull=False
            ).values_list("name", "credit_units")
        }
    except Exception:
        return {}


def save_school_settings(values, actor=None):
    """Validate and store the SchoolSettings singleton; audit the change."""
    from .models import SchoolSettings

    cleaned = clean_school_settings(values)
    row = school_settings_row() or SchoolSettings()
    for field, value in cleaned.items():
        setattr(row, field, value)
    if actor is not None and getattr(actor, "pk", None):
        row.updated_by = actor
    row.full_clean()
    row.save()
    _write_audit(
        "school_settings_updated",
        actor=actor,
        detail=(
            f"CA weight {cleaned['ca_weight']}, exam weight "
            f"{cleaned['exam_weight']}, CA max {cleaned['ca_max']}, "
            f"exam max {cleaned['exam_max']}, "
            f"{len(cleaned['grade_bands'])} grade band(s)."
        ),
    )
    # Grading/branding changed: cached broadsheet/analytics are stale.
    bump_cache_version()
    return row


# --- Score-entry grid -------------------------------------------------------
#
# One class + one subject + one term/session, every student in the
# class, CA and exam cells prefilled from existing Score rows. Rules:
# a blank cell means "leave unchanged" (never zero); a row with one
# blank cell and no existing score cannot be saved half-way and is
# reported as an error; invalid cells are reported per student/field
# and their row is skipped while valid rows still save (partial save).

def parse_score_cell(raw, maximum, field_label="score"):
    """Parse one grid cell. Returns ``(value, error)``.

    Blank (``None``/empty/whitespace) -> ``(None, None)``: skip, not
    zero. Non-numeric, non-finite or out-of-range input ->
    ``(None, message)``.
    """
    import math

    if raw is None:
        return None, None
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return None, None
    if isinstance(raw, bool):
        return None, f"{field_label} must be a number"
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None, f"{field_label} {raw!r} is not a number"
    if not math.isfinite(value):
        return None, f"{field_label} must be a finite number"
    if not 0 <= value <= maximum:
        return None, f"{field_label} must be between 0 and {maximum:g}"
    return value, None


def validate_score_grid_entries(entries, ca_max, exam_max) -> dict:
    """Validate grid entries (pure; no database).

    Each entry: ``{student_pk, student_id, name, ca, exam,
    existing_ca, existing_exam}`` where ``ca``/``exam`` are the raw
    submitted cells and ``existing_*`` the stored marks or ``None``.
    Returns ``{valid: [{student_pk, student_id, name, ca_score,
    exam_score}], errors: [{student_pk, student_id, name, field,
    message}], skipped: int}``. ``field`` is ``"ca"`` or ``"exam"``.
    """
    valid, errors, skipped = [], [], 0
    for entry in entries:
        name = entry.get("name", "")
        base = {
            "student_pk": entry.get("student_pk"),
            "student_id": entry.get("student_id", ""),
            "name": name,
        }
        ca_value, ca_error = parse_score_cell(
            entry.get("ca"), ca_max, "CA score"
        )
        exam_value, exam_error = parse_score_cell(
            entry.get("exam"), exam_max, "Exam score"
        )
        row_errors = []
        if ca_error:
            row_errors.append({**base, "field": "ca", "message": ca_error})
        if exam_error:
            row_errors.append(
                {**base, "field": "exam", "message": exam_error}
            )
        if row_errors:
            errors.extend(row_errors)
            continue
        if ca_value is None and exam_value is None:
            skipped += 1
            continue
        existing_ca = entry.get("existing_ca")
        existing_exam = entry.get("existing_exam")
        if ca_value is None:
            if existing_ca is None:
                errors.append({
                    **base, "field": "ca",
                    "message": (
                        "CA score is blank and there is no existing "
                        "score to keep; enter both CA and exam for a "
                        "new score (blank is never treated as zero)"
                    ),
                })
                continue
            ca_value, ca_error = parse_score_cell(
                existing_ca, ca_max, "Existing CA score"
            )
            if ca_error:
                errors.append({**base, "field": "ca", "message": ca_error})
                continue
        if exam_value is None:
            if existing_exam is None:
                errors.append({
                    **base, "field": "exam",
                    "message": (
                        "Exam score is blank and there is no existing "
                        "score to keep; enter both CA and exam for a "
                        "new score (blank is never treated as zero)"
                    ),
                })
                continue
            exam_value, exam_error = parse_score_cell(
                existing_exam, exam_max, "Existing exam score"
            )
            if exam_error:
                errors.append(
                    {**base, "field": "exam", "message": exam_error}
                )
                continue
        valid.append({
            **base, "ca_score": ca_value, "exam_score": exam_value,
        })
    return {"valid": valid, "errors": errors, "skipped": skipped}


def _format_mark(value) -> str:
    if value is None:
        return ""
    return f"{float(value):g}"


def score_grid_rows(school_class, subject, term=None, session="") -> list:
    """Grid rows for a class/subject/period, prefilled from Score rows.

    Every student in the class is listed (active or not), ordered by
    name; ``ca_value``/``exam_value`` are display strings (blank when
    no score is stored yet). v1.5 additive keys: ``component_values``
    maps component pk -> display string for recorded component
    scores, and ``derived_ca`` is the component-derived CA total
    (scaled to the effective CA maximum) or ``None`` -- when present
    it wins over the manual CA cell and the grid labels it so.
    """
    from .models import (
        AssessmentComponent, ComponentScore, Score, Student,
    )

    term = normalise_term(term)
    session = normalise_session(session)
    students = list(
        Student.objects.filter(school_class=school_class)
        .order_by("full_name", "student_id")
    )
    component_config = list(AssessmentComponent.objects.all())
    existing = {
        score.student_id: score
        for score in Score.objects.filter(
            student__in=students, subject=subject,
            term=term, session=session,
        )
    }
    components = configured_components()
    component_rows = {}
    if components:
        for row in ComponentScore.objects.filter(
            student__in=students, subject=subject,
            term=term, session=session,
        ).select_related("component"):
            component_rows.setdefault(row.student_id, {})[
                row.component_id
            ] = row
    ca_max, _exam_max = score_maximums()
    rows = []
    for student in students:
        score = existing.get(student.pk)
        recorded = component_rows.get(student.pk, {})
        derived_ca = None
        if recorded:
            from eduassess.components import derive_ca_total

            derived = derive_ca_total(
                {
                    row.component.name: row.score
                    for row in recorded.values()
                },
                components,
                score.ca_max if score else ca_max,
            )
            derived_ca = derived.total if derived else None
        rows.append({
            "student": student,
            "student_pk": student.pk,
            "student_id": student.student_id,
            "name": student.full_name,
            "is_active": student.is_active,
            "ca_value": _format_mark(score.ca_score) if score else "",
            "exam_value": _format_mark(score.exam_score) if score else "",
            "existing_ca": score.ca_score if score else None,
            "existing_exam": score.exam_score if score else None,
            "component_values": {
                component_id: _format_mark(row.score)
                for component_id, row in recorded.items()
            },
            # Template-ready cells (dict lookup by pk is awkward in
            # Django templates).
            "component_cells": [
                {
                    "component_id": component.pk,
                    "name": component.name,
                    "max_score": component.max_score,
                    "value": _format_mark(
                        recorded[component.pk].score
                    ) if component.pk in recorded else "",
                }
                for component in component_config
            ],
            "derived_ca": derived_ca,
        })
    return rows


def save_score_grid(school_class, subject, term, session, posted,
                    actor=None) -> dict:
    """Save one score-grid submission; valid rows save, errors report.

    ``posted`` maps ``ca_<student_pk>``/``exam_<student_pk>`` to the
    raw cell strings. Only students in ``school_class`` are read, so
    a forged student id saves nothing. Cell maximums come from the
    effective school settings. One audit entry records the batch
    (actor, class, subject, period, saved/skipped/error counts).

    v1.5: ``comp_<component_pk>_<student_pk>`` cells save component
    scores (blank = leave unchanged, never zero; invalid cells are
    reported per student/component and that component cell is not
    saved). A row whose CA cell is blank but which has recorded or
    submitted component scores uses the derived CA total, so
    component entry alone (plus exam) creates a complete score.
    Component scores save even when the exam cell is still blank and
    no Score row exists yet -- the subject joins results once an
    exam mark is entered. The report gains ``component_saved``.
    """
    from django.db import transaction

    from .models import AssessmentComponent, ComponentScore, Score

    term = normalise_term(term)
    session = normalise_session(session)
    ca_max, exam_max = score_maximums()
    rows = score_grid_rows(school_class, subject, term, session)
    component_rows = list(AssessmentComponent.objects.all())
    components = configured_components()
    # Parse component cells first: merged recorded+submitted marks
    # decide the derived CA used when the manual CA cell is blank.
    component_errors = []
    component_saves = []  # (student_pk, component row, value)
    derived_by_student = {}
    for row in rows:
        merged = {}
        for component in component_rows:
            existing_value = row["component_values"].get(component.pk)
            if existing_value not in (None, ""):
                merged[component.name] = float(existing_value)
            raw = posted.get(
                f"comp_{component.pk}_{row['student_pk']}"
            )
            value, error = parse_score_cell(
                raw, component.max_score,
                f"{component.name} score",
            )
            if error:
                component_errors.append({
                    "student_pk": row["student_pk"],
                    "student_id": row["student_id"],
                    "name": row["name"],
                    "field": f"component:{component.name}",
                    "message": error,
                })
            elif value is not None:
                merged[component.name] = value
                component_saves.append(
                    (row["student_pk"], component, value)
                )
        if merged and components:
            from eduassess.components import derive_ca_total

            derived = derive_ca_total(merged, components, ca_max)
            if derived is not None:
                derived_by_student[row["student_pk"]] = derived.total
    entries = []
    for row in rows:
        ca_cell = posted.get(f"ca_{row['student_pk']}")
        if (ca_cell is None or str(ca_cell).strip() == "") and (
            row["student_pk"] in derived_by_student
        ):
            # Derived CA fills the blank manual cell (and is stored
            # as the manual fallback, so removing components later
            # keeps the last derived total rather than losing CA).
            ca_cell = str(derived_by_student[row["student_pk"]])
        entries.append({
            "student_pk": row["student_pk"],
            "student_id": row["student_id"],
            "name": row["name"],
            "ca": ca_cell,
            "exam": posted.get(f"exam_{row['student_pk']}"),
            "existing_ca": row["existing_ca"],
            "existing_exam": row["existing_exam"],
        })
    outcome = validate_score_grid_entries(entries, ca_max, exam_max)
    # A row with component marks but no exam yet is not an error:
    # the component scores save and the Score row waits for exam.
    if component_saves:
        component_students = {pk for pk, _c, _v in component_saves}
        kept_errors = []
        for error in outcome["errors"]:
            if (
                error["student_pk"] in component_students
                and error["field"] == "exam"
                and "blank" in error["message"]
            ):
                continue
            kept_errors.append(error)
        outcome["errors"] = kept_errors
    students_by_pk = {row["student_pk"]: row["student"] for row in rows}
    with transaction.atomic():
        for student_pk, component, value in component_saves:
            ComponentScore.objects.update_or_create(
                student=students_by_pk[student_pk],
                subject=subject,
                component=component,
                term=term,
                session=session,
                defaults={"score": value},
            )
        for entry in outcome["valid"]:
            Score.objects.update_or_create(
                student=students_by_pk[entry["student_pk"]],
                subject=subject,
                term=term,
                session=session,
                defaults={
                    "ca_score": entry["ca_score"],
                    "exam_score": entry["exam_score"],
                    "ca_max": ca_max,
                    "exam_max": exam_max,
                },
            )
        _write_audit(
            "score_grid_saved",
            actor=actor,
            detail=(
                f"Score grid: class {school_class} (id "
                f"{school_class.pk}), subject {subject.name}, "
                f"{session} {term}: saved {len(outcome['valid'])}, "
                f"component scores {len(component_saves)}, "
                f"skipped {outcome['skipped']}, "
                f"errors {len(outcome['errors']) + len(component_errors)}."
            ).replace("  ", " "),
        )
    if outcome["valid"] or component_saves:
        bump_cache_version()
    return {
        "saved": len(outcome["valid"]),
        "component_saved": len(component_saves),
        "skipped": outcome["skipped"],
        "errors": outcome["errors"] + component_errors,
        "ca_max": ca_max,
        "exam_max": exam_max,
        "term": term,
        "session": session,
    }


# --- XLSX download rows -----------------------------------------------------
#
# Row builders for the core eduassess.xlsx_io.write_xlsx contract;
# shapes mirror the CSV exports (export_broadsheet_csv /
# export_results_csv) so the spreadsheet and CSV downloads agree.

XLSX_CONTENT_TYPE = (
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
)


def broadsheet_xlsx_rows(results) -> list:
    """Broadsheet matrix as spreadsheet rows (header first)."""
    sheet = get_broadsheet(results)
    subjects = list(sheet.get("subjects", []))
    rows = [[
        "student_id", "name", "class_name", "term", "session",
        *subjects, "total", "average", "position",
    ]]
    for row in sheet.get("rows", []):
        scores = row.get("scores", {}) or {}
        rows.append([
            row.get("student_id", ""), row.get("name", ""),
            row.get("class_name", ""), row.get("term", ""),
            row.get("session", ""),
            *[scores.get(subject, "") for subject in subjects],
            row.get("total", ""), row.get("average", ""),
            row.get("position", ""),
        ])
    return rows


def results_xlsx_rows(results) -> list:
    """One row per student-subject result (header first)."""
    rows = [[
        "student_id", "name", "class_name", "subject", "total",
        "grade", "average", "position", "term", "session",
    ]]
    for result in results:
        for subject in result.subjects:
            rows.append([
                result.student_id, result.name, result.class_name,
                subject.subject, subject.total, subject.grade,
                result.average, result.position,
                getattr(result, "term", ""), getattr(result, "session", ""),
            ])
    return rows


def is_xlsx_upload(filename, raw: bytes) -> bool:
    """True when an upload looks like .xlsx by extension or ZIP magic.

    XLSX is a ZIP container, so real files start with ``PK\\x03\\x04``;
    the extension check covers writers that omit... (they cannot --
    the magic is part of the format -- but a renamed file should
    still route to the XLSX parser and fail there honestly).
    """
    name = (filename or "").lower()
    if name.endswith(".xlsx"):
        return True
    return bool(raw) and raw[:4] == b"PK\x03\x04"


def dry_run_xlsx(data: bytes, term=None, session="") -> dict:
    """Validate XLSX bytes without importing (core validate contract).

    Same additive ``warnings`` key as ``dry_run_csv``: scores in
    subjects the student is not registered for in that term/session
    are flagged, never invalidated. ``term``/``session`` are
    fallbacks for rows without their own.
    """
    from eduassess.xlsx_io import validate_students_xlsx

    report = validate_students_xlsx(data)
    core_students = []
    try:
        from eduassess.xlsx_io import _rows_to_csv, read_xlsx

        text, _offset = _rows_to_csv(read_xlsx(data))
        core_students = _parsed_core_students_csv(text)
    except Exception:
        # Validation above already reported any unreadable file;
        # warnings are advisory and must not add a second failure.
        core_students = []
    report["warnings"] = _registration_warnings(
        core_students, term=term, session=session
    )
    return report


# --- Backup / restore -------------------------------------------------------
#
# A backup is one JSON document: {schema_version, exported_at,
# app_version, excluded, data: {...}}. Secrets are excluded entirely
# -- API keys, guardian-link token hashes and notification recipients
# never leave the database in a backup, and user accounts/passwords
# are not part of it either (teacher/author links therefore restore
# as labels only, with the user FK left empty). Restore is an
# idempotent upsert by natural keys, dry-run by default.

BACKUP_SCHEMA_VERSION = 1
BACKUP_EXCLUDED = [
    "api_keys (key hashes and prefixes are never exported)",
    "guardian_access_links (token hashes are never exported)",
    "quiz_attempt access-code hashes (never exported; attempt "
    "codes must be reissued after a restore)",
    "assignment_submission access-code hashes (never exported; "
    "submission codes must be reissued after a restore)",
    "notification_outbox (recipients and message bodies are not exported)",
    "user accounts and passwords (usernames only, for teacher "
    "assignments and guardian profiles; restore re-links to existing "
    "accounts and never creates them)",
    "AI provider credentials (environment only; never stored)",
    "clinic_visits (health records are excluded unless explicitly "
    "opted in with export_backup(include_clinic=True) or the "
    "export_backup command's --include-clinic flag; when opted in, "
    "staff notes are included -- store that file like health "
    "records)",
]
BACKUP_SECTIONS = (
    "classes", "subjects", "students", "scores", "comment_approvals",
    "attendance", "domain_ratings", "remarks", "promotions",
    # v1.1 teacher assignments (username + class/subject natural
    # keys; no passwords -- restore links only to users that already
    # exist). Old backups without this section still restore.
    "teacher_assignments",
    # v1.2 daily register, subject registrations, promotion-batch
    # records (natural keys; staff links restore as labels only).
    # Old backups without these sections still restore.
    "attendance_records", "subject_registrations", "promotion_records",
    # v1.3 score-moderation records (natural keys; staff links
    # restore as labels only, and restoring a record never re-applies
    # its score change -- the scores section already carries the
    # moderated marks). Old backups without this section still
    # restore.
    "moderation_records",
    # v1.4 guardian profiles (username + student_ids; restore
    # re-links only to users that already exist, skipping and
    # reporting unknown usernames/students), report releases and
    # announcements (natural keys; staff links restore by username
    # when that user exists, otherwise empty). Old backups without
    # these sections still restore.
    "guardian_profiles", "report_releases", "announcements",
    # v1.5 CA component configuration + recorded component scores
    # (natural keys). Subject credit units and the GPA-scale /
    # intervention-rule settings ride additively inside the existing
    # subjects/school_settings sections. Old backups without these
    # sections/fields still restore unchanged.
    "assessment_components", "component_scores",
    # v1.6 exam timetable slots (natural keys). Old backups without
    # this section still restore unchanged.
    "exam_slots",
    # v1.7 question bank, quizzes, snapshotted quiz questions and
    # attempts (natural keys). Answer keys ARE included: a backup
    # is a staff-only whole-school export, so store it like one.
    # Attempt access-code hashes are excluded (see BACKUP_EXCLUDED);
    # restored attempts get a fresh hash of an unknown code, so old
    # codes never work after a restore and must be reissued. Old
    # backups without these sections still restore unchanged.
    "questions", "quizzes", "quiz_questions", "quiz_attempts",
    # v1.8 rubrics, learning objectives (objective links ride
    # additively inside questions/scores/assignments records),
    # assignments + submissions (code hashes excluded; restored
    # submissions have no code until staff reissue), meeting
    # events/slots/bookings (guardian by username, re-linked only
    # to existing profiles). Old backups without these sections
    # still restore unchanged.
    "rubrics", "learning_objectives", "assignments",
    "assignment_submissions", "meeting_events", "meeting_slots",
    "meeting_bookings",
    # v1.9 fee invoices (nested line items + recorded payments;
    # money as strings), library books/copies/loans/reservations
    # and behaviour records (natural keys). Clinic visits are a
    # recognised section on import, but export only includes them
    # on explicit opt-in (see BACKUP_EXCLUDED). Old backups without
    # these sections still restore unchanged.
    "fee_invoices", "library_books", "book_copies",
    "library_loans", "library_reservations", "behaviour_records",
    "clinic_visits",
    "school_settings", "audit",
)


def _iso_or_none(value):
    return value.isoformat() if value is not None else None


def export_backup(include_audit: bool = True,
                  include_clinic: bool = False) -> dict:
    """Whole-school backup dict (JSON-ready), secrets excluded.

    Natural keys throughout (student_id, subject name, class
    name+year, term/session) so :func:`import_backup` can upsert
    idempotently into this or another installation.

    Clinic visits (v1.9 health records, staff notes included) are
    excluded by default. They are exported only on explicit
    opt-in: ``include_clinic=True``, or ``include_clinic=None``
    to fall back to the ``EDUASSESS_BACKUP_INCLUDE_CLINIC``
    Django setting (default ``False``; the ``export_backup``
    management command passes ``None`` unless ``--include-clinic``
    is given). The web backup download passes nothing, so it
    never includes clinic records.
    """
    if include_clinic is None:
        include_clinic = bool(
            _setting("EDUASSESS_BACKUP_INCLUDE_CLINIC", False)
        )
    from datetime import datetime, timezone as dt_timezone

    from eduassess import __version__ as app_version

    from .models import (
        Announcement, AssessmentComponent, Assignment,
        AssignmentSubmission, Attendance,
        AttendanceRecord, AuditLog, BehaviourRecord, BookCopy,
        ClinicVisit, CommentApproval, ComponentScore,
        DomainRating, ExamSlot, FeeInvoice, GuardianProfile,
        LearningObjective, LibraryBook, LibraryLoan,
        LibraryReservation, MeetingBooking, MeetingEvent,
        MeetingSlot, ModerationRecord,
        PromotionDecision, PromotionRecord, Question, Quiz,
        QuizAttempt, QuizQuestion, Remark, ReportRelease, Rubric,
        SchoolClass, SchoolSettings, Score, Student,
        StudentSubjectRegistration, Subject, TeacherAssignment,
    )

    def _objective_refs(row):
        return [
            {"subject_name": item.subject.name, "code": item.code}
            for item in row.objectives.select_related("subject")
        ]

    settings_row = SchoolSettings.objects.order_by("pk").first()
    data = {
        "classes": [
            {"name": row.name, "academic_year": row.academic_year}
            for row in SchoolClass.objects.all()
        ],
        "subjects": [
            {
                "name": row.name, "code": row.code,
                # v1.5 additive: tertiary credit units (null = none).
                "credit_units": row.credit_units,
            }
            for row in Subject.objects.all()
        ],
        "students": [
            {
                "student_id": row.student_id,
                "full_name": row.full_name,
                "class_name": (
                    row.school_class.name if row.school_class_id else ""
                ),
                "class_academic_year": (
                    row.school_class.academic_year
                    if row.school_class_id else ""
                ),
                "is_active": row.is_active,
                # v1.9 additive: behaviour-points house name.
                "house": row.house,
            }
            for row in Student.objects.select_related("school_class")
        ],
        "scores": [
            {
                "student_id": row.student.student_id,
                "subject": row.subject.name,
                "term": row.term,
                "session": row.session,
                "ca_score": row.ca_score,
                "exam_score": row.exam_score,
                "ca_max": row.ca_max,
                "exam_max": row.exam_max,
                # v1.8 additive: learning-objective links.
                "objectives": _objective_refs(row),
            }
            for row in Score.objects.select_related("student", "subject")
        ],
        "comment_approvals": [
            {
                "student_id": row.student.student_id,
                "term": row.term,
                "session": row.session,
                "suggestion_text": row.suggestion_text,
                "approved_text": row.approved_text,
                "status": row.status,
                "provider": row.provider,
                "prompt_version": row.prompt_version,
                "style": row.style,
                "language": row.language,
                "prompt_tokens": row.prompt_tokens,
                "completion_tokens": row.completion_tokens,
                "total_tokens": row.total_tokens,
                "cost_usd": row.cost_usd,
                "teacher_label": _actor_label(row.teacher),
                "generated_by_label": _actor_label(row.generated_by),
                "created_at": _iso_or_none(row.created_at),
                "decided_at": _iso_or_none(row.decided_at),
            }
            for row in CommentApproval.objects.select_related(
                "student", "teacher", "generated_by"
            ).order_by("created_at", "id")
        ],
        "attendance": [
            {
                "student_id": row.student.student_id,
                "term": row.term,
                "session": row.session,
                "days_present": row.days_present,
                "days_absent": row.days_absent,
                "total_days": row.total_days,
            }
            for row in Attendance.objects.select_related("student")
        ],
        "domain_ratings": [
            {
                "student_id": row.student.student_id,
                "term": row.term,
                "session": row.session,
                "domain": row.domain,
                "trait": row.trait,
                "rating": row.rating,
            }
            for row in DomainRating.objects.select_related("student")
        ],
        "remarks": [
            {
                "student_id": row.student.student_id,
                "term": row.term,
                "session": row.session,
                "role": row.role,
                "text": row.text,
                "author_label": row.author_label,
            }
            for row in Remark.objects.select_related("student")
        ],
        "promotions": [
            {
                "student_id": row.student.student_id,
                "term": row.term,
                "session": row.session,
                "decision": row.decision,
                "reasons": list(row.reasons or []),
                "average": row.average,
                "failed_subjects": list(row.failed_subjects or []),
                "finalized": row.finalized,
                "finalized_at": _iso_or_none(row.finalized_at),
            }
            for row in PromotionDecision.objects.select_related("student")
        ],
        "teacher_assignments": [
            {
                "username": _actor_label(row.user),
                "class_name": row.school_class.name,
                "class_academic_year": row.school_class.academic_year,
                "subject_name": (
                    row.subject.name if row.subject_id else None
                ),
            }
            for row in TeacherAssignment.objects.select_related(
                "user", "school_class", "subject"
            )
        ],
        "attendance_records": [
            {
                "student_id": row.student.student_id,
                "date": row.date.isoformat(),
                "term": row.term,
                "session": row.session,
                "status": row.status,
                "marked_by_label": _actor_label(row.marked_by),
            }
            for row in AttendanceRecord.objects.select_related(
                "student", "marked_by"
            )
        ],
        "subject_registrations": [
            {
                "student_id": row.student.student_id,
                "subject_name": row.subject.name,
                "term": row.term,
                "session": row.session,
                "is_elective": row.is_elective,
            }
            for row in StudentSubjectRegistration.objects.select_related(
                "student", "subject"
            )
        ],
        "promotion_records": [
            {
                "student_id": row.student.student_id,
                "term": row.term,
                "session": row.session,
                "decision": row.decision,
                "engine_decision": row.engine_decision,
                "overridden": row.overridden,
                "override_reason": row.override_reason,
                "from_class_name": (
                    row.from_class.name if row.from_class_id else None
                ),
                "from_class_academic_year": (
                    row.from_class.academic_year if row.from_class_id else None
                ),
                "to_class_name": (
                    row.to_class.name if row.to_class_id else None
                ),
                "to_class_academic_year": (
                    row.to_class.academic_year if row.to_class_id else None
                ),
                "applied_by_label": _actor_label(row.applied_by),
            }
            for row in PromotionRecord.objects.select_related(
                "student", "from_class", "to_class", "applied_by"
            )
        ],
        "moderation_records": [
            {
                "student_id": row.student.student_id,
                "subject_name": row.subject.name,
                "term": row.term,
                "session": row.session,
                "original_ca_score": row.original_ca_score,
                "original_exam_score": row.original_exam_score,
                "original_ca_max": row.original_ca_max,
                "original_exam_max": row.original_exam_max,
                "proposed_ca_score": row.proposed_ca_score,
                "proposed_exam_score": row.proposed_exam_score,
                "reason": row.reason,
                "status": row.status,
                "decision_note": row.decision_note,
                "proposer_label": row.proposer_label
                or _actor_label(row.proposer),
                "approver_label": row.approver_label
                or _actor_label(row.approver),
                "reversed_by_label": row.reversed_by_label
                or _actor_label(row.reversed_by),
                "created_at": _iso_or_none(row.created_at),
                "decided_at": _iso_or_none(row.decided_at),
                "reversed_at": _iso_or_none(row.reversed_at),
            }
            for row in ModerationRecord.objects.select_related(
                "student", "subject", "proposer", "approver",
                "reversed_by",
            ).order_by("created_at", "id")
        ],
        "guardian_profiles": [
            {
                "username": _actor_label(row.user),
                "student_ids": sorted(
                    student.student_id
                    for student in row.students.all()
                ),
            }
            for row in GuardianProfile.objects.select_related(
                "user"
            ).prefetch_related("students")
        ],
        "report_releases": [
            {
                "class_name": row.school_class.name,
                "class_academic_year": row.school_class.academic_year,
                "term": row.term,
                "session": row.session,
                # Null is meaningful: explicitly unreleased.
                "release_at": _iso_or_none(row.release_at),
                "released_by_label": _actor_label(row.released_by),
            }
            for row in ReportRelease.objects.select_related(
                "school_class", "released_by"
            )
        ],
        "announcements": [
            {
                "title": row.title,
                "body": row.body,
                "audience": row.audience,
                "class_name": (
                    row.school_class.name if row.school_class_id else None
                ),
                "class_academic_year": (
                    row.school_class.academic_year
                    if row.school_class_id else None
                ),
                "publish_at": _iso_or_none(row.publish_at),
                "expires_at": _iso_or_none(row.expires_at),
                "created_by_label": _actor_label(row.created_by),
                "outbox_recorded_at": _iso_or_none(
                    row.outbox_recorded_at
                ),
                "created_at": _iso_or_none(row.created_at),
            }
            for row in Announcement.objects.select_related(
                "school_class", "created_by"
            ).order_by("created_at", "id")
        ],
        "school_settings": (
            {
                "ca_weight": settings_row.ca_weight,
                "exam_weight": settings_row.exam_weight,
                "ca_max": settings_row.ca_max,
                "exam_max": settings_row.exam_max,
                "grade_bands": settings_row.grade_bands,
                "domain_traits": settings_row.domain_traits,
                "promotion_rules": settings_row.promotion_rules,
                # v0.8 branding/layout (not secret; logo is a URL).
                "school_name": settings_row.school_name,
                "motto": settings_row.motto,
                "address": settings_row.address,
                "primary_colour": settings_row.primary_colour,
                "logo_url": settings_row.logo_url,
                "report_layout": settings_row.report_layout,
                "show_domains": settings_row.show_domains,
                "show_attendance": settings_row.show_attendance,
                "show_remarks": settings_row.show_remarks,
                "show_promotion": settings_row.show_promotion,
                "show_position": settings_row.show_position,
                "report_footer_text": settings_row.report_footer_text,
                # v1.5 additive settings.
                "gpa_scale": settings_row.gpa_scale,
                "intervention_rules": settings_row.intervention_rules,
                # v1.9 additive: fee currency label.
                "currency_label": settings_row.currency_label,
            }
            if settings_row is not None else None
        ),
        "assessment_components": [
            {
                "name": row.name,
                "max_score": row.max_score,
                "weight": row.weight,
                "sort_order": row.sort_order,
            }
            for row in AssessmentComponent.objects.all()
        ],
        "component_scores": [
            {
                "student_id": row.student.student_id,
                "subject_name": row.subject.name,
                "component_name": row.component.name,
                "term": row.term,
                "session": row.session,
                "score": row.score,
            }
            for row in ComponentScore.objects.select_related(
                "student", "subject", "component"
            )
        ],
        "exam_slots": [
            {
                "class_name": row.school_class.name,
                "class_academic_year": row.school_class.academic_year,
                "subject_name": row.subject.name,
                "term": row.term,
                "session": row.session,
                "exam_date": row.exam_date.isoformat(),
                "start_time": row.start_time.strftime("%H:%M"),
                "duration_minutes": row.duration_minutes,
                "venue": row.venue,
                "invigilator": row.invigilator,
            }
            for row in ExamSlot.objects.select_related(
                "school_class", "subject"
            )
        ],
        # v1.7: answer keys included (staff-only whole-school
        # export); attempt access-code hashes excluded, so codes
        # must be reissued after a restore.
        "questions": [
            {
                "subject_name": row.subject.name,
                "topic": row.topic,
                "difficulty": row.difficulty,
                "qtype": row.qtype,
                "text": row.text,
                "options": list(row.options or []),
                "answer_key": row.answer_key,
                "explanation": row.explanation,
                "marks": row.marks,
                "is_active": row.is_active,
                # v1.8 additive: learning-objective links.
                "objectives": _objective_refs(row),
            }
            for row in Question.objects.select_related("subject")
        ],
        "quizzes": [
            {
                "title": row.title,
                "subject_name": row.subject.name,
                "class_name": (
                    row.school_class.name if row.school_class_id else ""
                ),
                "class_academic_year": (
                    row.school_class.academic_year
                    if row.school_class_id else ""
                ),
                "term": row.term,
                "session": row.session,
                "seed": row.seed,
                "time_limit_minutes": row.time_limit_minutes,
                "is_online_enabled": row.is_online_enabled,
                "max_attempts": row.max_attempts,
                "component_name": (
                    row.component.name if row.component_id else ""
                ),
            }
            for row in Quiz.objects.select_related(
                "subject", "school_class", "component"
            )
        ],
        "quiz_questions": [
            {
                "quiz_title": row.quiz.title,
                "quiz_subject_name": row.quiz.subject.name,
                "quiz_term": row.quiz.term,
                "quiz_session": row.quiz.session,
                "question_subject_name": row.question.subject.name,
                "question_topic": row.question.topic,
                "question_text": row.question.text,
                "order": row.order,
                "qtype": row.qtype,
                "marks": row.marks,
                "correct_answer": row.correct_answer,
            }
            for row in QuizQuestion.objects.select_related(
                "quiz", "quiz__subject", "question",
                "question__subject",
            ).order_by("quiz", "order", "id")
        ],
        "quiz_attempts": [
            {
                "quiz_title": row.quiz.title,
                "quiz_subject_name": row.quiz.subject.name,
                "quiz_term": row.quiz.term,
                "quiz_session": row.quiz.session,
                "student_id": row.student.student_id,
                "status": row.status,
                "answers": dict(row.answers or {}),
                "manual_marks": dict(row.manual_marks or {}),
                "auto_score": row.auto_score,
                "manual_score": row.manual_score,
                "total_score": row.total_score,
                "max_score": row.max_score,
                "started_at": _iso_or_none(row.started_at),
                "deadline_at": _iso_or_none(row.deadline_at),
                "submitted_at": _iso_or_none(row.submitted_at),
                "component_applied_at": _iso_or_none(
                    row.component_applied_at
                ),
                # Part of the restore natural key: two unsubmitted
                # attempts for one student/quiz are otherwise
                # indistinguishable (their codes are excluded).
                "created_at": _iso_or_none(row.created_at),
            }
            for row in QuizAttempt.objects.select_related(
                "quiz", "quiz__subject", "student"
            ).order_by("quiz", "student__full_name", "id")
        ],
        # v1.8: submission code hashes excluded (reissue after
        # restore); meeting guardian by username only.
        "rubrics": [
            {
                "title": row.title,
                "subject_name": (
                    row.subject.name if row.subject_id else ""
                ),
                "criteria": list(row.criteria or []),
            }
            for row in Rubric.objects.select_related("subject")
        ],
        "learning_objectives": [
            {
                "subject_name": row.subject.name,
                "code": row.code,
                "title": row.title,
                "description": row.description,
                "sort_order": row.sort_order,
                "is_active": row.is_active,
            }
            for row in LearningObjective.objects.select_related(
                "subject"
            )
        ],
        "assignments": [
            {
                "title": row.title,
                "class_name": row.school_class.name,
                "class_academic_year": (
                    row.school_class.academic_year
                ),
                "subject_name": row.subject.name,
                "instructions": row.instructions,
                "due_at": _iso_or_none(row.due_at),
                "term": row.term,
                "session": row.session,
                "max_marks": row.max_marks,
                "is_published": row.is_published,
                "component_name": (
                    row.component.name if row.component_id else ""
                ),
                "rubric_title": (
                    row.rubric.title if row.rubric_id else ""
                ),
                "rubric_subject_name": (
                    row.rubric.subject.name
                    if row.rubric_id and row.rubric.subject_id
                    else ""
                ),
                "objectives": _objective_refs(row),
            }
            for row in Assignment.objects.select_related(
                "school_class", "subject", "component",
                "rubric", "rubric__subject",
            )
        ],
        "assignment_submissions": [
            {
                "assignment_title": row.assignment.title,
                "assignment_class_name": (
                    row.assignment.school_class.name
                ),
                "assignment_class_academic_year": (
                    row.assignment.school_class.academic_year
                ),
                "assignment_subject_name": (
                    row.assignment.subject.name
                ),
                "assignment_term": row.assignment.term,
                "assignment_session": row.assignment.session,
                "assignment_due_at": _iso_or_none(
                    row.assignment.due_at
                ),
                "student_id": row.student.student_id,
                "status": row.status,
                "source": row.source,
                "submission_text": row.submission_text,
                "submitted_at": _iso_or_none(row.submitted_at),
                "is_late": row.is_late,
                "grade_score": row.grade_score,
                "feedback": row.feedback,
                "rubric_selections": dict(
                    row.rubric_selections or {}
                ),
                "graded_at": _iso_or_none(row.graded_at),
                "component_applied_at": _iso_or_none(
                    row.component_applied_at
                ),
            }
            for row in AssignmentSubmission.objects.select_related(
                "assignment", "assignment__school_class",
                "assignment__subject", "student",
            )
        ],
        "meeting_events": [
            {
                "title": row.title,
                "description": row.description,
                "class_name": (
                    row.school_class.name if row.school_class_id
                    else ""
                ),
                "class_academic_year": (
                    row.school_class.academic_year
                    if row.school_class_id else ""
                ),
                "term": row.term,
                "session": row.session,
                "is_published": row.is_published,
            }
            for row in MeetingEvent.objects.select_related(
                "school_class"
            )
        ],
        "meeting_slots": [
            {
                "event_title": row.event.title,
                "event_class_name": (
                    row.event.school_class.name
                    if row.event.school_class_id else ""
                ),
                "event_class_academic_year": (
                    row.event.school_class.academic_year
                    if row.event.school_class_id else ""
                ),
                "event_term": row.event.term,
                "event_session": row.event.session,
                "starts_at": _iso_or_none(row.starts_at),
                "ends_at": _iso_or_none(row.ends_at),
                "location": row.location,
                "teacher_label": row.teacher_label,
            }
            for row in MeetingSlot.objects.select_related(
                "event", "event__school_class"
            )
        ],
        "meeting_bookings": [
            {
                "event_title": row.event.title,
                "event_class_name": (
                    row.event.school_class.name
                    if row.event.school_class_id else ""
                ),
                "event_class_academic_year": (
                    row.event.school_class.academic_year
                    if row.event.school_class_id else ""
                ),
                "event_term": row.event.term,
                "event_session": row.event.session,
                "slot_starts_at": _iso_or_none(row.slot.starts_at),
                "slot_teacher_label": row.slot.teacher_label,
                "student_id": row.student.student_id,
                "guardian_username": (
                    row.guardian.user.username
                    if row.guardian_id else ""
                ),
                "status": row.status,
                "cancelled_at": _iso_or_none(row.cancelled_at),
                "cancelled_by_label": row.cancelled_by_label,
                "created_at": _iso_or_none(row.created_at),
            }
            for row in MeetingBooking.objects.select_related(
                "event", "event__school_class", "slot", "student",
                "guardian", "guardian__user",
            )
        ],
        # v1.9: money serialised as strings (Decimal-exact).
        "fee_invoices": [
            {
                "student_id": row.student.student_id,
                "term": row.term,
                "session": row.session,
                "currency_label": row.currency_label,
                "due_date": _iso_or_none(row.due_date),
                "notes": row.notes,
                "line_items": [
                    {
                        "description": line.description,
                        "amount": str(line.amount),
                    }
                    for line in row.line_items.all()
                ],
                "payments": [
                    {
                        "amount": str(payment.amount),
                        "method_label": payment.method_label,
                        "reference": payment.reference,
                        "paid_on": payment.paid_on.isoformat(),
                        "notes": payment.notes,
                    }
                    for payment in row.payments.all()
                ],
            }
            for row in FeeInvoice.objects.select_related(
                "student"
            ).prefetch_related("line_items", "payments")
        ],
        "library_books": [
            {
                "title": row.title,
                "author": row.author,
                "isbn": row.isbn,
                "subject_name": (
                    row.subject.name if row.subject_id else ""
                ),
                "is_active": row.is_active,
            }
            for row in LibraryBook.objects.select_related("subject")
        ],
        "book_copies": [
            {
                "copy_code": row.copy_code,
                "book_title": row.book.title,
                "book_author": row.book.author,
                "book_isbn": row.book.isbn,
                "status": row.status,
                "notes": row.notes,
            }
            for row in BookCopy.objects.select_related("book")
        ],
        "library_loans": [
            {
                "copy_code": row.copy.copy_code,
                "student_id": row.student.student_id,
                "borrowed_on": row.borrowed_on.isoformat(),
                "due_on": row.due_on.isoformat(),
                "returned_on": _iso_or_none(row.returned_on),
                "notes": row.notes,
            }
            for row in LibraryLoan.objects.select_related(
                "copy", "student"
            )
        ],
        "library_reservations": [
            {
                "book_title": row.book.title,
                "book_author": row.book.author,
                "book_isbn": row.book.isbn,
                "student_id": row.student.student_id,
                "status": row.status,
                "reserved_at": _iso_or_none(row.reserved_at),
                "ready_until": _iso_or_none(row.ready_until),
            }
            for row in LibraryReservation.objects.select_related(
                "book", "student"
            )
        ],
        "behaviour_records": [
            {
                "student_id": row.student.student_id,
                "category": row.category,
                "points": row.points,
                "occurred_on": row.occurred_on.isoformat(),
                "summary": row.summary,
                "detail_notes": row.detail_notes,
                "detail_notes_staff_only": (
                    row.detail_notes_staff_only
                ),
                # Part of the restore natural key, so identical
                # same-day records stay distinct.
                "created_at": _iso_or_none(row.created_at),
            }
            for row in BehaviourRecord.objects.select_related(
                "student"
            ).order_by("created_at", "id")
        ],
        "audit": [
            {
                "action": row.action,
                "actor_label": row.actor_label,
                "student_id": (
                    row.student.student_id if row.student_id else None
                ),
                "detail": row.detail,
                "created_at": _iso_or_none(row.created_at),
            }
            for row in AuditLog.objects.select_related("student")
            .order_by("created_at", "id")
        ] if include_audit else [],
    }
    excluded = list(BACKUP_EXCLUDED)
    if include_clinic:
        # Explicit opt-in only (see docstring): staff notes ARE
        # included, so the file must be stored like health records.
        data["clinic_visits"] = [
            {
                "student_id": row.student.student_id,
                "visited_on": row.visited_on.isoformat(),
                "reason_category": row.reason_category,
                "guardian_summary": row.guardian_summary,
                "staff_notes": row.staff_notes,
                "follow_up_on": _iso_or_none(row.follow_up_on),
                "created_at": _iso_or_none(row.created_at),
            }
            for row in ClinicVisit.objects.select_related(
                "student"
            ).order_by("created_at", "id")
        ]
        excluded = [
            entry for entry in excluded
            if not entry.startswith("clinic_visits")
        ]
    return {
        "schema_version": BACKUP_SCHEMA_VERSION,
        "exported_at": datetime.now(dt_timezone.utc).isoformat(),
        "app_version": app_version,
        "excluded": excluded,
        "clinic_included": bool(include_clinic),
        "data": data,
    }


def validate_backup_payload(data) -> list:
    """Structural errors in a backup payload (pure; no database).

    Record-level problems are reported by :func:`import_backup`;
    this checks only the envelope, so a wrong file fails fast with a
    clear message instead of half-restoring.
    """
    errors = []
    if not isinstance(data, Mapping):
        return ["backup must be a JSON object"]
    if data.get("schema_version") != BACKUP_SCHEMA_VERSION:
        errors.append(
            f"unsupported schema_version {data.get('schema_version')!r} "
            f"(expected {BACKUP_SCHEMA_VERSION})"
        )
    payload = data.get("data")
    if not isinstance(payload, Mapping):
        errors.append("backup has no 'data' object")
        return errors
    for section in BACKUP_SECTIONS:
        if section == "school_settings":
            value = payload.get(section)
            if value is not None and not isinstance(value, Mapping):
                errors.append("data.school_settings must be an object or null")
        elif section in payload and not isinstance(payload[section], list):
            errors.append(f"data.{section} must be a list")
    return errors


def _parse_backup_datetime(value):
    """ISO datetime string -> datetime for the DB, or ``None``.

    Raises ``ValueError`` for unparseable values. Awareness is
    normalised to the host's ``USE_TZ`` so restored timestamps do
    not trigger naive/aware warnings either way.
    """
    from datetime import datetime, timezone as dt_timezone

    if value is None or value == "":
        return None
    if not isinstance(value, str):
        raise ValueError(f"expected an ISO datetime string, got {value!r}")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    use_tz = bool(_setting("USE_TZ", False))
    if parsed.tzinfo is not None and not use_tz:
        parsed = parsed.astimezone(dt_timezone.utc).replace(tzinfo=None)
    elif parsed.tzinfo is None and use_tz:
        parsed = parsed.replace(tzinfo=dt_timezone.utc)
    return parsed


def _backup_str(record, key, default=""):
    value = record.get(key, default)
    if value is None:
        return default
    if not isinstance(value, str):
        raise ValueError(f"{key} must be a string")
    return value.strip()


def _backup_int(record, key):
    value = record.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} must be a whole number")
    return value


def import_backup(data, dry_run: bool = True, actor=None) -> dict:
    """Restore a backup by idempotent upsert on natural keys.

    ``dry_run=True`` (the default) writes nothing -- not even an
    audit row -- and reports what would happen. Returns
    ``{dry_run, created: {section: n}, updated: {section: n},
    created_total, updated_total, conflicts: [...], errors: [...]}``.
    Invalid records are skipped and reported; valid records still
    restore. References (a score's student/subject, a student's
    class) must exist in the database or earlier in the backup.
    Applying writes one ``backup_imported`` audit entry.
    """
    from django.db import transaction

    from .models import (
        Announcement, AssessmentComponent, Assignment,
        AssignmentSubmission, Attendance,
        AttendanceRecord, AuditLog, BehaviourRecord, BookCopy,
        ClinicVisit, CommentApproval, ComponentScore,
        DomainRating, ExamSlot, FeeInvoice, FeeLineItem, FeePayment,
        GuardianProfile, LearningObjective, LibraryBook,
        LibraryLoan, LibraryReservation, MeetingBooking,
        MeetingEvent, MeetingSlot, ModerationRecord,
        PromotionDecision, PromotionRecord, Question, Quiz,
        QuizAttempt, QuizQuestion, Remark, ReportRelease, Rubric,
        SchoolClass, SchoolSettings, Score, Student,
        StudentSubjectRegistration, Subject, TeacherAssignment,
    )

    report = {
        "dry_run": bool(dry_run),
        "created": {section: 0 for section in BACKUP_SECTIONS},
        "updated": {section: 0 for section in BACKUP_SECTIONS},
        "conflicts": [],
        "errors": [],
    }

    def finish():
        report["created_total"] = sum(report["created"].values())
        report["updated_total"] = sum(report["updated"].values())
        return report

    envelope_errors = validate_backup_payload(data)
    if envelope_errors:
        report["errors"].extend(envelope_errors)
        return finish()
    payload = data["data"]
    for key in payload:
        if key not in BACKUP_SECTIONS:
            report["conflicts"].append(
                f"unknown backup section {key!r} ignored"
            )

    # Natural keys already in the database (dry-run planning and
    # created/updated counting share these sets).
    known = {
        "classes": set(
            SchoolClass.objects.values_list("name", "academic_year")
        ),
        "subjects": set(Subject.objects.values_list("name", flat=True)),
        "students": set(Student.objects.values_list("student_id", flat=True)),
        "scores": {
            (sid, subject, term, session)
            for sid, subject, term, session in Score.objects.values_list(
                "student__student_id", "subject__name", "term", "session"
            )
        },
        "comment_approvals": {
            (sid, term, session, text, _iso_or_none(created))
            for sid, term, session, text, created in
            CommentApproval.objects.values_list(
                "student__student_id", "term", "session",
                "suggestion_text", "created_at",
            )
        },
        "attendance": {
            (sid, term, session)
            for sid, term, session in Attendance.objects.values_list(
                "student__student_id", "term", "session"
            )
        },
        "domain_ratings": {
            (sid, term, session, domain, trait)
            for sid, term, session, domain, trait in
            DomainRating.objects.values_list(
                "student__student_id", "term", "session", "domain", "trait"
            )
        },
        "remarks": {
            (sid, term, session, role)
            for sid, term, session, role in Remark.objects.values_list(
                "student__student_id", "term", "session", "role"
            )
        },
        "promotions": {
            (sid, term, session)
            for sid, term, session in PromotionDecision.objects.values_list(
                "student__student_id", "term", "session"
            )
        },
        "teacher_assignments": {
            (username, class_name, year, subject_name or "")
            for username, class_name, year, subject_name in
            TeacherAssignment.objects.values_list(
                "user__username", "school_class__name",
                "school_class__academic_year", "subject__name",
            )
        },
        "attendance_records": {
            (sid, day.isoformat())
            for sid, day in AttendanceRecord.objects.values_list(
                "student__student_id", "date"
            )
        },
        "subject_registrations": {
            (sid, subject, term, session)
            for sid, subject, term, session in
            StudentSubjectRegistration.objects.values_list(
                "student__student_id", "subject__name", "term", "session"
            )
        },
        "promotion_records": {
            (sid, term, session)
            for sid, term, session in PromotionRecord.objects.values_list(
                "student__student_id", "term", "session"
            )
        },
        "moderation_records": {
            (
                sid, subject, term, session, original_ca, original_exam,
                proposed_ca, proposed_exam, reason,
                _iso_or_none(created),
            )
            for (sid, subject, term, session, original_ca,
                 original_exam, proposed_ca, proposed_exam, reason,
                 created) in ModerationRecord.objects.values_list(
                "student__student_id", "subject__name", "term",
                "session", "original_ca_score", "original_exam_score",
                "proposed_ca_score", "proposed_exam_score", "reason",
                "created_at",
            )
        },
        "guardian_profiles": set(
            GuardianProfile.objects.values_list(
                "user__username", flat=True
            )
        ),
        "report_releases": {
            (class_name, year, term, session)
            for class_name, year, term, session in
            ReportRelease.objects.values_list(
                "school_class__name",
                "school_class__academic_year", "term", "session",
            )
        },
        "announcements": {
            (title, _iso_or_none(publish_at), _iso_or_none(created))
            for title, publish_at, created in
            Announcement.objects.values_list(
                "title", "publish_at", "created_at"
            )
        },
        "assessment_components": set(
            AssessmentComponent.objects.values_list("name", flat=True)
        ),
        "component_scores": {
            (sid, subject, component, term, session)
            for sid, subject, component, term, session in
            ComponentScore.objects.values_list(
                "student__student_id", "subject__name",
                "component__name", "term", "session",
            )
        },
        "exam_slots": {
            (
                class_name, year, subject, term, session,
                exam_date.isoformat(), start_time.strftime("%H:%M"),
                duration, venue, invigilator,
            )
            for (class_name, year, subject, term, session, exam_date,
                 start_time, duration, venue, invigilator) in
            ExamSlot.objects.values_list(
                "school_class__name",
                "school_class__academic_year", "subject__name",
                "term", "session", "exam_date", "start_time",
                "duration_minutes", "venue", "invigilator",
            )
        },
        "questions": {
            (subject, topic, difficulty, qtype, text)
            for subject, topic, difficulty, qtype, text in
            Question.objects.values_list(
                "subject__name", "topic", "difficulty", "qtype",
                "text",
            )
        },
        "quizzes": {
            (title, subject, term, session)
            for title, subject, term, session in
            Quiz.objects.values_list(
                "title", "subject__name", "term", "session"
            )
        },
        "quiz_questions": {
            (
                (quiz_title, quiz_subject, quiz_term, quiz_session),
                (question_subject, question_topic, question_text),
            )
            for (quiz_title, quiz_subject, quiz_term, quiz_session,
                 question_subject, question_topic, question_text) in
            QuizQuestion.objects.values_list(
                "quiz__title", "quiz__subject__name", "quiz__term",
                "quiz__session", "question__subject__name",
                "question__topic", "question__text",
            )
        },
        "quiz_attempts": {
            (
                (quiz_title, quiz_subject, quiz_term, quiz_session),
                student_id, _iso_or_none(submitted_at),
                _iso_or_none(created_at),
            )
            for (quiz_title, quiz_subject, quiz_term, quiz_session,
                 student_id, submitted_at, created_at) in
            QuizAttempt.objects.values_list(
                "quiz__title", "quiz__subject__name", "quiz__term",
                "quiz__session", "student__student_id",
                "submitted_at", "created_at",
            )
        },
        "rubrics": {
            (title, subject or "")
            for title, subject in Rubric.objects.values_list(
                "title", "subject__name"
            )
        },
        "learning_objectives": {
            (subject, code)
            for subject, code in LearningObjective.objects.values_list(
                "subject__name", "code"
            )
        },
        "assignments": {
            (title, class_name, year, subject, term, session,
             _iso_or_none(due_at))
            for (title, class_name, year, subject, term, session,
                 due_at) in Assignment.objects.values_list(
                "title", "school_class__name",
                "school_class__academic_year", "subject__name",
                "term", "session", "due_at",
            )
        },
        "assignment_submissions": {
            (
                (title, class_name, year, subject, term, session,
                 _iso_or_none(due_at)),
                student_id,
            )
            for (title, class_name, year, subject, term, session,
                 due_at, student_id) in
            AssignmentSubmission.objects.values_list(
                "assignment__title",
                "assignment__school_class__name",
                "assignment__school_class__academic_year",
                "assignment__subject__name", "assignment__term",
                "assignment__session", "assignment__due_at",
                "student__student_id",
            )
        },
        "meeting_events": {
            (title, class_name or "", year or "", term, session)
            for title, class_name, year, term, session in
            MeetingEvent.objects.values_list(
                "title", "school_class__name",
                "school_class__academic_year", "term", "session",
            )
        },
        "meeting_slots": {
            (
                (title, class_name or "", year or "", term, session),
                _iso_or_none(starts_at), teacher,
            )
            for (title, class_name, year, term, session,
                 starts_at, teacher) in
            MeetingSlot.objects.values_list(
                "event__title", "event__school_class__name",
                "event__school_class__academic_year",
                "event__term", "event__session", "starts_at",
                "teacher_label",
            )
        },
        "meeting_bookings": {
            (
                (title, class_name or "", year or "", term, session),
                _iso_or_none(starts_at), teacher, student_id,
                status, _iso_or_none(created),
            )
            for (title, class_name, year, term, session,
                 starts_at, teacher, student_id, status, created) in
            MeetingBooking.objects.values_list(
                "event__title", "event__school_class__name",
                "event__school_class__academic_year",
                "event__term", "event__session",
                "slot__starts_at", "slot__teacher_label",
                "student__student_id", "status", "created_at",
            )
        },
        "fee_invoices": {
            (sid, term, session)
            for sid, term, session in FeeInvoice.objects.values_list(
                "student__student_id", "term", "session"
            )
        },
        "library_books": {
            (title, isbn, author)
            for title, isbn, author in LibraryBook.objects.values_list(
                "title", "isbn", "author"
            )
        },
        "book_copies": set(
            BookCopy.objects.values_list("copy_code", flat=True)
        ),
        "library_loans": {
            (copy_code, sid, borrowed.isoformat(), due.isoformat())
            for copy_code, sid, borrowed, due in
            LibraryLoan.objects.values_list(
                "copy__copy_code", "student__student_id",
                "borrowed_on", "due_on",
            )
        },
        "library_reservations": {
            (
                (title, isbn, author), sid, _iso_or_none(reserved_at),
            )
            for title, isbn, author, sid, reserved_at in
            LibraryReservation.objects.values_list(
                "book__title", "book__isbn", "book__author",
                "student__student_id", "reserved_at",
            )
        },
        "behaviour_records": {
            (
                sid, occurred.isoformat(), category, points, summary,
                _iso_or_none(created),
            )
            for sid, occurred, category, points, summary, created in
            BehaviourRecord.objects.values_list(
                "student__student_id", "occurred_on", "category",
                "points", "summary", "created_at",
            )
        },
        "clinic_visits": {
            (
                sid, visited.isoformat(), reason, guardian_summary,
                _iso_or_none(created),
            )
            for sid, visited, reason, guardian_summary, created in
            ClinicVisit.objects.values_list(
                "student__student_id", "visited_on",
                "reason_category", "guardian_summary", "created_at",
            )
        },
        "audit": {
            (action, label, sid, detail, _iso_or_none(created))
            for action, label, sid, detail, created in
            AuditLog.objects.values_list(
                "action", "actor_label", "student__student_id",
                "detail", "created_at",
            )
        },
    }
    subject_code_owner = {
        code: name
        for name, code in Subject.objects.values_list("name", "code")
        if code
    }
    seen_in_payload = {section: {} for section in BACKUP_SECTIONS}

    def note(section, key, record, index):
        """Count created/updated; flag differing payload duplicates."""
        seen = seen_in_payload[section]
        if key in seen and seen[key] != record:
            report["conflicts"].append(
                f"{section}[{index}]: duplicate natural key {key!r} "
                "with different values; the later record wins"
            )
        seen[key] = record
        if key in known[section]:
            report["updated"][section] += 1
            return False
        known[section].add(key)
        report["created"][section] += 1
        return True

    def records(section):
        return payload.get(section) or []

    def run():
        # -- classes -------------------------------------------------
        for index, record in enumerate(records("classes")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                name = _backup_str(record, "name")
                year = _backup_str(record, "academic_year")
                if not name:
                    raise ValueError("name must not be empty")
            except ValueError as exc:
                report["errors"].append(f"classes[{index}]: {exc}")
                continue
            created = note("classes", (name, year), dict(record), index)
            if not dry_run:
                SchoolClass.objects.get_or_create(
                    name=name, academic_year=year
                )
            _ = created
        # -- subjects ------------------------------------------------
        for index, record in enumerate(records("subjects")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                name = _backup_str(record, "name")
                code = _backup_str(record, "code") or None
                if not name:
                    raise ValueError("name must not be empty")
            except ValueError as exc:
                report["errors"].append(f"subjects[{index}]: {exc}")
                continue
            if code and subject_code_owner.get(code, name) != name:
                report["conflicts"].append(
                    f"subjects[{index}]: code {code!r} already belongs "
                    f"to {subject_code_owner[code]!r}; {name!r} "
                    "restored without that code"
                )
                code = None
            elif code:
                subject_code_owner[code] = name
            credit_units = record.get("credit_units")
            if credit_units is not None and (
                not _is_number(credit_units) or credit_units <= 0
            ):
                report["errors"].append(
                    f"subjects[{index}]: credit_units must be a "
                    "positive number or null"
                )
                continue
            note("subjects", name, dict(record), index)
            if not dry_run:
                defaults = {"code": code}
                if "credit_units" in record:
                    defaults["credit_units"] = credit_units
                Subject.objects.update_or_create(
                    name=name, defaults=defaults
                )
        # -- students ------------------------------------------------
        for index, record in enumerate(records("students")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                full_name = _backup_str(record, "full_name")
                class_name = _backup_str(record, "class_name")
                class_year = _backup_str(record, "class_academic_year")
                if not student_id or not full_name:
                    raise ValueError("student_id and full_name are required")
                if class_name and (class_name, class_year) not in known["classes"]:
                    raise ValueError(
                        f"class {class_name!r} ({class_year!r}) is not "
                        "in the backup or the database"
                    )
                is_active = record.get("is_active", True)
                if not isinstance(is_active, bool):
                    raise ValueError("is_active must be true or false")
                # v1.9 additive; absent in old backups = leave as is.
                house = None
                if "house" in record:
                    house = _backup_str(record, "house")
            except ValueError as exc:
                report["errors"].append(f"students[{index}]: {exc}")
                continue
            note("students", student_id, dict(record), index)
            if not dry_run:
                school_class = None
                if class_name:
                    school_class = SchoolClass.objects.get(
                        name=class_name, academic_year=class_year
                    )
                defaults = {
                    "full_name": full_name,
                    "school_class": school_class,
                    "is_active": is_active,
                }
                if house is not None:
                    defaults["house"] = house
                Student.objects.update_or_create(
                    student_id=student_id, defaults=defaults,
                )
        # -- scores --------------------------------------------------
        for index, record in enumerate(records("scores")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                subject = _backup_str(record, "subject")
                term = _backup_str(record, "term") or DEFAULT_TERM
                session = _backup_str(record, "session")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student_id {student_id!r}")
                if subject not in known["subjects"]:
                    raise ValueError(f"unknown subject {subject!r}")
                values = {}
                for key in ("ca_score", "exam_score", "ca_max", "exam_max"):
                    value = record.get(key)
                    if not _is_number(value):
                        raise ValueError(f"{key} must be a number")
                    values[key] = float(value)
                if values["ca_max"] <= 0 or values["exam_max"] <= 0:
                    raise ValueError("ca_max/exam_max must be positive")
                if not 0 <= values["ca_score"] <= values["ca_max"]:
                    raise ValueError("ca_score is outside 0..ca_max")
                if not 0 <= values["exam_score"] <= values["exam_max"]:
                    raise ValueError("exam_score is outside 0..exam_max")
            except ValueError as exc:
                report["errors"].append(f"scores[{index}]: {exc}")
                continue
            note(
                "scores", (student_id, subject, term, session),
                dict(record), index,
            )
            if not dry_run:
                Score.objects.update_or_create(
                    student=Student.objects.get(student_id=student_id),
                    subject=Subject.objects.get(name=subject),
                    term=term, session=session, defaults=values,
                )
        # -- comment approvals ---------------------------------------
        for index, record in enumerate(records("comment_approvals")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                term = _backup_str(record, "term") or DEFAULT_TERM
                session = _backup_str(record, "session")
                suggestion = record.get("suggestion_text")
                if not isinstance(suggestion, str) or not suggestion.strip():
                    raise ValueError("suggestion_text must not be empty")
                status = _backup_str(record, "status") or STATUS_PENDING
                if status not in (
                    STATUS_PENDING, STATUS_APPROVED, STATUS_EDITED,
                    STATUS_REJECTED,
                ):
                    raise ValueError(f"unknown status {status!r}")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student_id {student_id!r}")
                created_at = _parse_backup_datetime(record.get("created_at"))
                decided_at = _parse_backup_datetime(record.get("decided_at"))
                defaults = {
                    "approved_text": _backup_str(record, "approved_text"),
                    "status": status,
                    "provider": _backup_str(record, "provider") or "mock",
                    "prompt_version": _backup_str(record, "prompt_version"),
                    "style": _backup_str(record, "style") or "encouraging",
                    "language": _backup_str(record, "language") or "en",
                    "decided_at": decided_at,
                }
                for key in ("prompt_tokens", "completion_tokens",
                            "total_tokens", "cost_usd"):
                    value = record.get(key)
                    if value is not None and not _is_number(value):
                        raise ValueError(f"{key} must be a number or null")
                    defaults[key] = value
            except ValueError as exc:
                report["errors"].append(
                    f"comment_approvals[{index}]: {exc}"
                )
                continue
            key = (
                student_id, term, session, suggestion,
                _iso_or_none(created_at),
            )
            created = note(
                "comment_approvals", key, dict(record), index
            )
            if not dry_run:
                student = Student.objects.get(student_id=student_id)
                lookup = {
                    "student": student, "term": term, "session": session,
                    "suggestion_text": suggestion,
                }
                if created_at is not None:
                    lookup["created_at"] = created_at
                row = CommentApproval.objects.filter(**lookup).first()
                if row is None:
                    row = CommentApproval(**lookup)
                for field, value in defaults.items():
                    setattr(row, field, value)
                row.save()
                if created and created_at is not None:
                    # auto_now_add stamped "now"; restore the original.
                    CommentApproval.objects.filter(pk=row.pk).update(
                        created_at=created_at
                    )
        # -- attendance ----------------------------------------------
        for index, record in enumerate(records("attendance")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                term = _backup_str(record, "term") or DEFAULT_TERM
                session = _backup_str(record, "session")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student_id {student_id!r}")
                present = _backup_int(record, "days_present")
                absent = _backup_int(record, "days_absent")
                total = _backup_int(record, "total_days")
                if min(present, absent) < 0 or total <= 0:
                    raise ValueError(
                        "attendance days must be >= 0 and total_days > 0"
                    )
                if present + absent > total:
                    raise ValueError(
                        "days_present + days_absent exceeds total_days"
                    )
            except ValueError as exc:
                report["errors"].append(f"attendance[{index}]: {exc}")
                continue
            note(
                "attendance", (student_id, term, session),
                dict(record), index,
            )
            if not dry_run:
                Attendance.objects.update_or_create(
                    student=Student.objects.get(student_id=student_id),
                    term=term, session=session,
                    defaults={
                        "days_present": present,
                        "days_absent": absent,
                        "total_days": total,
                    },
                )
        # -- domain ratings ------------------------------------------
        for index, record in enumerate(records("domain_ratings")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                term = _backup_str(record, "term") or DEFAULT_TERM
                session = _backup_str(record, "session")
                domain = _backup_str(record, "domain")
                trait = _backup_str(record, "trait")
                rating = _backup_int(record, "rating")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student_id {student_id!r}")
                if domain not in _DOMAIN_KEYS:
                    raise ValueError(f"unknown domain {domain!r}")
                if not trait:
                    raise ValueError("trait must not be empty")
                if not 1 <= rating <= 5:
                    raise ValueError("rating must be from 1 to 5")
            except ValueError as exc:
                report["errors"].append(f"domain_ratings[{index}]: {exc}")
                continue
            note(
                "domain_ratings",
                (student_id, term, session, domain, trait),
                dict(record), index,
            )
            if not dry_run:
                DomainRating.objects.update_or_create(
                    student=Student.objects.get(student_id=student_id),
                    term=term, session=session, domain=domain,
                    trait=trait, defaults={"rating": rating},
                )
        # -- remarks ---------------------------------------------------
        for index, record in enumerate(records("remarks")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                term = _backup_str(record, "term") or DEFAULT_TERM
                session = _backup_str(record, "session")
                role = _backup_str(record, "role")
                text = record.get("text")
                author_label = _backup_str(record, "author_label")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student_id {student_id!r}")
                if role not in ("class_teacher", "principal"):
                    raise ValueError(f"unknown role {role!r}")
                if not isinstance(text, str) or not text.strip():
                    raise ValueError("text must not be empty")
                if not author_label:
                    raise ValueError("author_label must not be empty")
            except ValueError as exc:
                report["errors"].append(f"remarks[{index}]: {exc}")
                continue
            note(
                "remarks", (student_id, term, session, role),
                dict(record), index,
            )
            if not dry_run:
                Remark.objects.update_or_create(
                    student=Student.objects.get(student_id=student_id),
                    term=term, session=session, role=role,
                    defaults={"text": text, "author_label": author_label},
                )
        # -- promotions ------------------------------------------------
        for index, record in enumerate(records("promotions")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                term = _backup_str(record, "term") or DEFAULT_TERM
                session = _backup_str(record, "session")
                decision = _backup_str(record, "decision")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student_id {student_id!r}")
                if decision not in ("promoted", "not_promoted", "review"):
                    raise ValueError(f"unknown decision {decision!r}")
                reasons = record.get("reasons") or []
                failed = record.get("failed_subjects") or []
                if not isinstance(reasons, list) or not isinstance(failed, list):
                    raise ValueError(
                        "reasons/failed_subjects must be lists"
                    )
                average = record.get("average")
                if average is not None and not _is_number(average):
                    raise ValueError("average must be a number or null")
                finalized = record.get("finalized", False)
                if not isinstance(finalized, bool):
                    raise ValueError("finalized must be true or false")
                finalized_at = _parse_backup_datetime(
                    record.get("finalized_at")
                )
            except ValueError as exc:
                report["errors"].append(f"promotions[{index}]: {exc}")
                continue
            note(
                "promotions", (student_id, term, session),
                dict(record), index,
            )
            if not dry_run:
                PromotionDecision.objects.update_or_create(
                    student=Student.objects.get(student_id=student_id),
                    term=term, session=session,
                    defaults={
                        "decision": decision,
                        "reasons": [str(item) for item in reasons],
                        "average": average,
                        "failed_subjects": [str(item) for item in failed],
                        "finalized": finalized,
                        "finalized_at": finalized_at,
                    },
                )
        # -- teacher assignments (v1.1; absent in old backups) -------
        for index, record in enumerate(records("teacher_assignments")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                username = _backup_str(record, "username")
                class_name = _backup_str(record, "class_name")
                class_year = _backup_str(record, "class_academic_year")
                subject_name = _backup_str(record, "subject_name")
                if not username or not class_name:
                    raise ValueError("username and class_name are required")
                if (class_name, class_year) not in known["classes"]:
                    raise ValueError(
                        f"class {class_name!r} ({class_year!r}) is not "
                        "in the backup or the database"
                    )
                if subject_name and subject_name not in known["subjects"]:
                    raise ValueError(f"unknown subject {subject_name!r}")
                from django.contrib.auth import get_user_model

                user = get_user_model().objects.filter(
                    username=username
                ).first()
                if user is None:
                    # Backups carry no user accounts/passwords, so an
                    # assignment can only re-link to an existing user.
                    raise ValueError(
                        f"user {username!r} does not exist in this "
                        "installation; create the account first, then "
                        "restore again"
                    )
            except ValueError as exc:
                report["errors"].append(
                    f"teacher_assignments[{index}]: {exc}"
                )
                continue
            note(
                "teacher_assignments",
                (username, class_name, class_year, subject_name),
                dict(record), index,
            )
            if not dry_run:
                TeacherAssignment.objects.get_or_create(
                    user=user,
                    school_class=SchoolClass.objects.get(
                        name=class_name, academic_year=class_year
                    ),
                    subject=(
                        Subject.objects.get(name=subject_name)
                        if subject_name else None
                    ),
                )
        # -- v1.2 sections (absent in old backups) -------------------
        for index, record in enumerate(records("attendance_records")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                day_text = _backup_str(record, "date")
                status = _backup_str(record, "status")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student {student_id!r}")
                from datetime import date as _date

                try:
                    day = _date.fromisoformat(day_text)
                except ValueError:
                    raise ValueError(f"date {day_text!r} is not YYYY-MM-DD")
                if status not in AttendanceRecord.Status.values:
                    raise ValueError(f"unknown status {status!r}")
            except ValueError as exc:
                report["errors"].append(
                    f"attendance_records[{index}]: {exc}"
                )
                continue
            note(
                "attendance_records", (student_id, day_text),
                dict(record), index,
            )
            if not dry_run:
                AttendanceRecord.objects.update_or_create(
                    student=Student.objects.get(student_id=student_id),
                    date=day,
                    defaults={
                        "term": normalise_term(
                            _backup_str(record, "term") or None
                        ),
                        "session": _backup_str(record, "session"),
                        "status": status,
                    },
                )
        for index, record in enumerate(records("subject_registrations")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                subject_name = _backup_str(record, "subject_name")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student {student_id!r}")
                if subject_name not in known["subjects"]:
                    raise ValueError(f"unknown subject {subject_name!r}")
                term = normalise_term(_backup_str(record, "term") or None)
                session = _backup_str(record, "session")
            except ValueError as exc:
                report["errors"].append(
                    f"subject_registrations[{index}]: {exc}"
                )
                continue
            note(
                "subject_registrations",
                (student_id, subject_name, term, session),
                dict(record), index,
            )
            if not dry_run:
                StudentSubjectRegistration.objects.update_or_create(
                    student=Student.objects.get(student_id=student_id),
                    subject=Subject.objects.get(name=subject_name),
                    term=term, session=session,
                    defaults={
                        "is_elective": bool(record.get("is_elective")),
                    },
                )
        for index, record in enumerate(records("promotion_records")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                decision = _backup_str(record, "decision")
                engine = _backup_str(record, "engine_decision") or decision
                overridden = bool(record.get("overridden"))
                reason = _backup_str(record, "override_reason")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student {student_id!r}")
                if decision not in PromotionDecision.Decision.values:
                    raise ValueError(f"unknown decision {decision!r}")
                if engine not in PromotionDecision.Decision.values:
                    raise ValueError(f"unknown engine_decision {engine!r}")
                if overridden and not reason:
                    raise ValueError(
                        "overridden record needs an override_reason"
                    )
                term = normalise_term(_backup_str(record, "term") or None)
                session = _backup_str(record, "session")
                class_refs = {}
                for label in ("from", "to"):
                    name = _backup_str(record, f"{label}_class_name")
                    year = _backup_str(
                        record, f"{label}_class_academic_year"
                    )
                    if name and (name, year) not in known["classes"]:
                        raise ValueError(
                            f"{label} class {name!r} ({year!r}) is not "
                            "in the backup or the database"
                        )
                    class_refs[label] = (name, year)
            except ValueError as exc:
                report["errors"].append(
                    f"promotion_records[{index}]: {exc}"
                )
                continue
            note(
                "promotion_records", (student_id, term, session),
                dict(record), index,
            )
            if not dry_run:
                def _class_or_none(ref):
                    name, year = ref
                    if not name:
                        return None
                    return SchoolClass.objects.get(
                        name=name, academic_year=year
                    )

                PromotionRecord.objects.update_or_create(
                    student=Student.objects.get(student_id=student_id),
                    term=term, session=session,
                    defaults={
                        "decision": decision,
                        "engine_decision": engine,
                        "overridden": overridden,
                        "override_reason": reason,
                        "from_class": _class_or_none(class_refs["from"]),
                        "to_class": _class_or_none(class_refs["to"]),
                    },
                )
        # -- v1.3 moderation records (absent in old backups) ----------
        for index, record in enumerate(records("moderation_records")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                subject_name = _backup_str(record, "subject_name")
                term = normalise_term(_backup_str(record, "term") or None)
                session = _backup_str(record, "session")
                reason = record.get("reason")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student {student_id!r}")
                if subject_name not in known["subjects"]:
                    raise ValueError(f"unknown subject {subject_name!r}")
                if not isinstance(reason, str) or not reason.strip():
                    raise ValueError("reason must not be empty")
                status = _backup_str(record, "status") or "proposed"
                if status not in ModerationRecord.Status.values:
                    raise ValueError(f"unknown status {status!r}")
                values = {}
                for key in (
                    "original_ca_score", "original_exam_score",
                    "original_ca_max", "original_exam_max",
                    "proposed_ca_score", "proposed_exam_score",
                ):
                    value = record.get(key)
                    if not _is_number(value):
                        raise ValueError(f"{key} must be a number")
                    values[key] = float(value)
                if (values["original_ca_max"] <= 0
                        or values["original_exam_max"] <= 0):
                    raise ValueError("original maximums must be positive")
                for key, maximum in (
                    ("original_ca_score", values["original_ca_max"]),
                    ("proposed_ca_score", values["original_ca_max"]),
                    ("original_exam_score", values["original_exam_max"]),
                    ("proposed_exam_score", values["original_exam_max"]),
                ):
                    if not 0 <= values[key] <= maximum:
                        raise ValueError(f"{key} is outside 0..maximum")
                created_at = _parse_backup_datetime(
                    record.get("created_at"))
                decided_at = _parse_backup_datetime(
                    record.get("decided_at"))
                reversed_at = _parse_backup_datetime(
                    record.get("reversed_at"))
                defaults = {
                    **values,
                    "status": status,
                    "decision_note": _backup_str(
                        record, "decision_note"),
                    # Staff links restore as labels only (backups
                    # carry no user accounts), as elsewhere.
                    "proposer_label": _backup_str(
                        record, "proposer_label"),
                    "approver_label": _backup_str(
                        record, "approver_label"),
                    "reversed_by_label": _backup_str(
                        record, "reversed_by_label"),
                    "decided_at": decided_at,
                    "reversed_at": reversed_at,
                }
            except ValueError as exc:
                report["errors"].append(
                    f"moderation_records[{index}]: {exc}"
                )
                continue
            key = (
                student_id, subject_name, term, session,
                values["original_ca_score"],
                values["original_exam_score"],
                values["proposed_ca_score"],
                values["proposed_exam_score"],
                reason, _iso_or_none(created_at),
            )
            created = note(
                "moderation_records", key, dict(record), index
            )
            if not dry_run:
                # Restoring the record never re-applies its score
                # change: the scores section already carries the
                # moderated marks, and re-applying here could undo a
                # later correction.
                student = Student.objects.get(student_id=student_id)
                subject = Subject.objects.get(name=subject_name)
                lookup = {
                    "student": student, "subject": subject,
                    "term": term, "session": session, "reason": reason,
                    "original_ca_score": values["original_ca_score"],
                    "original_exam_score":
                        values["original_exam_score"],
                    "proposed_ca_score": values["proposed_ca_score"],
                    "proposed_exam_score":
                        values["proposed_exam_score"],
                }
                if created_at is not None:
                    lookup["created_at"] = created_at
                row = ModerationRecord.objects.filter(**lookup).first()
                if row is None:
                    row = ModerationRecord(**lookup)
                for field, value in defaults.items():
                    setattr(row, field, value)
                row.score = Score.objects.filter(
                    student=student, subject=subject, term=term,
                    session=session,
                ).first()
                row.save()
                if created and created_at is not None:
                    ModerationRecord.objects.filter(pk=row.pk).update(
                        created_at=created_at
                    )
        # -- v1.4 guardian profiles, releases, announcements ---------
        # (absent in old backups, which restore unchanged)
        def _user_by_label(label):
            if not label:
                return None
            from django.contrib.auth import get_user_model

            return get_user_model().objects.filter(
                username=label
            ).first()

        for index, record in enumerate(records("guardian_profiles")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                username = _backup_str(record, "username")
                if not username:
                    raise ValueError("username is required")
                raw_ids = record.get("student_ids") or []
                if not isinstance(raw_ids, list) or not all(
                    isinstance(sid, str) for sid in raw_ids
                ):
                    raise ValueError(
                        "student_ids must be a list of student_id "
                        "strings"
                    )
                student_ids = list(dict.fromkeys(
                    sid.strip() for sid in raw_ids if sid.strip()
                ))
                user = _user_by_label(username)
                if user is None:
                    # Backups carry no user accounts/passwords, so a
                    # profile can only re-link to an existing user.
                    raise ValueError(
                        f"user {username!r} does not exist in this "
                        "installation; create the account first, then "
                        "restore again"
                    )
            except ValueError as exc:
                report["errors"].append(
                    f"guardian_profiles[{index}]: {exc}"
                )
                continue
            known_ids = [
                sid for sid in student_ids if sid in known["students"]
            ]
            for sid in student_ids:
                if sid not in known["students"]:
                    report["conflicts"].append(
                        f"guardian_profiles[{index}]: student {sid!r} "
                        "not found; profile restored without that "
                        "student"
                    )
            note("guardian_profiles", username, dict(record), index)
            if not dry_run:
                profile, _created = GuardianProfile.objects.get_or_create(
                    user=user
                )
                profile.students.set(
                    Student.objects.filter(student_id__in=known_ids)
                )
        for index, record in enumerate(records("report_releases")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                class_name = _backup_str(record, "class_name")
                class_year = _backup_str(record, "class_academic_year")
                term = normalise_term(_backup_str(record, "term") or None)
                session = _backup_str(record, "session")
                if not class_name:
                    raise ValueError("class_name is required")
                if (class_name, class_year) not in known["classes"]:
                    raise ValueError(
                        f"class {class_name!r} ({class_year!r}) is not "
                        "in the backup or the database"
                    )
                # Null release_at is meaningful: explicitly unreleased.
                release_at = _parse_backup_datetime(
                    record.get("release_at")
                )
                released_by = _user_by_label(
                    _backup_str(record, "released_by_label")
                )
            except ValueError as exc:
                report["errors"].append(
                    f"report_releases[{index}]: {exc}"
                )
                continue
            note(
                "report_releases",
                (class_name, class_year, term, session),
                dict(record), index,
            )
            if not dry_run:
                row, _created = ReportRelease.objects.get_or_create(
                    school_class=SchoolClass.objects.get(
                        name=class_name, academic_year=class_year
                    ),
                    term=term, session=session,
                )
                row.release_at = release_at
                if released_by is not None:
                    row.released_by = released_by
                row.save()
        for index, record in enumerate(records("announcements")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                title = _backup_str(record, "title")
                body = record.get("body")
                if not title:
                    raise ValueError("title must not be empty")
                if not isinstance(body, str) or not body.strip():
                    raise ValueError("body must not be empty")
                audience = _backup_str(record, "audience") or "all"
                if audience not in Announcement.Audience.values:
                    raise ValueError(f"unknown audience {audience!r}")
                class_name = _backup_str(record, "class_name")
                class_year = _backup_str(record, "class_academic_year")
                if audience == Announcement.Audience.CLASS:
                    if not class_name:
                        raise ValueError(
                            "class_name is required for a class "
                            "announcement"
                        )
                    if (class_name, class_year) not in known["classes"]:
                        raise ValueError(
                            f"class {class_name!r} ({class_year!r}) is "
                            "not in the backup or the database"
                        )
                elif class_name:
                    raise ValueError(
                        "class_name may only be set for a class "
                        "announcement"
                    )
                publish_at = _parse_backup_datetime(
                    record.get("publish_at")
                )
                if publish_at is None:
                    raise ValueError("publish_at is required")
                expires_at = _parse_backup_datetime(
                    record.get("expires_at")
                )
                if expires_at is not None and expires_at <= publish_at:
                    raise ValueError(
                        "expires_at must be after publish_at"
                    )
                outbox_recorded_at = _parse_backup_datetime(
                    record.get("outbox_recorded_at")
                )
                created_at = _parse_backup_datetime(
                    record.get("created_at")
                )
                created_by = _user_by_label(
                    _backup_str(record, "created_by_label")
                )
            except ValueError as exc:
                report["errors"].append(
                    f"announcements[{index}]: {exc}"
                )
                continue
            key = (
                title, _iso_or_none(publish_at),
                _iso_or_none(created_at),
            )
            created = note("announcements", key, dict(record), index)
            if not dry_run:
                # Restoring never writes an outbox row itself:
                # outbox_recorded_at is restored as recorded, and an
                # unrecorded current announcement is recorded lazily
                # on the next portal/dashboard view, as usual.
                lookup = {"title": title, "publish_at": publish_at}
                if created_at is not None:
                    lookup["created_at"] = created_at
                row = Announcement.objects.filter(**lookup).first()
                if row is None:
                    row = Announcement(**lookup)
                row.body = body
                row.audience = audience
                row.school_class = (
                    SchoolClass.objects.get(
                        name=class_name, academic_year=class_year
                    )
                    if audience == Announcement.Audience.CLASS
                    else None
                )
                row.expires_at = expires_at
                row.outbox_recorded_at = outbox_recorded_at
                if created_by is not None:
                    row.created_by = created_by
                row.save()
                if created and created_at is not None:
                    Announcement.objects.filter(pk=row.pk).update(
                        created_at=created_at
                    )
        # -- v1.5 CA components (absent in old backups) --------------
        component_maximums = {
            name: maximum
            for name, maximum in AssessmentComponent.objects.values_list(
                "name", "max_score"
            )
        }
        for index, record in enumerate(records("assessment_components")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                name = _backup_str(record, "name")
                if not name:
                    raise ValueError("name must not be empty")
                max_score = record.get("max_score")
                weight = record.get("weight")
                if not _is_number(max_score) or max_score <= 0:
                    raise ValueError("max_score must be positive")
                if not _is_number(weight) or weight <= 0:
                    raise ValueError("weight must be positive")
                sort_order = record.get("sort_order", 0)
                if (
                    isinstance(sort_order, bool)
                    or not isinstance(sort_order, int)
                    or sort_order < 0
                ):
                    raise ValueError(
                        "sort_order must be a whole number >= 0"
                    )
            except ValueError as exc:
                report["errors"].append(
                    f"assessment_components[{index}]: {exc}"
                )
                continue
            component_maximums[name] = float(max_score)
            note(
                "assessment_components", name, dict(record), index
            )
            if not dry_run:
                AssessmentComponent.objects.update_or_create(
                    name=name,
                    defaults={
                        "max_score": float(max_score),
                        "weight": float(weight),
                        "sort_order": sort_order,
                    },
                )
        for index, record in enumerate(records("component_scores")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                subject_name = _backup_str(record, "subject_name")
                component_name = _backup_str(record, "component_name")
                if student_id not in known["students"]:
                    raise ValueError(f"unknown student {student_id!r}")
                if subject_name not in known["subjects"]:
                    raise ValueError(f"unknown subject {subject_name!r}")
                if component_name not in component_maximums:
                    raise ValueError(
                        f"unknown component {component_name!r}"
                    )
                score_value = record.get("score")
                if not _is_number(score_value) or not (
                    0 <= score_value
                    <= component_maximums[component_name]
                ):
                    raise ValueError(
                        "score must be between 0 and the component "
                        "maximum"
                    )
                term = normalise_term(_backup_str(record, "term") or None)
                session = _backup_str(record, "session")
            except ValueError as exc:
                report["errors"].append(
                    f"component_scores[{index}]: {exc}"
                )
                continue
            note(
                "component_scores",
                (student_id, subject_name, component_name, term, session),
                dict(record), index,
            )
            if not dry_run:
                ComponentScore.objects.update_or_create(
                    student=Student.objects.get(student_id=student_id),
                    subject=Subject.objects.get(name=subject_name),
                    component=AssessmentComponent.objects.get(
                        name=component_name
                    ),
                    term=term, session=session,
                    defaults={"score": float(score_value)},
                )
        for index, record in enumerate(records("exam_slots")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                class_name = _backup_str(record, "class_name")
                class_year = _backup_str(record, "class_academic_year")
                subject_name = _backup_str(record, "subject_name")
                if (class_name, class_year) not in known["classes"]:
                    raise ValueError(
                        f"unknown class {class_name!r} "
                        f"({class_year!r})"
                    )
                if subject_name not in known["subjects"]:
                    raise ValueError(
                        f"unknown subject {subject_name!r}"
                    )
                term = normalise_term(_backup_str(record, "term") or None)
                session = _backup_str(record, "session")
                from datetime import date as _date, time as _time

                try:
                    exam_date = _date.fromisoformat(
                        _backup_str(record, "exam_date")
                    )
                    start_time = _time.fromisoformat(
                        _backup_str(record, "start_time")
                    )
                except ValueError:
                    raise ValueError(
                        "exam_date must be YYYY-MM-DD and start_time "
                        "HH:MM"
                    )
                duration = record.get("duration_minutes")
                if (
                    isinstance(duration, bool)
                    or not isinstance(duration, int)
                    or not 1 <= duration <= 720
                ):
                    raise ValueError(
                        "duration_minutes must be a whole number "
                        "from 1 to 720"
                    )
                venue = _backup_str(record, "venue")
                invigilator = _backup_str(record, "invigilator")
            except ValueError as exc:
                report["errors"].append(
                    f"exam_slots[{index}]: {exc}"
                )
                continue
            note(
                "exam_slots",
                (
                    class_name, class_year, subject_name, term, session,
                    exam_date.isoformat(),
                    start_time.strftime("%H:%M"), duration, venue,
                    invigilator,
                ),
                dict(record), index,
            )
            if not dry_run:
                slot_kwargs = {
                    "school_class": SchoolClass.objects.get(
                        name=class_name, academic_year=class_year
                    ),
                    "subject": Subject.objects.get(name=subject_name),
                    "term": term, "session": session,
                    "exam_date": exam_date, "start_time": start_time,
                    "duration_minutes": duration, "venue": venue,
                    "invigilator": invigilator,
                }
                # Identical slots may legitimately exist twice; the
                # restore is idempotent, so only create when none
                # matches (get_or_create would raise on duplicates).
                if not ExamSlot.objects.filter(**slot_kwargs).exists():
                    ExamSlot.objects.create(**slot_kwargs)
        # -- v1.7 question bank / quizzes (absent in old backups) ----
        # Answer keys restore as recorded (staff-only export).
        # Attempt access-code hashes are never in the backup:
        # restored attempts get a fresh hash of an unknown code, so
        # old codes never work after a restore.
        import hashlib as _hashlib
        import secrets as _secrets

        from eduassess.question_bank import (
            BankQuestion as _BankQuestion,
            normalise_answer_key as _normalise_answer_key,
            validate_question as _validate_question,
        )

        def _raw_text(record, key):
            value = record.get(key, "")
            if value is None:
                return ""
            if not isinstance(value, str):
                raise ValueError(f"{key} must be a string")
            return value

        def _quiz_key(record):
            return (
                _backup_str(record, "quiz_title"),
                _backup_str(record, "quiz_subject_name"),
                normalise_term(
                    _backup_str(record, "quiz_term") or None
                ),
                _backup_str(record, "quiz_session"),
            )

        def _quiz_row(quiz_key):
            return Quiz.objects.filter(
                title=quiz_key[0], subject__name=quiz_key[1],
                term=quiz_key[2], session=quiz_key[3],
            ).first()

        question_refs = {
            (subject, topic, text)
            for subject, topic, _difficulty, _qtype, text
            in known["questions"]
        }
        for index, record in enumerate(records("questions")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                subject_name = _backup_str(record, "subject_name")
                if subject_name not in known["subjects"]:
                    raise ValueError(
                        f"unknown subject {subject_name!r}"
                    )
                topic = _backup_str(record, "topic")
                difficulty = _backup_str(
                    record, "difficulty"
                ).lower()
                qtype = _backup_str(record, "qtype").lower()
                text = _raw_text(record, "text")
                options = record.get("options") or []
                if not isinstance(options, list) or not all(
                    isinstance(option, str) for option in options
                ):
                    raise ValueError(
                        "options must be a list of strings"
                    )
                answer_key = _raw_text(record, "answer_key")
                explanation = _raw_text(record, "explanation")
                marks = record.get("marks")
                if not _is_number(marks) or marks <= 0:
                    raise ValueError("marks must be positive")
                is_active = record.get("is_active", True)
                if not isinstance(is_active, bool):
                    raise ValueError("is_active must be true or false")
                core_errors = _validate_question(_BankQuestion(
                    subject=subject_name, topic=topic,
                    difficulty=difficulty, qtype=qtype, text=text,
                    options=tuple(options), answer_key=answer_key,
                    marks=float(marks), explanation=explanation,
                ))
                if core_errors:
                    raise ValueError("; ".join(core_errors))
                answer_key = _normalise_answer_key(
                    qtype, answer_key, options
                )
            except ValueError as exc:
                report["errors"].append(f"questions[{index}]: {exc}")
                continue
            note(
                "questions",
                (subject_name, topic, difficulty, qtype, text),
                dict(record), index,
            )
            question_refs.add((subject_name, topic, text))
            if not dry_run:
                row = Question.objects.filter(
                    subject__name=subject_name, topic=topic,
                    difficulty=difficulty, qtype=qtype, text=text,
                ).first()
                if row is None:
                    row = Question(
                        subject=Subject.objects.get(name=subject_name),
                        topic=topic, difficulty=difficulty,
                        qtype=qtype, text=text,
                    )
                row.options = list(options)
                row.answer_key = answer_key
                row.explanation = explanation
                row.marks = float(marks)
                row.is_active = is_active
                row.save()
        for index, record in enumerate(records("quizzes")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                title = _backup_str(record, "title")
                if not title:
                    raise ValueError("title must not be empty")
                subject_name = _backup_str(record, "subject_name")
                if subject_name not in known["subjects"]:
                    raise ValueError(
                        f"unknown subject {subject_name!r}"
                    )
                class_name = _backup_str(record, "class_name")
                class_year = _backup_str(
                    record, "class_academic_year"
                )
                if class_name and (
                    (class_name, class_year) not in known["classes"]
                ):
                    raise ValueError(
                        f"unknown class {class_name!r} "
                        f"({class_year!r})"
                    )
                term = normalise_term(
                    _backup_str(record, "term") or None
                )
                session = _backup_str(record, "session")
                seed = record.get("seed", 0)
                if isinstance(seed, bool) or not isinstance(seed, int):
                    raise ValueError("seed must be a whole number")
                time_limit = record.get("time_limit_minutes", 0)
                if (
                    isinstance(time_limit, bool)
                    or not isinstance(time_limit, int)
                    or not 0 <= time_limit <= 720
                ):
                    raise ValueError(
                        "time_limit_minutes must be a whole number "
                        "from 0 to 720"
                    )
                max_attempts = record.get("max_attempts", 1)
                if (
                    isinstance(max_attempts, bool)
                    or not isinstance(max_attempts, int)
                    or max_attempts < 1
                ):
                    raise ValueError(
                        "max_attempts must be a whole number >= 1"
                    )
                is_online = record.get("is_online_enabled", False)
                if not isinstance(is_online, bool):
                    raise ValueError(
                        "is_online_enabled must be true or false"
                    )
                component_name = _backup_str(record, "component_name")
                if component_name and (
                    component_name
                    not in known["assessment_components"]
                ):
                    raise ValueError(
                        f"unknown component {component_name!r}"
                    )
            except ValueError as exc:
                report["errors"].append(f"quizzes[{index}]: {exc}")
                continue
            note(
                "quizzes", (title, subject_name, term, session),
                dict(record), index,
            )
            if not dry_run:
                row = Quiz.objects.filter(
                    title=title, subject__name=subject_name,
                    term=term, session=session,
                ).first()
                if row is None:
                    row = Quiz(
                        title=title,
                        subject=Subject.objects.get(name=subject_name),
                        term=term, session=session,
                    )
                row.school_class = (
                    SchoolClass.objects.get(
                        name=class_name, academic_year=class_year
                    ) if class_name else None
                )
                row.seed = seed
                row.time_limit_minutes = time_limit
                row.is_online_enabled = is_online
                row.max_attempts = max_attempts
                row.component = (
                    AssessmentComponent.objects.get(
                        name=component_name
                    ) if component_name else None
                )
                row.save()
        for index, record in enumerate(records("quiz_questions")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                quiz_key = _quiz_key(record)
                if quiz_key not in known["quizzes"]:
                    raise ValueError(
                        f"unknown quiz {quiz_key[0]!r} "
                        f"({quiz_key[1]!r}, {quiz_key[3]} "
                        f"{quiz_key[2]})"
                    )
                question_ref = (
                    _backup_str(record, "question_subject_name"),
                    _backup_str(record, "question_topic"),
                    _raw_text(record, "question_text"),
                )
                if question_ref not in question_refs:
                    raise ValueError(
                        "unknown question "
                        f"{question_ref[0]!r} / "
                        f"{question_ref[1]!r}: "
                        f"{question_ref[2][:60]!r}"
                    )
                order = record.get("order")
                if (
                    isinstance(order, bool)
                    or not isinstance(order, int) or order < 0
                ):
                    raise ValueError(
                        "order must be a whole number >= 0"
                    )
                qtype = _backup_str(record, "qtype").lower()
                if qtype not in ("mcq", "short", "essay"):
                    raise ValueError(
                        "qtype must be one of mcq, short, essay"
                    )
                marks = record.get("marks")
                if not _is_number(marks) or marks <= 0:
                    raise ValueError("marks must be positive")
                correct_answer = _raw_text(record, "correct_answer")
            except ValueError as exc:
                report["errors"].append(
                    f"quiz_questions[{index}]: {exc}"
                )
                continue
            quiz_row = question_row = None
            if not dry_run:
                quiz_row = _quiz_row(quiz_key)
                candidates = Question.objects.filter(
                    subject__name=question_ref[0],
                    topic=question_ref[1], text=question_ref[2],
                )
                question_row = (
                    candidates.filter(qtype=qtype).first()
                    or candidates.first()
                )
                if quiz_row is None or question_row is None:
                    report["errors"].append(
                        f"quiz_questions[{index}]: quiz or question "
                        "could not be resolved in the database"
                    )
                    continue
            note(
                "quiz_questions", (quiz_key, question_ref),
                dict(record), index,
            )
            if not dry_run:
                QuizQuestion.objects.update_or_create(
                    quiz=quiz_row, question=question_row,
                    defaults={
                        "order": order, "qtype": qtype,
                        "marks": float(marks),
                        "correct_answer": correct_answer,
                    },
                )
        for index, record in enumerate(records("quiz_attempts")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                quiz_key = _quiz_key(record)
                if quiz_key not in known["quizzes"]:
                    raise ValueError(
                        f"unknown quiz {quiz_key[0]!r} "
                        f"({quiz_key[1]!r}, {quiz_key[3]} "
                        f"{quiz_key[2]})"
                    )
                student_id = _backup_str(record, "student_id")
                if student_id not in known["students"]:
                    raise ValueError(
                        f"unknown student {student_id!r}"
                    )
                status = _backup_str(record, "status")
                if status not in (
                    "issued", "in_progress", "submitted", "marked",
                    "expired",
                ):
                    raise ValueError(f"unknown status {status!r}")
                raw_answers = record.get("answers") or {}
                raw_manual = record.get("manual_marks") or {}
                if not isinstance(raw_answers, Mapping) or not all(
                    isinstance(value, (str, int, float))
                    and not isinstance(value, bool)
                    for value in raw_answers.values()
                ):
                    raise ValueError(
                        "answers must be an object of answer strings"
                    )
                if not isinstance(raw_manual, Mapping) or not all(
                    _is_number(value) for value in raw_manual.values()
                ):
                    raise ValueError(
                        "manual_marks must be an object of numbers"
                    )
                answers = {
                    str(key): str(value)
                    for key, value in raw_answers.items()
                }
                manual_marks = {
                    str(key): float(value)
                    for key, value in raw_manual.items()
                }
                scores = {}
                for key in (
                    "auto_score", "manual_score", "total_score",
                ):
                    value = record.get(key)
                    if value is not None and (
                        not _is_number(value) or value < 0
                    ):
                        raise ValueError(
                            f"{key} must be a number >= 0 or null"
                        )
                    scores[key] = (
                        float(value) if value is not None else None
                    )
                max_score = record.get("max_score", 0)
                if not _is_number(max_score) or max_score < 0:
                    raise ValueError("max_score must be a number >= 0")
                started_at = _parse_backup_datetime(
                    record.get("started_at")
                )
                deadline_at = _parse_backup_datetime(
                    record.get("deadline_at")
                )
                submitted_at = _parse_backup_datetime(
                    record.get("submitted_at")
                )
                component_applied_at = _parse_backup_datetime(
                    record.get("component_applied_at")
                )
                created_at = _parse_backup_datetime(
                    record.get("created_at")
                )
            except ValueError as exc:
                report["errors"].append(
                    f"quiz_attempts[{index}]: {exc}"
                )
                continue
            note(
                "quiz_attempts",
                (
                    quiz_key, student_id,
                    _iso_or_none(submitted_at),
                    _iso_or_none(created_at),
                ),
                dict(record), index,
            )
            if not dry_run:
                quiz_row = _quiz_row(quiz_key)
                student_row = Student.objects.get(
                    student_id=student_id
                )
                attempt_qs = QuizAttempt.objects.filter(
                    quiz=quiz_row, student=student_row,
                    submitted_at=submitted_at,
                )
                if created_at is not None:
                    attempt_qs = attempt_qs.filter(
                        created_at=created_at
                    )
                existing = attempt_qs.first()
                row = existing or QuizAttempt(
                    quiz=quiz_row, student=student_row
                )
                row.status = status
                row.answers = answers
                row.manual_marks = manual_marks
                row.auto_score = scores["auto_score"]
                row.manual_score = scores["manual_score"]
                row.total_score = scores["total_score"]
                row.max_score = float(max_score)
                row.started_at = started_at
                row.deadline_at = deadline_at
                row.submitted_at = submitted_at
                row.component_applied_at = component_applied_at
                # Fresh hash of an unknown code: codes from before
                # the restore never work; staff reissue them.
                row.access_code_hash = _hashlib.sha256(
                    _secrets.token_urlsafe(32).encode("utf-8")
                ).hexdigest()
                row.save()
                if created_at is not None and (
                    row.created_at != created_at
                ):
                    QuizAttempt.objects.filter(pk=row.pk).update(
                        created_at=created_at
                    )
        # -- v1.8 rubrics/objectives/assignments/meetings -----------
        # Absent in old backups. Submission code hashes are never
        # in the backup: restored submissions have no code until
        # staff reissue one. Meeting guardians re-link by username
        # only to existing profiles.
        from eduassess.rubrics import (
            rubric_from_dicts as _rubric_from_dicts,
        )

        def _objective_keys(record):
            refs = record.get("objectives") or []
            if not isinstance(refs, list):
                raise ValueError("objectives must be a list")
            keys = []
            for ref in refs:
                if not isinstance(ref, Mapping):
                    raise ValueError("objective refs must be objects")
                keys.append((
                    _backup_str(ref, "subject_name"),
                    _backup_str(ref, "code"),
                ))
            return keys

        def _apply_objective_links(row, keys):
            objectives = [
                LearningObjective.objects.filter(
                    subject__name=subject_name, code=code
                ).first()
                for subject_name, code in keys
            ]
            row.objectives.set(
                [item for item in objectives if item is not None]
            )

        for index, record in enumerate(records("rubrics")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                title = _backup_str(record, "title")
                if not title:
                    raise ValueError("title must not be empty")
                subject_name = _backup_str(record, "subject_name")
                if subject_name and (
                    subject_name not in known["subjects"]
                ):
                    raise ValueError(
                        f"unknown subject {subject_name!r}"
                    )
                criteria = record.get("criteria") or []
                _rubric_from_dicts(title, criteria)
            except ValueError as exc:
                report["errors"].append(f"rubrics[{index}]: {exc}")
                continue
            note("rubrics", (title, subject_name), dict(record), index)
            if not dry_run:
                row = Rubric.objects.filter(
                    title=title,
                    subject__name=subject_name or None,
                ).first() if subject_name else Rubric.objects.filter(
                    title=title, subject__isnull=True
                ).first()
                if row is None:
                    row = Rubric(title=title)
                row.subject = (
                    Subject.objects.get(name=subject_name)
                    if subject_name else None
                )
                row.criteria = criteria
                row.save()
        for index, record in enumerate(records("learning_objectives")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                subject_name = _backup_str(record, "subject_name")
                if subject_name not in known["subjects"]:
                    raise ValueError(
                        f"unknown subject {subject_name!r}"
                    )
                code = _backup_str(record, "code")
                title = _backup_str(record, "title")
                if not code or not title:
                    raise ValueError("code and title are required")
                description = _raw_text(record, "description")
                sort_order = record.get("sort_order", 0)
                if isinstance(sort_order, bool) or not isinstance(
                    sort_order, int
                ):
                    raise ValueError("sort_order must be a whole number")
                is_active = record.get("is_active", True)
                if not isinstance(is_active, bool):
                    raise ValueError("is_active must be true or false")
            except ValueError as exc:
                report["errors"].append(
                    f"learning_objectives[{index}]: {exc}"
                )
                continue
            note(
                "learning_objectives", (subject_name, code),
                dict(record), index,
            )
            if not dry_run:
                LearningObjective.objects.update_or_create(
                    subject=Subject.objects.get(name=subject_name),
                    code=code,
                    defaults={
                        "title": title,
                        "description": description,
                        "sort_order": sort_order,
                        "is_active": is_active,
                    },
                )
        # Objective links riding inside questions/scores records.
        if not dry_run:
            for record in records("questions"):
                if not isinstance(record, Mapping):
                    continue
                try:
                    keys = _objective_keys(record)
                except ValueError:
                    continue
                if not keys:
                    continue
                row = Question.objects.filter(
                    subject__name=_backup_str(record, "subject_name"),
                    topic=_backup_str(record, "topic"),
                    text=_raw_text(record, "text"),
                ).first()
                if row is not None:
                    _apply_objective_links(row, keys)
            for record in records("scores"):
                if not isinstance(record, Mapping):
                    continue
                try:
                    keys = _objective_keys(record)
                except ValueError:
                    continue
                if not keys:
                    continue
                row = Score.objects.filter(
                    student__student_id=_backup_str(
                        record, "student_id"
                    ),
                    subject__name=_backup_str(record, "subject"),
                    term=normalise_term(
                        _backup_str(record, "term") or None
                    ),
                    session=_backup_str(record, "session"),
                ).first()
                if row is not None:
                    _apply_objective_links(row, keys)

        def _assignment_key(record, prefix=""):
            return (
                _backup_str(record, f"{prefix}title"),
                _backup_str(record, f"{prefix}class_name"),
                _backup_str(record, f"{prefix}class_academic_year"),
                _backup_str(record, f"{prefix}subject_name"),
                normalise_term(
                    _backup_str(record, f"{prefix}term") or None
                ),
                _backup_str(record, f"{prefix}session"),
                _iso_or_none(_parse_backup_datetime(
                    record.get(f"{prefix}due_at")
                )),
            )

        def _assignment_row(key):
            return Assignment.objects.filter(
                title=key[0], school_class__name=key[1],
                school_class__academic_year=key[2],
                subject__name=key[3], term=key[4], session=key[5],
                due_at=_parse_backup_datetime(key[6]),
            ).first()

        for index, record in enumerate(records("assignments")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                key = _assignment_key(record)
                title, class_name, class_year, subject_name = key[:4]
                if not title:
                    raise ValueError("title must not be empty")
                if (class_name, class_year) not in known["classes"]:
                    raise ValueError(f"unknown class {class_name!r}")
                if subject_name not in known["subjects"]:
                    raise ValueError(
                        f"unknown subject {subject_name!r}"
                    )
                if key[6] is None:
                    raise ValueError("due_at must be a datetime")
                max_marks = record.get("max_marks")
                if not _is_number(max_marks) or max_marks <= 0:
                    raise ValueError("max_marks must be positive")
                is_published = record.get("is_published", True)
                if not isinstance(is_published, bool):
                    raise ValueError(
                        "is_published must be true or false"
                    )
                component_name = _backup_str(record, "component_name")
                if component_name and (
                    component_name
                    not in known["assessment_components"]
                ):
                    raise ValueError(
                        f"unknown component {component_name!r}"
                    )
                rubric_title = _backup_str(record, "rubric_title")
                rubric_subject = _backup_str(
                    record, "rubric_subject_name"
                )
                if rubric_title and (
                    (rubric_title, rubric_subject)
                    not in known["rubrics"]
                ):
                    raise ValueError(
                        f"unknown rubric {rubric_title!r}"
                    )
                instructions = _raw_text(record, "instructions")
                objective_keys = _objective_keys(record)
            except ValueError as exc:
                report["errors"].append(
                    f"assignments[{index}]: {exc}"
                )
                continue
            note("assignments", key, dict(record), index)
            if not dry_run:
                row = _assignment_row(key)
                if row is None:
                    row = Assignment(
                        title=title,
                        school_class=SchoolClass.objects.get(
                            name=class_name,
                            academic_year=class_year,
                        ),
                        subject=Subject.objects.get(
                            name=subject_name
                        ),
                        term=key[4], session=key[5],
                        due_at=_parse_backup_datetime(key[6]),
                    )
                row.instructions = instructions
                row.max_marks = float(max_marks)
                row.is_published = is_published
                row.component = (
                    AssessmentComponent.objects.get(
                        name=component_name
                    ) if component_name else None
                )
                row.rubric = (
                    Rubric.objects.filter(
                        title=rubric_title,
                        subject__name=rubric_subject or None,
                    ).first() if rubric_title and rubric_subject
                    else Rubric.objects.filter(
                        title=rubric_title, subject__isnull=True
                    ).first() if rubric_title else None
                )
                row.save()
                _apply_objective_links(row, objective_keys)
        for index, record in enumerate(
            records("assignment_submissions")
        ):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                key = _assignment_key(record, prefix="assignment_")
                if key not in known["assignments"]:
                    raise ValueError(
                        f"unknown assignment {key[0]!r}"
                    )
                student_id = _backup_str(record, "student_id")
                if student_id not in known["students"]:
                    raise ValueError(
                        f"unknown student {student_id!r}"
                    )
                status = _backup_str(record, "status")
                if status not in ("issued", "submitted", "graded"):
                    raise ValueError(f"unknown status {status!r}")
                source = _backup_str(record, "source") or "paper"
                if source not in ("code", "paper"):
                    raise ValueError(f"unknown source {source!r}")
                grade_score = record.get("grade_score")
                if grade_score is not None and (
                    not _is_number(grade_score) or grade_score < 0
                ):
                    raise ValueError(
                        "grade_score must be a number >= 0 or null"
                    )
                selections = record.get("rubric_selections") or {}
                if not isinstance(selections, Mapping) or not all(
                    isinstance(value, str)
                    for value in selections.values()
                ):
                    raise ValueError(
                        "rubric_selections must be an object of "
                        "level labels"
                    )
                is_late = record.get("is_late", False)
                if not isinstance(is_late, bool):
                    raise ValueError("is_late must be true or false")
                submission_text = _raw_text(
                    record, "submission_text"
                )
                feedback = _raw_text(record, "feedback")
                submitted_at = _parse_backup_datetime(
                    record.get("submitted_at")
                )
                graded_at = _parse_backup_datetime(
                    record.get("graded_at")
                )
                component_applied_at = _parse_backup_datetime(
                    record.get("component_applied_at")
                )
            except ValueError as exc:
                report["errors"].append(
                    f"assignment_submissions[{index}]: {exc}"
                )
                continue
            note(
                "assignment_submissions", (key, student_id),
                dict(record), index,
            )
            if not dry_run:
                assignment_row = _assignment_row(key)
                student_row = Student.objects.get(
                    student_id=student_id
                )
                row, _created = (
                    AssignmentSubmission.objects.get_or_create(
                        assignment=assignment_row,
                        student=student_row,
                    )
                )
                row.status = status
                row.source = source
                row.submission_text = submission_text
                row.submitted_at = submitted_at
                row.is_late = is_late
                row.grade_score = (
                    float(grade_score)
                    if grade_score is not None else None
                )
                row.feedback = feedback
                row.rubric_selections = {
                    str(k): v for k, v in selections.items()
                }
                row.graded_at = graded_at
                row.component_applied_at = component_applied_at
                # No code hash in the backup: restored submissions
                # have no working code until staff reissue one.
                if _created:
                    row.access_code_hash = None
                row.save()

        def _event_key(record, prefix="event_"):
            return (
                _backup_str(record, f"{prefix}title"),
                _backup_str(record, f"{prefix}class_name"),
                _backup_str(record, f"{prefix}class_academic_year"),
                normalise_term(
                    _backup_str(record, f"{prefix}term") or None
                ),
                _backup_str(record, f"{prefix}session"),
            )

        def _event_row(key):
            qs = MeetingEvent.objects.filter(
                title=key[0], term=key[3], session=key[4],
            )
            if key[1]:
                qs = qs.filter(
                    school_class__name=key[1],
                    school_class__academic_year=key[2],
                )
            else:
                qs = qs.filter(school_class__isnull=True)
            return qs.first()

        for index, record in enumerate(records("meeting_events")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                key = (
                    _backup_str(record, "title"),
                    _backup_str(record, "class_name"),
                    _backup_str(record, "class_academic_year"),
                    normalise_term(
                        _backup_str(record, "term") or None
                    ),
                    _backup_str(record, "session"),
                )
                if not key[0]:
                    raise ValueError("title must not be empty")
                if key[1] and (key[1], key[2]) not in known["classes"]:
                    raise ValueError(f"unknown class {key[1]!r}")
                is_published = record.get("is_published", True)
                if not isinstance(is_published, bool):
                    raise ValueError(
                        "is_published must be true or false"
                    )
                description = _raw_text(record, "description")
            except ValueError as exc:
                report["errors"].append(
                    f"meeting_events[{index}]: {exc}"
                )
                continue
            note("meeting_events", key, dict(record), index)
            if not dry_run:
                row = _event_row(key)
                if row is None:
                    row = MeetingEvent(
                        title=key[0], term=key[3], session=key[4],
                        school_class=(
                            SchoolClass.objects.get(
                                name=key[1], academic_year=key[2]
                            ) if key[1] else None
                        ),
                    )
                row.description = description
                row.is_published = is_published
                row.save()
        for index, record in enumerate(records("meeting_slots")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                event_key = _event_key(record)
                if event_key not in known["meeting_events"]:
                    raise ValueError(
                        f"unknown meeting event {event_key[0]!r}"
                    )
                starts_at = _parse_backup_datetime(
                    record.get("starts_at")
                )
                ends_at = _parse_backup_datetime(record.get("ends_at"))
                if starts_at is None or ends_at is None:
                    raise ValueError(
                        "starts_at/ends_at must be datetimes"
                    )
                if ends_at <= starts_at:
                    raise ValueError("slot must end after it starts")
                teacher = _backup_str(record, "teacher_label")
                location = _backup_str(record, "location")
            except ValueError as exc:
                report["errors"].append(
                    f"meeting_slots[{index}]: {exc}"
                )
                continue
            note(
                "meeting_slots",
                (event_key, _iso_or_none(starts_at), teacher),
                dict(record), index,
            )
            if not dry_run:
                event_row = _event_row(event_key)
                row = MeetingSlot.objects.filter(
                    event=event_row, starts_at=starts_at,
                    teacher_label=teacher,
                ).first()
                if row is None:
                    row = MeetingSlot(
                        event=event_row, starts_at=starts_at,
                        teacher_label=teacher,
                    )
                row.ends_at = ends_at
                row.location = location
                row.save()
        for index, record in enumerate(records("meeting_bookings")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                event_key = _event_key(record)
                if event_key not in known["meeting_events"]:
                    raise ValueError(
                        f"unknown meeting event {event_key[0]!r}"
                    )
                slot_starts = _parse_backup_datetime(
                    record.get("slot_starts_at")
                )
                teacher = _backup_str(record, "slot_teacher_label")
                slot_key = (
                    event_key, _iso_or_none(slot_starts), teacher
                )
                if slot_key not in known["meeting_slots"]:
                    raise ValueError("unknown meeting slot")
                student_id = _backup_str(record, "student_id")
                if student_id not in known["students"]:
                    raise ValueError(
                        f"unknown student {student_id!r}"
                    )
                status = _backup_str(record, "status")
                if status not in ("booked", "cancelled"):
                    raise ValueError(f"unknown status {status!r}")
                created_at = _parse_backup_datetime(
                    record.get("created_at")
                )
                cancelled_at = _parse_backup_datetime(
                    record.get("cancelled_at")
                )
                cancelled_by = _backup_str(
                    record, "cancelled_by_label"
                )
                guardian_username = _backup_str(
                    record, "guardian_username"
                )
            except ValueError as exc:
                report["errors"].append(
                    f"meeting_bookings[{index}]: {exc}"
                )
                continue
            note(
                "meeting_bookings",
                (
                    event_key, _iso_or_none(slot_starts), teacher,
                    student_id, status, _iso_or_none(created_at),
                ),
                dict(record), index,
            )
            if not dry_run:
                from django.db import IntegrityError as _IntegrityError

                event_row = _event_row(event_key)
                slot_row = MeetingSlot.objects.filter(
                    event=event_row, starts_at=slot_starts,
                    teacher_label=teacher,
                ).first()
                student_row = Student.objects.get(
                    student_id=student_id
                )
                guardian_row = (
                    GuardianProfile.objects.filter(
                        user__username=guardian_username
                    ).first() if guardian_username else None
                )
                existing = MeetingBooking.objects.filter(
                    slot=slot_row, student=student_row,
                    status=status,
                )
                if created_at is not None:
                    existing = existing.filter(
                        created_at=created_at
                    )
                row = existing.first()
                if row is None:
                    row = MeetingBooking(
                        slot=slot_row, event=event_row,
                        student=student_row,
                    )
                row.guardian = guardian_row
                row.status = status
                row.cancelled_at = cancelled_at
                row.cancelled_by_label = cancelled_by
                try:
                    row.save()
                except _IntegrityError:
                    report["errors"].append(
                        f"meeting_bookings[{index}]: booking "
                        "clashes with an active booking; skipped"
                    )
                    continue
                if created_at is not None and (
                    row.created_at != created_at
                ):
                    MeetingBooking.objects.filter(pk=row.pk).update(
                        created_at=created_at
                    )
        # -- v1.9 fees/library/behaviour/clinic ----------------------
        # Absent in old backups. Money arrives as strings and is
        # parsed Decimal-exact via the core. Nested fee lines and
        # payments upsert by natural sub-key + occurrence, so
        # re-importing never duplicates and never deletes rows the
        # backup does not mention. Clinic visits restore only when
        # the section is present (export excludes them by default).
        from datetime import date as _date

        from eduassess.behaviour import (
            validate_behaviour_points as _validate_points,
        )
        from eduassess.fees import (
            to_decimal as _to_decimal,
            validate_fee_amount as _validate_fee_amount,
        )
        from eduassess.library import (
            validate_loan_dates as _validate_loan_dates,
        )

        def _backup_date(record, key, required=True):
            value = record.get(key)
            if value is None or value == "":
                if required:
                    raise ValueError(f"{key} must be a date")
                return None
            if not isinstance(value, str):
                raise ValueError(f"{key} must be an ISO date string")
            try:
                return _date.fromisoformat(value.strip())
            except ValueError:
                raise ValueError(
                    f"{key} must be an ISO date string"
                ) from None

        def _backup_money(record, key):
            value = record.get(key)
            if isinstance(value, bool) or value is None:
                raise ValueError(f"{key} must be an amount string")
            try:
                amount = _to_decimal(value)
            except ValueError:
                raise ValueError(
                    f"{key} must be an amount string"
                ) from None
            errors = _validate_fee_amount(amount)
            if errors:
                raise ValueError(f"{key}: {'; '.join(errors)}")
            return amount

        def _backup_bool(record, key, default):
            value = record.get(key, default)
            if not isinstance(value, bool):
                raise ValueError(f"{key} must be true or false")
            return value

        def _book_key(record, prefix="book_"):
            return (
                _backup_str(record, f"{prefix}title"),
                _backup_str(record, f"{prefix}isbn"),
                _backup_str(record, f"{prefix}author"),
            )

        def _book_row(key):
            return LibraryBook.objects.filter(
                title=key[0], isbn=key[1], author=key[2]
            ).order_by("id").first()

        for index, record in enumerate(records("fee_invoices")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                if student_id not in known["students"]:
                    raise ValueError(
                        f"unknown student {student_id!r}"
                    )
                term = normalise_term(
                    _backup_str(record, "term") or None
                )
                session = _backup_str(record, "session")
                currency_label = _backup_str(
                    record, "currency_label"
                )[:20]
                due_date = _backup_date(
                    record, "due_date", required=False
                )
                notes = _raw_text(record, "notes")
                raw_lines = record.get("line_items") or []
                raw_payments = record.get("payments") or []
                if not isinstance(raw_lines, list):
                    raise ValueError("line_items must be a list")
                if not isinstance(raw_payments, list):
                    raise ValueError("payments must be a list")
                lines = []
                for line in raw_lines:
                    if not isinstance(line, Mapping):
                        raise ValueError(
                            "line_items entries must be objects"
                        )
                    description = _backup_str(line, "description")
                    if not description:
                        raise ValueError(
                            "line description must not be empty"
                        )
                    lines.append((
                        description,
                        _backup_money(line, "amount"),
                    ))
                payments = []
                for payment in raw_payments:
                    if not isinstance(payment, Mapping):
                        raise ValueError(
                            "payments entries must be objects"
                        )
                    payments.append({
                        "amount": _backup_money(payment, "amount"),
                        "method_label": _backup_str(
                            payment, "method_label"
                        )[:100],
                        "reference": _backup_str(
                            payment, "reference"
                        )[:100],
                        "paid_on": _backup_date(payment, "paid_on"),
                        "notes": _raw_text(payment, "notes"),
                    })
            except ValueError as exc:
                report["errors"].append(
                    f"fee_invoices[{index}]: {exc}"
                )
                continue
            note(
                "fee_invoices", (student_id, term, session),
                dict(record), index,
            )
            if not dry_run:
                invoice, _created = FeeInvoice.objects.update_or_create(
                    student=Student.objects.get(
                        student_id=student_id
                    ),
                    term=term, session=session,
                    defaults={
                        "currency_label": currency_label,
                        "due_date": due_date,
                        "notes": notes,
                    },
                )
                # Upsert nested rows by sub-key + occurrence.
                existing_lines = {}
                for row in invoice.line_items.all():
                    existing_lines.setdefault(
                        (row.description, row.amount), []
                    ).append(row)
                seen_lines = {}
                for description, amount in lines:
                    sub_key = (description, amount)
                    occurrence = seen_lines.get(sub_key, 0)
                    seen_lines[sub_key] = occurrence + 1
                    if occurrence >= len(
                        existing_lines.get(sub_key, [])
                    ):
                        FeeLineItem.objects.create(
                            invoice=invoice,
                            description=description, amount=amount,
                        )
                existing_payments = {}
                for row in invoice.payments.all():
                    existing_payments.setdefault(
                        (
                            row.amount, row.method_label,
                            row.reference, row.paid_on,
                        ),
                        [],
                    ).append(row)
                seen_payments = {}
                for payment in payments:
                    sub_key = (
                        payment["amount"], payment["method_label"],
                        payment["reference"], payment["paid_on"],
                    )
                    occurrence = seen_payments.get(sub_key, 0)
                    seen_payments[sub_key] = occurrence + 1
                    matches = existing_payments.get(sub_key, [])
                    if occurrence < len(matches):
                        row = matches[occurrence]
                        if row.notes != payment["notes"]:
                            row.notes = payment["notes"]
                            row.save(
                                update_fields=["notes", "updated_at"]
                            )
                    else:
                        FeePayment.objects.create(
                            invoice=invoice, **payment
                        )
        for index, record in enumerate(records("library_books")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                title = _backup_str(record, "title")
                if not title:
                    raise ValueError("title must not be empty")
                author = _backup_str(record, "author")
                isbn = _backup_str(record, "isbn")
                subject_name = _backup_str(record, "subject_name")
                if subject_name and (
                    subject_name not in known["subjects"]
                ):
                    raise ValueError(
                        f"unknown subject {subject_name!r}"
                    )
                is_active = _backup_bool(record, "is_active", True)
            except ValueError as exc:
                report["errors"].append(
                    f"library_books[{index}]: {exc}"
                )
                continue
            note(
                "library_books", (title, isbn, author),
                dict(record), index,
            )
            if not dry_run:
                row = _book_row((title, isbn, author))
                if row is None:
                    row = LibraryBook(
                        title=title, isbn=isbn, author=author
                    )
                row.subject = (
                    Subject.objects.get(name=subject_name)
                    if subject_name else None
                )
                row.is_active = is_active
                row.save()
        for index, record in enumerate(records("book_copies")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                copy_code = _backup_str(record, "copy_code")
                if not copy_code:
                    raise ValueError("copy_code must not be empty")
                book_key = _book_key(record)
                if book_key not in known["library_books"]:
                    raise ValueError(
                        f"unknown book {book_key[0]!r}"
                    )
                status = _backup_str(record, "status") or "available"
                if status not in dict(BookCopy.STATUS_CHOICES):
                    raise ValueError(f"unknown status {status!r}")
                notes = _raw_text(record, "notes")
            except ValueError as exc:
                report["errors"].append(
                    f"book_copies[{index}]: {exc}"
                )
                continue
            note("book_copies", copy_code, dict(record), index)
            if not dry_run:
                BookCopy.objects.update_or_create(
                    copy_code=copy_code,
                    defaults={
                        "book": _book_row(book_key),
                        "status": status,
                        "notes": notes,
                    },
                )
        active_loan_copies = set(
            LibraryLoan.objects.filter(
                returned_on__isnull=True
            ).values_list("copy__copy_code", flat=True)
        )
        for index, record in enumerate(records("library_loans")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                copy_code = _backup_str(record, "copy_code")
                if copy_code not in known["book_copies"]:
                    raise ValueError(
                        f"unknown copy {copy_code!r}"
                    )
                student_id = _backup_str(record, "student_id")
                if student_id not in known["students"]:
                    raise ValueError(
                        f"unknown student {student_id!r}"
                    )
                borrowed_on = _backup_date(record, "borrowed_on")
                due_on = _backup_date(record, "due_on")
                returned_on = _backup_date(
                    record, "returned_on", required=False
                )
                errors = _validate_loan_dates(
                    borrowed_on, due_on, returned_on
                )
                if errors:
                    raise ValueError("; ".join(errors))
                notes = _raw_text(record, "notes")
                loan_key = (
                    copy_code, student_id,
                    borrowed_on.isoformat(), due_on.isoformat(),
                )
                if (
                    returned_on is None
                    and copy_code in active_loan_copies
                    and loan_key not in known["library_loans"]
                ):
                    raise ValueError(
                        f"copy {copy_code!r} already has an "
                        "active loan"
                    )
            except ValueError as exc:
                report["errors"].append(
                    f"library_loans[{index}]: {exc}"
                )
                continue
            note("library_loans", loan_key, dict(record), index)
            if returned_on is None:
                active_loan_copies.add(copy_code)
            if not dry_run:
                from django.db import IntegrityError as _LoanError

                copy_row = BookCopy.objects.get(copy_code=copy_code)
                student_row = Student.objects.get(
                    student_id=student_id
                )
                row = LibraryLoan.objects.filter(
                    copy=copy_row, student=student_row,
                    borrowed_on=borrowed_on, due_on=due_on,
                ).order_by("id").first()
                if row is None:
                    row = LibraryLoan(
                        copy=copy_row, student=student_row,
                        borrowed_on=borrowed_on, due_on=due_on,
                    )
                row.returned_on = returned_on
                row.notes = notes
                try:
                    with transaction.atomic():
                        row.save()
                except _LoanError:
                    report["errors"].append(
                        f"library_loans[{index}]: copy "
                        f"{copy_code!r} already has an active "
                        "loan; skipped"
                    )
                    continue
        for index, record in enumerate(
            records("library_reservations")
        ):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                book_key = _book_key(record)
                if book_key not in known["library_books"]:
                    raise ValueError(
                        f"unknown book {book_key[0]!r}"
                    )
                student_id = _backup_str(record, "student_id")
                if student_id not in known["students"]:
                    raise ValueError(
                        f"unknown student {student_id!r}"
                    )
                status = _backup_str(record, "status") or "waiting"
                if status not in dict(
                    LibraryReservation.STATUS_CHOICES
                ):
                    raise ValueError(f"unknown status {status!r}")
                reserved_at = _parse_backup_datetime(
                    record.get("reserved_at")
                )
                ready_until = _backup_date(
                    record, "ready_until", required=False
                )
            except ValueError as exc:
                report["errors"].append(
                    f"library_reservations[{index}]: {exc}"
                )
                continue
            note(
                "library_reservations",
                (book_key, student_id, _iso_or_none(reserved_at)),
                dict(record), index,
            )
            if not dry_run:
                book_row = _book_row(book_key)
                student_row = Student.objects.get(
                    student_id=student_id
                )
                existing = LibraryReservation.objects.filter(
                    book=book_row, student=student_row,
                )
                if reserved_at is not None:
                    existing = existing.filter(
                        reserved_at=reserved_at
                    )
                row = existing.order_by("id").first()
                if row is None:
                    row = LibraryReservation(
                        book=book_row, student=student_row
                    )
                row.status = status
                row.ready_until = ready_until
                row.save()
                if reserved_at is not None and (
                    row.reserved_at != reserved_at
                ):
                    LibraryReservation.objects.filter(
                        pk=row.pk
                    ).update(reserved_at=reserved_at)
        for index, record in enumerate(records("behaviour_records")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                if student_id not in known["students"]:
                    raise ValueError(
                        f"unknown student {student_id!r}"
                    )
                category = _backup_str(record, "category") or "other"
                points = record.get("points")
                errors = _validate_points(points)
                if errors:
                    raise ValueError("; ".join(errors))
                occurred_on = _backup_date(record, "occurred_on")
                summary = _backup_str(record, "summary")
                if not summary:
                    raise ValueError("summary must not be empty")
                detail_notes = _raw_text(record, "detail_notes")
                staff_only = _backup_bool(
                    record, "detail_notes_staff_only", True
                )
                created_at = _parse_backup_datetime(
                    record.get("created_at")
                )
            except ValueError as exc:
                report["errors"].append(
                    f"behaviour_records[{index}]: {exc}"
                )
                continue
            note(
                "behaviour_records",
                (
                    student_id, occurred_on.isoformat(), category,
                    points, summary, _iso_or_none(created_at),
                ),
                dict(record), index,
            )
            if not dry_run:
                student_row = Student.objects.get(
                    student_id=student_id
                )
                existing = BehaviourRecord.objects.filter(
                    student=student_row, occurred_on=occurred_on,
                    category=category, points=points,
                    summary=summary,
                )
                if created_at is not None:
                    existing = existing.filter(
                        created_at=created_at
                    )
                row = existing.order_by("id").first()
                if row is None:
                    row = BehaviourRecord(
                        student=student_row,
                        occurred_on=occurred_on, category=category,
                        points=points, summary=summary,
                    )
                row.detail_notes = detail_notes
                row.detail_notes_staff_only = staff_only
                row.save()
                if created_at is not None and (
                    row.created_at != created_at
                ):
                    BehaviourRecord.objects.filter(pk=row.pk).update(
                        created_at=created_at
                    )
        # Clinic visits restore only when the section is present;
        # export excludes them unless explicitly opted in.
        for index, record in enumerate(records("clinic_visits")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                student_id = _backup_str(record, "student_id")
                if student_id not in known["students"]:
                    raise ValueError(
                        f"unknown student {student_id!r}"
                    )
                visited_on = _backup_date(record, "visited_on")
                reason_category = _backup_str(
                    record, "reason_category"
                )[:100]
                guardian_summary = _raw_text(
                    record, "guardian_summary"
                )
                staff_notes = _raw_text(record, "staff_notes")
                follow_up_on = _backup_date(
                    record, "follow_up_on", required=False
                )
                if (
                    follow_up_on is not None
                    and follow_up_on < visited_on
                ):
                    raise ValueError(
                        "follow_up_on must not be before visited_on"
                    )
                created_at = _parse_backup_datetime(
                    record.get("created_at")
                )
            except ValueError as exc:
                report["errors"].append(
                    f"clinic_visits[{index}]: {exc}"
                )
                continue
            note(
                "clinic_visits",
                (
                    student_id, visited_on.isoformat(),
                    reason_category, guardian_summary,
                    _iso_or_none(created_at),
                ),
                dict(record), index,
            )
            if not dry_run:
                student_row = Student.objects.get(
                    student_id=student_id
                )
                existing = ClinicVisit.objects.filter(
                    student=student_row, visited_on=visited_on,
                    reason_category=reason_category,
                    guardian_summary=guardian_summary,
                )
                if created_at is not None:
                    existing = existing.filter(
                        created_at=created_at
                    )
                row = existing.order_by("id").first()
                if row is None:
                    row = ClinicVisit(
                        student=student_row, visited_on=visited_on,
                        reason_category=reason_category,
                        guardian_summary=guardian_summary,
                    )
                row.staff_notes = staff_notes
                row.follow_up_on = follow_up_on
                row.save()
                if created_at is not None and (
                    row.created_at != created_at
                ):
                    ClinicVisit.objects.filter(pk=row.pk).update(
                        created_at=created_at
                    )
        # -- school settings -------------------------------------------
        settings_record = payload.get("school_settings")
        if settings_record is not None:
            try:
                cleaned = clean_school_settings(settings_record)
            except ValueError as exc:
                report["errors"].append(f"school_settings: {exc}")
            else:
                if SchoolSettings.objects.exists():
                    report["updated"]["school_settings"] += 1
                else:
                    report["created"]["school_settings"] += 1
                if not dry_run:
                    row = school_settings_row() or SchoolSettings()
                    for field, value in cleaned.items():
                        setattr(row, field, value)
                    row.save()
        # -- audit -------------------------------------------------------
        for index, record in enumerate(records("audit")):
            try:
                if not isinstance(record, Mapping):
                    raise ValueError("record must be an object")
                action = _backup_str(record, "action")
                if not action:
                    raise ValueError("action must not be empty")
                actor_label = _backup_str(record, "actor_label")
                student_id = record.get("student_id")
                if student_id is not None and not isinstance(student_id, str):
                    raise ValueError("student_id must be a string or null")
                detail = record.get("detail") or ""
                if not isinstance(detail, str):
                    raise ValueError("detail must be a string")
                created_at = _parse_backup_datetime(record.get("created_at"))
            except ValueError as exc:
                report["errors"].append(f"audit[{index}]: {exc}")
                continue
            if student_id and student_id not in known["students"]:
                report["conflicts"].append(
                    f"audit[{index}]: student {student_id!r} not found; "
                    "entry restored without a student link"
                )
                student_id = None
            key = (
                action, actor_label, student_id, detail,
                _iso_or_none(created_at),
            )
            created = note("audit", key, dict(record), index)
            if not dry_run and created:
                row = AuditLog.objects.create(
                    action=action,
                    actor_label=actor_label,
                    student=(
                        Student.objects.filter(
                            student_id=student_id
                        ).first() if student_id else None
                    ),
                    detail=detail,
                )
                if created_at is not None:
                    AuditLog.objects.filter(pk=row.pk).update(
                        created_at=created_at
                    )

    if dry_run:
        run()
    else:
        with transaction.atomic():
            run()
            _write_audit(
                "backup_imported",
                actor=actor,
                detail=(
                    f"Backup restore applied: created "
                    f"{sum(report['created'].values())}, updated "
                    f"{sum(report['updated'].values())}, conflicts "
                    f"{len(report['conflicts'])}, errors "
                    f"{len(report['errors'])}."
                ),
            )
        bump_cache_version()
    return finish()


# --- Audit viewer + health --------------------------------------------------

def audit_entries(action="", actor="", date_from=None, date_to=None,
                  limit=200):
    """Filtered audit rows, newest first.

    ``actor`` matches the stored actor label or the linked user's
    username (case-insensitive substring). ``date_from``/``date_to``
    are ``datetime.date`` values, inclusive on both ends. ``limit``
    caps the rows returned (``None`` for all matching).
    """
    from django.db.models import Q

    from .models import AuditLog

    rows = AuditLog.objects.select_related("actor", "student").order_by(
        "-created_at", "-id"
    )
    action = (action or "").strip()
    if action:
        rows = rows.filter(action=action)
    actor = (actor or "").strip()
    if actor:
        rows = rows.filter(
            Q(actor_label__icontains=actor)
            | Q(actor__username__icontains=actor)
        )
    if date_from is not None:
        rows = rows.filter(created_at__date__gte=date_from)
    if date_to is not None:
        rows = rows.filter(created_at__date__lte=date_to)
    if limit is not None:
        limit = int(limit)
        if limit <= 0:
            raise ValueError("limit must be a positive integer")
        rows = rows[:limit]
    return rows


def audit_actions() -> list:
    """Distinct audit action names present, sorted (filter choices)."""
    from .models import AuditLog

    return sorted(
        AuditLog.objects.values_list("action", flat=True).distinct()
    )


def _escape_csv_cell(value) -> str:
    """Neutralise spreadsheet formula injection in one CSV cell.

    Uses the core ``eduassess.security.escape_csv_cell`` when present
    (v0.9 core), with an identical local fallback so this layer works
    before/without it: a cell whose first non-space character could
    start a formula (``= + - @`` or a leading tab/CR) is prefixed
    with a single quote, which spreadsheets display as text.
    """
    text = "" if value is None else str(value)
    try:
        from eduassess.security import escape_csv_cell

        return str(escape_csv_cell(text))
    except Exception:
        pass
    stripped = text.lstrip(" \t\r\n")
    if stripped[:1] in ("=", "+", "-", "@") or text[:1] in ("\t", "\r"):
        return "'" + text
    return text


def audit_csv_text(entries) -> str:
    """Audit entries as CSV text (header: created_at,action,...).

    Every data cell is formula-escaped (see ``_escape_csv_cell``):
    actor labels, student IDs and details are user-influenced text
    and must not execute as spreadsheet formulas when staff open the
    export.
    """
    import csv
    import io

    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        ["created_at", "action", "actor", "student_id", "detail"]
    )
    for entry in entries:
        writer.writerow([
            _escape_csv_cell(
                _iso_or_none(_row_value(entry, "created_at")) or ""),
            _escape_csv_cell(_row_value(entry, "action", "")),
            _escape_csv_cell(
                _row_value(entry, "actor_label", "")
                or _actor_label(_row_value(entry, "actor"))),
            _escape_csv_cell(
                entry.student.student_id
                if getattr(entry, "student_id", None)
                and getattr(entry, "student", None) is not None
                else _row_value(entry, "student_id", "") or ""
            ),
            _escape_csv_cell(_row_value(entry, "detail", "")),
        ])
    return out.getvalue()


def ai_configured() -> bool:
    """True when a real AI provider key is present in env/settings.

    Presence only -- the key value is never returned, logged or
    included in any payload.
    """
    return bool(os.environ.get(ENV_API_KEY) or _setting(ENV_API_KEY, None))


def health_status() -> dict:
    """Service health: version, database, AI presence, headline counts.

    ``db_ok`` is a real database round-trip (connect, then the count
    queries below -- the ORM probe this layer uses instead of raw
    SQL, which the codebase forbids outside migrations). Counts are
    ``None`` when the database cannot be read, never invented zeroes.
    """
    from eduassess import __version__ as app_version

    db_ok = False
    counts = {"students": None, "classes": None, "pending_approvals": None}
    try:
        from django.db import connection

        connection.ensure_connection()
        from .models import CommentApproval, SchoolClass, Student

        counts = {
            "students": Student.objects.filter(is_active=True).count(),
            "classes": SchoolClass.objects.count(),
            "pending_approvals": CommentApproval.objects.filter(
                status=STATUS_PENDING
            ).count(),
        }
        db_ok = True
    except Exception:
        db_ok = False
        counts = {
            "students": None, "classes": None, "pending_approvals": None
        }
    return {
        "status": "ok" if db_ok else "degraded",
        "version": app_version,
        "app_version": app_version,
        "db_ok": db_ok,
        "ai_configured": ai_configured(),
        "counts": counts,
    }


# ---------------------------------------------------------------------------
# v0.8: school branding + report layout, broadsheet/analytics caching
# ---------------------------------------------------------------------------
#
# Branding/layout resolution order, mirroring school settings:
#   1. the SchoolSettings singleton row, when it exists -- blank text
#      fields fall through to the next layer, but the row's
#      primary_colour / report_layout / show_* values always apply
#      once a row exists (they have non-blank defaults, like the
#      grading weights);
#   2. Django settings dicts EDUASSESS_BRANDING (keys: name, motto,
#      address, primary_colour, logo_url) and EDUASSESS_REPORT_LAYOUT
#      (keys: layout, show_domains, show_attendance, show_remarks,
#      show_promotion, show_position, footer_text); the legacy
#      EDUASSESS_SCHOOL_NAME setting still supplies the name;
#   3. core defaults (eduassess.branding.DEFAULT_BRANDING /
#      DEFAULT_LAYOUT: #1a5276, classic, every section shown).
# Validation is the core's: values are constructed as
# eduassess.branding.SchoolBranding / ReportLayout, so hex colour,
# logo URL, layout name and text lengths follow exactly the core
# rules. Invalid configured values raise ValueError -- loud, never
# silently replaced.
#
# Caching: cached_broadsheet / cached_subject_analytics store the
# plain-dict results in Django's cache under versioned keys
# (eduassess:<kind>:v<version>:<digest>). The version is a counter in
# the cache itself; bump_cache_version() invalidates every cached
# period at once by moving to a new version (old entries expire on
# their own). It is called explicitly after score imports, score-grid
# saves, backup restores and school-settings saves, and from Score
# post_save/post_delete signals (apps.py) so admin edits invalidate
# too. With no cache backend configured (or a dummy backend) every
# call simply recomputes -- caching is an optimisation, never a
# correctness requirement. Timeout: EDUASSESS_CACHE_TIMEOUT seconds
# (default 300; 0 disables storing).

BRANDING_DB_FIELDS = (
    "school_name", "motto", "address", "primary_colour", "logo_url",
)
LAYOUT_DB_FIELDS = (
    "report_layout", "show_domains", "show_attendance", "show_remarks",
    "show_promotion", "show_position", "report_footer_text",
)
BRANDING_LAYOUT_FIELDS = BRANDING_DB_FIELDS + LAYOUT_DB_FIELDS

DEFAULT_PRIMARY_COLOUR = "#1a5276"
DEFAULT_REPORT_LAYOUT = "classic"
_LAYOUT_SHOW_FIELDS = (
    "show_domains", "show_attendance", "show_remarks",
    "show_promotion", "show_position",
)


def _core_branding():
    """The core ``eduassess.branding`` module, or ``None`` if absent."""
    try:
        from eduassess import branding

        return branding
    except ImportError:
        return None


def _make_branding(values):
    """Core SchoolBranding from a core-keyed dict (name/motto/...)."""
    module = _core_branding()
    if module is not None:
        return module.branding_from_dict(values)
    # Core branding unavailable (older core checkout): a plain
    # namespace with the same attributes, so templates/renderers that
    # only read attributes keep working. Validation is then the
    # structural fallback in branding_layout_errors.
    import types

    return types.SimpleNamespace(
        name=values.get("name", ""),
        motto=values.get("motto", ""),
        address=values.get("address", ""),
        primary_colour=values.get("primary_colour", DEFAULT_PRIMARY_COLOUR),
        logo_url=values.get("logo_url", ""),
    )


def _make_layout(values):
    """Core ReportLayout from a core-keyed dict (layout/show_*/...)."""
    module = _core_branding()
    if module is not None:
        return module.layout_from_dict(values)
    import types

    layout = values.get("layout", DEFAULT_REPORT_LAYOUT)
    return types.SimpleNamespace(
        layout=layout,
        is_compact=layout == "compact",
        show_domains=values.get("show_domains", True),
        show_attendance=values.get("show_attendance", True),
        show_remarks=values.get("show_remarks", True),
        show_promotion=values.get("show_promotion", True),
        show_position=values.get("show_position", True),
        footer_text=values.get("footer_text", ""),
    )


def branding_to_dict(branding) -> dict:
    """Plain dict (core keys) for a branding object."""
    if hasattr(branding, "to_dict"):
        return branding.to_dict()
    return {
        "name": getattr(branding, "name", ""),
        "motto": getattr(branding, "motto", ""),
        "address": getattr(branding, "address", ""),
        "primary_colour": getattr(
            branding, "primary_colour", DEFAULT_PRIMARY_COLOUR
        ),
        "logo_url": getattr(branding, "logo_url", ""),
    }


def layout_to_dict(layout) -> dict:
    """Plain dict (core keys) for a layout object."""
    if hasattr(layout, "to_dict"):
        return layout.to_dict()
    return {
        "layout": getattr(layout, "layout", DEFAULT_REPORT_LAYOUT),
        "show_domains": getattr(layout, "show_domains", True),
        "show_attendance": getattr(layout, "show_attendance", True),
        "show_remarks": getattr(layout, "show_remarks", True),
        "show_promotion": getattr(layout, "show_promotion", True),
        "show_position": getattr(layout, "show_position", True),
        "footer_text": getattr(layout, "footer_text", ""),
    }


def branding_layout_errors(values) -> dict:
    """Field -> [messages] for branding/layout values; ``{}`` if valid.

    ``values`` uses DB field names (``school_name``, ``report_layout``,
    ``report_footer_text``, ...); missing fields take defaults. Each
    field is validated by constructing the core
    ``SchoolBranding``/``ReportLayout`` with only that field changed,
    so the error lands on the field that caused it and the rules are
    exactly the core's (``#RRGGBB`` colour, http(s)/relative logo URL,
    classic/compact layout, boolean show_* flags, length caps).
    Pure: used by the model, the settings form and backup restore.
    """
    errors = {}

    def add(field, message):
        errors.setdefault(field, []).append(message)

    module = _core_branding()
    if module is None:
        # Structural fallback for a core without eduassess.branding.
        import re

        colour = values.get("primary_colour", DEFAULT_PRIMARY_COLOUR)
        if not isinstance(colour, str) or not re.match(
            r"^#[0-9a-fA-F]{6}$", colour.strip()
        ):
            add("primary_colour",
                "primary_colour must be a #RRGGBB hex colour")
        logo = values.get("logo_url", "") or ""
        if logo and not str(logo).startswith(("http://", "https://", "/")):
            add("logo_url",
                "logo_url must be an http:// or https:// URL or a "
                "relative path")
        if values.get("report_layout", DEFAULT_REPORT_LAYOUT) not in (
            "classic", "compact",
        ):
            add("report_layout", "layout must be one of ('classic', 'compact')")
        for field in _LAYOUT_SHOW_FIELDS:
            if field in values and not isinstance(values[field], bool):
                add(field, f"{field} must be a boolean")
        return errors

    branding_base = {
        "name": "", "motto": "", "address": "",
        "primary_colour": DEFAULT_PRIMARY_COLOUR, "logo_url": "",
    }
    for db_field, core_key in (
        ("school_name", "name"), ("motto", "motto"),
        ("address", "address"), ("primary_colour", "primary_colour"),
        ("logo_url", "logo_url"),
    ):
        if db_field not in values:
            continue
        candidate = dict(branding_base)
        candidate[core_key] = values[db_field]
        try:
            module.SchoolBranding(**candidate)
        except (TypeError, ValueError) as exc:
            add(db_field, str(exc))
    layout_base = {
        "layout": DEFAULT_REPORT_LAYOUT, "footer_text": "",
        **{field: True for field in _LAYOUT_SHOW_FIELDS},
    }
    for db_field, core_key in (
        ("report_layout", "layout"),
        ("report_footer_text", "footer_text"),
        *((field, field) for field in _LAYOUT_SHOW_FIELDS),
    ):
        if db_field not in values:
            continue
        candidate = dict(layout_base)
        candidate[core_key] = values[db_field]
        try:
            module.ReportLayout(**candidate)
        except (TypeError, ValueError) as exc:
            add(db_field, str(exc))
    return errors


def clean_branding_layout(values) -> dict:
    """Validated branding/layout dict (DB field names, defaults filled).

    Normalisation (stripped text, lower-cased colour/layout) is the
    core's. Raises ``ValueError`` naming the offending fields.
    """
    errors = branding_layout_errors(values)
    if errors:
        raise ValueError(
            "; ".join(
                f"{field}: {message}"
                for field, messages in errors.items()
                for message in messages
            )
        )
    branding = _make_branding({
        "name": values.get("school_name", "") or "",
        "motto": values.get("motto", "") or "",
        "address": values.get("address", "") or "",
        "primary_colour": (
            values.get("primary_colour") or DEFAULT_PRIMARY_COLOUR
        ),
        "logo_url": values.get("logo_url", "") or "",
    })
    layout = _make_layout({
        "layout": values.get("report_layout") or DEFAULT_REPORT_LAYOUT,
        "footer_text": values.get("report_footer_text", "") or "",
        **{
            field: values.get(field, True)
            for field in _LAYOUT_SHOW_FIELDS
        },
    })
    branding_dict = branding_to_dict(branding)
    layout_dict = layout_to_dict(layout)
    return {
        "school_name": branding_dict["name"],
        "motto": branding_dict["motto"],
        "address": branding_dict["address"],
        "primary_colour": branding_dict["primary_colour"],
        "logo_url": branding_dict["logo_url"],
        "report_layout": layout_dict["layout"],
        "show_domains": layout_dict["show_domains"],
        "show_attendance": layout_dict["show_attendance"],
        "show_remarks": layout_dict["show_remarks"],
        "show_promotion": layout_dict["show_promotion"],
        "show_position": layout_dict["show_position"],
        "report_footer_text": layout_dict["footer_text"],
    }


def _settings_dict(name) -> dict:
    value = _setting(name, None)
    if value is None:
        return {}
    if not isinstance(value, Mapping):
        raise ValueError(f"{name} must be a dict")
    return dict(value)


def effective_branding():
    """Effective core ``SchoolBranding``: DB row > settings > defaults.

    Blank text fields on the row fall through to the
    ``EDUASSESS_BRANDING`` dict (and ``EDUASSESS_SCHOOL_NAME`` for the
    name); a stored row's ``primary_colour`` always applies. With
    nothing configured the name is ``"School"`` and the colour the
    core default, matching pre-v0.8 rendering.
    """
    merged = {
        "name": "", "motto": "", "address": "",
        "primary_colour": DEFAULT_PRIMARY_COLOUR, "logo_url": "",
    }
    configured = _settings_dict("EDUASSESS_BRANDING")
    if "school_name" in configured and "name" not in configured:
        configured["name"] = configured["school_name"]
    for key in merged:
        value = configured.get(key)
        if value not in (None, ""):
            merged[key] = value
    if not merged["name"]:
        merged["name"] = _setting("EDUASSESS_SCHOOL_NAME", "") or ""
    row = school_settings_row()
    if row is not None:
        for db_field, core_key in (
            ("school_name", "name"), ("motto", "motto"),
            ("address", "address"), ("primary_colour", "primary_colour"),
            ("logo_url", "logo_url"),
        ):
            value = getattr(row, db_field, "")
            if value not in (None, ""):
                merged[core_key] = value
    if not merged["name"]:
        merged["name"] = "School"
    return _make_branding(merged)


def effective_layout():
    """Effective core ``ReportLayout``: DB row > settings > defaults.

    Once a SchoolSettings row exists its layout/show_* values apply
    as stored (the settings page prefills the effective values, so
    saving never silently changes the layout).
    """
    merged = {
        "layout": DEFAULT_REPORT_LAYOUT, "footer_text": "",
        **{field: True for field in _LAYOUT_SHOW_FIELDS},
    }
    configured = _settings_dict("EDUASSESS_REPORT_LAYOUT")
    if "report_layout" in configured and "layout" not in configured:
        configured["layout"] = configured["report_layout"]
    if "report_footer_text" in configured and "footer_text" not in configured:
        configured["footer_text"] = configured["report_footer_text"]
    for key in merged:
        if key in configured and configured[key] is not None:
            merged[key] = configured[key]
    row = school_settings_row()
    if row is not None:
        merged["layout"] = row.report_layout
        merged["footer_text"] = row.report_footer_text
        for field in _LAYOUT_SHOW_FIELDS:
            merged[field] = getattr(row, field)
    return _make_layout(merged)


def branding_contrast_warning(colour=None):
    """WCAG contrast warning for a colour (default: effective), or None.

    Passes through the core ``contrast_warning``: a message when white
    text on the colour misses WCAG AA 4.5:1, else ``None``. An
    invalid colour returns the validation message instead of raising,
    so the settings page can show it next to the field.
    """
    module = _core_branding()
    if module is None:
        return None
    if colour is None:
        colour = effective_branding().primary_colour
    try:
        return module.contrast_warning(colour)
    except (TypeError, ValueError) as exc:
        return str(exc)


def branding_text_colour(colour=None) -> str:
    """Readable text colour (``#ffffff``/``#000000``) on a background."""
    module = _core_branding()
    if colour is None:
        colour = effective_branding().primary_colour
    if module is None:
        return "#ffffff"
    try:
        return module.best_text_colour(colour)
    except (TypeError, ValueError):
        return "#ffffff"


# --- Broadsheet/analytics cache ---------------------------------------------

CACHE_VERSION_KEY = "eduassess:cache-version"
DEFAULT_CACHE_TIMEOUT = 300


def _django_cache():
    try:
        from django.core.cache import cache

        return cache
    except Exception:
        # No Django / settings not configured: caching is off and
        # every call recomputes.
        return None


def cache_version(cache=None) -> int:
    """Current cache version (1 when unset/unavailable)."""
    backend = cache if cache is not None else _django_cache()
    if backend is None:
        return 1
    try:
        version = backend.get(CACHE_VERSION_KEY)
        if version is None:
            backend.add(CACHE_VERSION_KEY, 1, timeout=None)
            return 1
        return int(version)
    except Exception:
        return 1


def bump_cache_version(cache=None):
    """Invalidate all cached broadsheet/analytics entries at once.

    Increments the version counter; entries under older versions are
    simply never read again and expire by timeout. Returns the new
    version, or ``None`` when no cache backend is available (nothing
    to invalidate). Never raises: a cache failure must not fail a
    score import or grid save.
    """
    backend = cache if cache is not None else _django_cache()
    if backend is None:
        return None
    try:
        return backend.incr(CACHE_VERSION_KEY)
    except ValueError:
        # Key absent (first bump, or it expired): start at 2 so any
        # entries written under the implicit version 1 are stale.
        try:
            backend.set(CACHE_VERSION_KEY, 2, timeout=None)
            return 2
        except Exception:
            return None
    except Exception:
        return None


def cache_key(kind, term, session, school_class_id=None, version=None,
              cache=None) -> str:
    """Versioned cache key for one period/cohort.

    Term/session/class are hashed, so arbitrary period labels (spaces,
    slashes) never reach the cache backend as raw key characters.
    """
    import hashlib

    digest = hashlib.sha256(
        f"{kind}\0{session}\0{term}\0{school_class_id or ''}".encode("utf-8")
    ).hexdigest()[:24]
    if version is None:
        version = cache_version(cache)
    return f"eduassess:{kind}:v{version}:{digest}"


def _cache_timeout() -> int:
    value = _setting("EDUASSESS_CACHE_TIMEOUT", DEFAULT_CACHE_TIMEOUT)
    try:
        timeout = int(value)
    except (TypeError, ValueError):
        raise ValueError("EDUASSESS_CACHE_TIMEOUT must be an integer")
    return max(timeout, 0)


def _cached_period(kind, term, session, school_class_id, builder,
                   cache=None):
    term = normalise_term(term)
    session = normalise_session(session)
    backend = cache if cache is not None else _django_cache()
    timeout = _cache_timeout()
    key = None
    if backend is not None and timeout > 0:
        key = cache_key(kind, term, session, school_class_id,
                        cache=backend)
        try:
            hit = backend.get(key)
        except Exception:
            hit = None
        if hit is not None:
            return hit
    value = builder(term, session, school_class_id)
    if key is not None:
        try:
            backend.set(key, value, timeout=timeout)
        except Exception:
            pass  # Caching must never break the page.
    return value


def cached_broadsheet(term=None, session="", school_class_id=None,
                      cache=None, user=None) -> dict:
    """Broadsheet dict for a period/cohort, cached by versioned key.

    Invalidated by :func:`bump_cache_version` on score
    save/import/grid-save/backup-restore/settings-save (see the v0.8
    header comment). ``cache`` is injectable for tests.
    """
    if teacher_scope_applies(user):
        # Never serve/store a scoped cohort in the shared cache: the
        # cache key does not know whose assignments produced it.
        return annotate_broadsheet_components(
            annotate_broadsheet_moderation(
                get_broadsheet(ranked_results(
                    term, school_class_id=school_class_id,
                    session=session, user=user,
                )),
                term, session,
            ),
            term, session,
        )
    return _cached_period(
        "broadsheet", term, session, school_class_id,
        # v1.3: annotate inside the builder so the cached copy
        # carries the moderated markers; approving/reversing a
        # moderation bumps the cache version, so markers cannot go
        # stale in the cache.
        lambda t, s, class_id: annotate_broadsheet_components(
            annotate_broadsheet_moderation(
                get_broadsheet(
                    ranked_results(t, school_class_id=class_id, session=s)
                ),
                t, s,
            ),
            t, s,
        ),
        cache=cache,
    )


def cached_subject_analytics(term=None, session="", school_class_id=None,
                             cache=None, user=None) -> dict:
    """Subject-analytics dict for a period/cohort, cached like the
    broadsheet (same invalidation)."""
    if teacher_scope_applies(user):
        return get_subject_analytics(ranked_results(
            term, school_class_id=school_class_id, session=session,
            user=user,
        ))
    return _cached_period(
        "analytics", term, session, school_class_id,
        lambda t, s, class_id: get_subject_analytics(
            ranked_results(t, school_class_id=class_id, session=s)
        ),
        cache=cache,
    )


# ---------------------------------------------------------------------------
# v1.1: teacher scope, template comments, bulk generation, verification
# ---------------------------------------------------------------------------
#
# Teacher scope (opt-in): with ``EDUASSESS_ENFORCE_TEACHER_SCOPE``
# unset/False (the default) every helper below allows everything and
# behaviour is exactly the pre-v1.1 behaviour. With it on, a
# non-exempt staff user only sees/acts on classes they are assigned
# to (``TeacherAssignment`` rows, managed in the admin); a subject
# assignment additionally limits score-grid entry and imports to that
# subject, while a whole-class assignment (subject blank) covers all
# subjects. Superusers and approver-group members are exempt.
# API-key-only requests are unaffected: they carry no staff user, so
# the views pass ``user=None`` for them and these helpers allow --
# a key's read/generate scope remains its only limit, as before.
# Hosts that need per-key class scoping should not issue keys while
# enforcement is on, or must gate at their own layer.
#
# Template comments are deterministic, provider-labelled
# ``"template"``, never counted as AI calls, and pending until a
# teacher approves them -- the same gate as AI suggestions.
#
# Verification codes are derived by the core
# (``eduassess.verification``) from the result and a secret: the
# ``EDUASSESS_VERIFICATION_SECRET`` setting when set, else Django's
# ``SECRET_KEY``. The code is printed on report cards; staff verify a
# presented code match/no-match only. Codes are never stored or
# written to the audit log.

COMMENT_SOURCE_AI = "ai"
COMMENT_SOURCE_TEMPLATE = "template"
COMMENT_SOURCES = (COMMENT_SOURCE_AI, COMMENT_SOURCE_TEMPLATE)


def teacher_scope_enabled() -> bool:
    """Setting ``EDUASSESS_ENFORCE_TEACHER_SCOPE`` (default False)."""
    return bool(_setting("EDUASSESS_ENFORCE_TEACHER_SCOPE", False))


def user_is_scope_exempt(user) -> bool:
    """Superusers and approver-group members are never scope-limited."""
    if user is None or not getattr(user, "is_authenticated", False):
        return False
    return bool(getattr(user, "is_superuser", False)) or is_approver(user)


def teacher_scope_applies(user) -> bool:
    """True when enforcement is on and ``user`` is a limited staff user.

    ``None`` and string actors (system jobs, API-key labels) never
    have scope applied; neither do exempt users. With enforcement
    off this is always False.
    """
    if not teacher_scope_enabled():
        return False
    if user is None or isinstance(user, str):
        return False
    if not getattr(user, "is_authenticated", False):
        return False
    if not getattr(user, "pk", None):
        return False
    return not user_is_scope_exempt(user)


def assigned_class_ids(user) -> set:
    """Class pks the user is assigned to (any subject or whole class)."""
    if user is None or isinstance(user, str) or not getattr(user, "pk", None):
        return set()
    from .models import TeacherAssignment

    return set(
        TeacherAssignment.objects.filter(user_id=user.pk)
        .values_list("school_class_id", flat=True)
    )


def can_access_class(user, class_id) -> bool:
    """True if the user may access the class (or scope does not apply)."""
    if not teacher_scope_applies(user):
        return True
    if class_id is None:
        return False
    try:
        class_id = int(class_id)
    except (TypeError, ValueError):
        return False
    return class_id in assigned_class_ids(user)


def can_access_student(user, student) -> bool:
    """True if the user may access the student (object or pk)."""
    if not teacher_scope_applies(user):
        return True
    class_id = getattr(student, "school_class_id", None)
    if class_id is None and isinstance(student, int):
        from .models import Student

        class_id = (
            Student.objects.filter(pk=student)
            .values_list("school_class_id", flat=True)
            .first()
        )
    return can_access_class(user, class_id)


def can_access_subject(user, class_id, subject=None) -> bool:
    """True if the user may work on ``subject`` in the class.

    ``subject`` may be a Subject row, a subject pk, a subject name,
    or ``None`` (class-level access). A whole-class assignment
    covers every subject; a subject assignment covers only itself.
    """
    if not teacher_scope_applies(user):
        return True
    if class_id is None:
        return False
    from .models import TeacherAssignment

    assignments = TeacherAssignment.objects.filter(
        user_id=user.pk, school_class_id=class_id
    )
    if subject is None:
        return assignments.exists()
    if assignments.filter(subject__isnull=True).exists():
        return True
    subject_id = getattr(subject, "pk", None)
    if subject_id is not None:
        return assignments.filter(subject_id=subject_id).exists()
    if isinstance(subject, int) or (
        isinstance(subject, str) and subject.isdigit()
    ):
        return assignments.filter(subject_id=int(subject)).exists()
    return assignments.filter(subject__name=str(subject)).exists()


def scoped_students_qs(user, queryset=None):
    """Student queryset limited to assigned classes when scope applies."""
    from .models import Student

    qs = Student.objects.all() if queryset is None else queryset
    if teacher_scope_applies(user):
        qs = qs.filter(school_class_id__in=assigned_class_ids(user))
    return qs


def scoped_classes_qs(user, queryset=None):
    """SchoolClass queryset limited to assigned classes when scoped."""
    from .models import SchoolClass

    qs = SchoolClass.objects.all() if queryset is None else queryset
    if teacher_scope_applies(user):
        qs = qs.filter(pk__in=assigned_class_ids(user))
    return qs


def validate_import_scope(core_students, actor, term=None, session=""):
    """Raise ValueError if an import touches unassigned class/subject.

    Called by :func:`import_core_students` before any write, so a
    rejected import imports nothing. No-op unless enforcement is on
    and ``actor`` is a non-exempt staff user. A row naming a class
    that does not exist yet is unassigned by definition (scoped
    teachers cannot create classes by importing), as is a row with
    no class, a row for a subject the teacher is not assigned to in
    that class, and a row that would move an existing student out
    of a class the teacher cannot access.
    """
    if not teacher_scope_applies(actor):
        return
    from .models import SchoolClass, Student

    fallback_term = normalise_term(term)
    fallback_session = normalise_session(session)
    errors = []
    for core_student in core_students:
        session_label = normalise_session(
            getattr(core_student, "session", "") or fallback_session
        )
        class_name = (core_student.class_name or "").strip()
        school_class = None
        if class_name:
            school_class = SchoolClass.objects.filter(
                name=class_name, academic_year=session_label
            ).first()
        if school_class is None or not can_access_class(
            actor, school_class.pk if school_class else None
        ):
            errors.append(
                f"student {core_student.student_id}: class "
                f"{class_name or '(none)'!r} is not assigned to you"
            )
            continue
        existing = Student.objects.filter(
            student_id=core_student.student_id
        ).first()
        if (
            existing is not None
            and existing.school_class_id is not None
            and existing.school_class_id != school_class.pk
            and not can_access_class(actor, existing.school_class_id)
        ):
            errors.append(
                f"student {core_student.student_id}: already in a "
                "class that is not assigned to you"
            )
            continue
        for score in core_student.scores:
            if not can_access_subject(actor, school_class.pk, score.subject):
                errors.append(
                    f"student {core_student.student_id}: subject "
                    f"{score.subject!r} in class {class_name!r} is "
                    "not assigned to you"
                )
    if errors:
        shown = "; ".join(errors[:10])
        extra = (
            f" (and {len(errors) - 10} more)" if len(errors) > 10 else ""
        )
        raise ValueError(
            "Import rejected by teacher scope -- nothing was "
            f"imported. {shown}{extra}. Ask an approver to assign "
            "the class/subject or to run the import."
        )


# --- Template comments -------------------------------------------------------

def comment_templates_from_settings():
    """Core ``CommentTemplates`` from ``EDUASSESS_COMMENT_TEMPLATES``.

    The setting is a dict with any of ``excellent`` / ``good`` /
    ``developing`` / ``needs_support`` template strings; missing
    bands keep the core defaults. Unknown keys, non-string/empty
    values, or templates the core rejects raise ``ValueError`` with
    a clear message -- misconfiguration is loud, never silently
    ignored. Unset setting returns the core defaults.
    """
    from eduassess.comment_templates import (
        DEFAULT_COMMENT_TEMPLATES, CommentTemplates,
    )

    configured = _setting("EDUASSESS_COMMENT_TEMPLATES", None)
    if configured is None:
        return DEFAULT_COMMENT_TEMPLATES
    if not isinstance(configured, Mapping):
        raise ValueError(
            "EDUASSESS_COMMENT_TEMPLATES must be a dict with keys "
            "excellent/good/developing/needs_support"
        )
    allowed = ("excellent", "good", "developing", "needs_support")
    unknown = sorted(set(configured) - set(allowed))
    if unknown:
        raise ValueError(
            "EDUASSESS_COMMENT_TEMPLATES has unknown key(s) "
            f"{unknown}; allowed keys are {list(allowed)}"
        )
    values = {}
    for key in allowed:
        if key in configured:
            value = configured[key]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(
                    f"EDUASSESS_COMMENT_TEMPLATES[{key!r}] must be a "
                    "non-empty template string"
                )
            values[key] = value
        else:
            values[key] = getattr(DEFAULT_COMMENT_TEMPLATES, key)
    try:
        return CommentTemplates(**values)
    except Exception as exc:
        raise ValueError(
            f"EDUASSESS_COMMENT_TEMPLATES is invalid: {exc}"
        ) from exc


def create_template_comment_suggestion(db_student, term=None, session="",
                                       actor=None, templates=None,
                                       config=None, style=None,
                                       language=None):
    """Create a pending template comment suggestion (no AI call).

    Provider is recorded as ``"template"`` with the core template
    version as ``prompt_version`` and no usage. Works when no AI
    provider is configured. Never auto-approved: a teacher must
    still approve/edit/reject it before it can print.
    """
    from eduassess.comment_templates import (
        TEMPLATE_PROVIDER, generate_template_comment,
    )

    from .models import CommentApproval

    term = normalise_term(term)
    session = normalise_session(session)
    if templates is None:
        templates = comment_templates_from_settings()
    style, language = ai_comment_options(style, language)
    result = result_for_student(db_student, term, config, session=session)
    generated = generate_template_comment(result, templates=templates)
    text = (generated.comment or "").strip()
    if not text:
        raise ValueError("template comment generation produced no text")
    # Carry strengths/next steps when the core returns them separately
    # and they are not already part of the comment text.
    for label, value in (
        ("Strengths", getattr(generated, "strengths", "")),
        ("Next steps", getattr(generated, "next_steps", "")),
    ):
        value = (value or "").strip() if isinstance(value, str) else ""
        if value and value not in text:
            text = f"{text}\n{label}: {value}"
    approval = CommentApproval.objects.create(
        student=db_student,
        term=term,
        session=session,
        suggestion_text=text,
        status=CommentApproval.Status.PENDING,
        provider=getattr(generated, "provider", None) or TEMPLATE_PROVIDER,
        prompt_version=getattr(generated, "template_version", "") or "",
        style=style,
        language=language,
        generated_by=actor if getattr(actor, "pk", None) else None,
    )
    _write_audit(
        "comment_suggested",
        actor=actor,
        student=db_student,
        comment_approval=approval,
        detail=(
            "Template-generated comment (not AI). "
            f"Template: {approval.prompt_version}. "
            f"Band: {getattr(generated, 'band', '')}. "
            f"Style: {style}. Language: {language}. "
            "Awaiting teacher decision."
        ),
    )
    return approval


# --- Bulk comment generation -------------------------------------------------

def bulk_generate_comments(school_class_id, term, session="", actor=None,
                           provider=None, source=COMMENT_SOURCE_AI,
                           dry_run=False, style=None, language=None) -> dict:
    """Generate pending suggestions for a whole class, idempotently.

    Eligible students are active, in the class, have scores in the
    period, and have no pending/approved/edited comment for the
    period (a rejected comment does not block regeneration).
    Everyone else is reported in ``skipped`` with a reason, so
    re-running generates nothing twice. ``source="ai"`` reuses
    :func:`create_comment_suggestion` per student (monthly cap
    respected; mock exempt as there) and records per-student
    failures without stopping the batch -- except a hit monthly
    cap, which stops the batch with the remaining eligible students
    recorded as failed with the cap code. ``source="template"``
    needs no AI provider. ``dry_run=True`` writes nothing (no
    approvals, no audit) and reports ``would_generate``.

    Nothing is ever auto-approved. When ``actor`` is a staff user
    and teacher-scope enforcement is on, an unassigned class raises
    ``PermissionError``. Returns a JSON-ready report dict.
    """
    from .models import CommentApproval, SchoolClass, Student

    source = (source or COMMENT_SOURCE_AI).strip().lower()
    if source not in COMMENT_SOURCES:
        raise ValueError(
            f"source must be one of {list(COMMENT_SOURCES)}, got {source!r}"
        )
    term = normalise_term(term)
    session = normalise_session(session)
    school_class = SchoolClass.objects.filter(pk=school_class_id).first()
    if school_class is None:
        raise ValueError(f"school class {school_class_id!r} not found")
    if teacher_scope_applies(actor) and not can_access_class(
        actor, school_class.pk
    ):
        raise PermissionError(
            "teacher scope: this class is not assigned to you"
        )

    students = list(
        Student.objects.filter(school_class=school_class)
        .order_by("full_name", "student_id")
    )
    with_scores = set(
        Student.objects.filter(
            school_class=school_class,
            scores__term=term, scores__session=session,
        ).values_list("pk", flat=True)
    )
    blocking = {}
    for approval in CommentApproval.objects.filter(
        student__in=students, term=term, session=session,
        status__in=(
            CommentApproval.Status.PENDING,
            CommentApproval.Status.APPROVED,
            CommentApproval.Status.EDITED,
        ),
    ).order_by("-created_at", "-id"):
        blocking.setdefault(approval.student_id, approval.status)

    eligible = []
    skipped = []
    for student in students:
        if not student.is_active:
            skipped.append({
                "student_id": student.student_id,
                "reason": "inactive student",
            })
        elif student.pk not in with_scores:
            skipped.append({
                "student_id": student.student_id,
                "reason": "no scores for this period",
            })
        elif student.pk in blocking:
            skipped.append({
                "student_id": student.student_id,
                "reason": (
                    f"existing {blocking[student.pk]} comment "
                    "for this period"
                ),
            })
        else:
            eligible.append(student)

    generated = []
    failed = []
    if not dry_run:
        cap_error = None
        for student in eligible:
            if cap_error is not None:
                failed.append({
                    "student_id": student.student_id,
                    "error": str(cap_error),
                    "code": getattr(cap_error, "code", "monthly_cap_exceeded"),
                })
                continue
            try:
                if source == COMMENT_SOURCE_TEMPLATE:
                    create_template_comment_suggestion(
                        student, term=term, session=session, actor=actor,
                        style=style, language=language,
                    )
                else:
                    create_comment_suggestion(
                        student, term=term, actor=actor,
                        provider=provider, session=session,
                        style=style, language=language,
                    )
            except AIError as exc:
                failed.append({
                    "student_id": student.student_id,
                    "error": str(exc),
                    "code": getattr(exc, "code", "ai_error"),
                })
                if getattr(exc, "code", "") == "monthly_cap_exceeded":
                    cap_error = exc
            except ValueError as exc:
                failed.append({
                    "student_id": student.student_id,
                    "error": str(exc),
                })
            else:
                generated.append(student.student_id)
        _write_audit(
            "bulk_comments_generated",
            actor=actor,
            detail=(
                f"Bulk {source} comment generation for class "
                f"{school_class} ({session} {term}): "
                f"{len(generated)} generated (pending teacher "
                f"approval), {len(skipped)} skipped, "
                f"{len(failed)} failed. Nothing auto-approved."
            ),
        )

    would_generate = (
        [s.student_id for s in eligible] if dry_run else []
    )
    return {
        "class_id": school_class.pk,
        "class_name": str(school_class),
        "term": term,
        "session": session,
        "source": source,
        "dry_run": bool(dry_run),
        "eligible": len(eligible),
        "eligible_student_ids": [s.student_id for s in eligible],
        "generated": generated,
        "would_generate": would_generate,
        "skipped": skipped,
        "failed": failed,
        "counts": {
            "eligible": len(eligible),
            "generated": len(generated),
            "would_generate": len(would_generate),
            "skipped": len(skipped),
            "failed": len(failed),
        },
    }


# --- Report verification codes ----------------------------------------------

def verification_secret():
    """Secret for verification codes (setting, else ``SECRET_KEY``)."""
    secret = _setting("EDUASSESS_VERIFICATION_SECRET", None)
    if secret:
        return secret
    return _setting("SECRET_KEY", None)


def report_verification_code(result, term=None, session=""):
    """Printed verification code for a core result (secret-derived)."""
    from eduassess.verification import verification_code_for_result

    return verification_code_for_result(
        result,
        term=normalise_term(term) if term else None,
        session=normalise_session(session) or None,
        secret=verification_secret(),
    )


def audit_verification_attempt(actor, student, term, session, match):
    """Audit a verify attempt; the code value is never recorded."""
    _write_audit(
        "report_verification",
        actor=actor,
        student=student,
        detail=(
            f"Verification code check for {normalise_session(session)} "
            f"{normalise_term(term)}: "
            f"{'match' if match else 'no match'}."
        ),
    )


def verify_report_code_for_student(db_student, code, term=None,
                                   session="", actor=None) -> bool:
    """True when ``code`` matches the student's report for the period.

    Match/no-match only; the attempt is audited without the code.
    """
    from eduassess.verification import verify_report_code

    term = normalise_term(term)
    session = normalise_session(session)
    result = result_for_student(db_student, term, session=session)
    match = bool(verify_report_code(
        result, code or "",
        term=term,
        session=session or None,
        secret=verification_secret(),
    ))
    audit_verification_attempt(actor, db_student, term, session, match)
    return match
