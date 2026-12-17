"""v1.3: score moderation (propose / approve / reject / reverse).

Service functions plus the staff/API views for them. The coordinator
wires these views in ``urls.py`` (``moderation``, ``api_moderations``,
``api_moderation_decide``); this module imports the shared view
decorators/helpers from ``.views`` -- ``views`` does not import this
module, so there is no cycle as long as it stays that way (wire the
URLs from here, not by re-exporting through ``views``).

Rules that matter:

* A proposal targets an existing ``Score`` row and carries a
  mandatory reason. The original CA/exam marks (and maximums) are
  copied onto the ``ModerationRecord`` at proposal time and kept
  forever; approving writes the proposed marks onto the ``Score``,
  reversing an approved record restores the originals. Results,
  broadsheets and the API mark approved-moderated subjects with an
  additive ``moderated`` flag / ``*`` (see
  ``services.moderated_subject_map``).
* Stale proposals cannot clobber newer marks: approving requires
  the score to still hold the record's original marks, and
  reversing requires it to still hold the record's proposed marks.
  A second pending proposal for the same score is refused -- decide
  or reject the first one.
* Approver gate + separation of duties mirror comment decisions
  (``services.can_decide_moderation``): staff by default, approver
  group only with ``EDUASSESS_REQUIRE_APPROVER_GROUP``, and with
  ``EDUASSESS_SEPARATION_OF_DUTIES`` the proposer cannot decide
  (approve/reject/reverse) their own proposal.
* Teacher scope (v1.1, opt-in): proposing checks
  ``can_access_subject`` for the student's class, so a subject
  assignment covers only that subject; listing is limited to
  assigned classes. ``None``/string actors (system jobs) are
  unaffected, matching the rest of the layer. The API write
  endpoints are staff-session only -- no API-key scope is a general
  write scope.
* Every transition writes an audit entry
  (``moderation_proposed``/``_approved``/``_rejected``/``_reversed``)
  and approving/reversing bumps the broadsheet/analytics cache
  version, because scores changed.
"""
from __future__ import annotations

import math

from django.contrib import messages
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import services
from .models import ModerationRecord, Score, Student, Subject
from .views import (
    _api_params, _forbidden_html, _forbidden_json, _scope_user,
    _session_staff_or_403, _session_from, _term_from,
    api_auth_required, api_staff_required, staff_required,
)

__all__ = [
    "propose_moderation", "decide_moderation", "reverse_moderation",
    "moderation_record_dict", "moderation_page", "api_moderations",
    "api_moderation_decide",
]

_SCOPE_MESSAGE = (
    "Teacher scope: this class/student is not assigned to you. "
    "Ask an approver to assign it if you need access."
)

DECISION_ACTIONS = ("approve", "reject", "reverse")


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _resolve_student(student):
    """Student row from a row, pk, or exact ``student_id`` string."""
    if isinstance(student, Student):
        return student
    row = None
    if str(student).strip().isdigit():
        row = Student.objects.filter(pk=int(str(student).strip())).first()
    if row is None:
        row = Student.objects.filter(student_id=str(student).strip()).first()
    if row is None:
        raise ValueError(f"unknown student: {student!r}")
    return row


def _resolve_subject(subject):
    """Subject row from a row, pk, or exact subject name."""
    if isinstance(subject, Subject):
        return subject
    row = None
    if str(subject).strip().isdigit():
        row = Subject.objects.filter(pk=int(str(subject).strip())).first()
    if row is None:
        row = Subject.objects.filter(name=str(subject).strip()).first()
    if row is None:
        raise ValueError(f"unknown subject: {subject!r}")
    return row


def _resolve_record(record):
    """Fresh record row from a row or pk (never a stale in-memory copy)."""
    pk = record.pk if isinstance(record, ModerationRecord) else record
    row = ModerationRecord.objects.select_related(
        "student", "subject", "score", "proposer",
    ).filter(pk=pk).first() if str(pk).strip().isdigit() else None
    if row is None:
        raise ValueError(f"unknown moderation record: {record!r}")
    return row


def _actor_fk(actor):
    return actor if getattr(actor, "pk", None) else None


def _mark(value, label, maximum):
    """A finite proposed mark within ``0..maximum``, or ValueError."""
    if isinstance(value, bool) or value is None or value == "":
        raise ValueError(f"{label} is required")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number") from None
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    if not 0 <= number <= maximum:
        raise ValueError(f"{label} must be between 0 and {maximum:g}")
    return number


def _same_marks(score, ca_score, exam_score):
    return (
        score is not None
        and math.isclose(score.ca_score, ca_score, abs_tol=1e-9)
        and math.isclose(score.exam_score, exam_score, abs_tol=1e-9)
    )


def _detail(record, verb):
    period = f"{record.session} {record.term}".strip()
    return (
        f"{verb} moderation for {record.student.student_id} "
        f"{record.subject.name} ({period}): CA "
        f"{record.original_ca_score:g}->{record.proposed_ca_score:g}, "
        f"exam {record.original_exam_score:g}->"
        f"{record.proposed_exam_score:g}. Reason: {record.reason}"
    )


def moderation_record_dict(record) -> dict:
    """JSON-ready dict for one moderation record."""
    return {
        "id": record.pk,
        "student_pk": record.student_id,
        "student_id": record.student.student_id,
        "name": record.student.full_name,
        "class_id": record.student.school_class_id,
        "subject_id": record.subject_id,
        "subject": record.subject.name,
        "term": record.term,
        "session": record.session,
        "original_ca_score": record.original_ca_score,
        "original_exam_score": record.original_exam_score,
        "original_ca_max": record.original_ca_max,
        "original_exam_max": record.original_exam_max,
        "proposed_ca_score": record.proposed_ca_score,
        "proposed_exam_score": record.proposed_exam_score,
        "ca_delta": record.ca_delta,
        "exam_delta": record.exam_delta,
        "reason": record.reason,
        "status": record.status,
        "proposer": record.proposer_label or services._actor_label(
            record.proposer),
        "approver": record.approver_label or services._actor_label(
            record.approver),
        "decision_note": record.decision_note,
        "created_at": services._iso_or_none(record.created_at),
        "decided_at": services._iso_or_none(record.decided_at),
        "reversed_at": services._iso_or_none(record.reversed_at),
    }


# ---------------------------------------------------------------------------
# Service functions
# ---------------------------------------------------------------------------

def propose_moderation(student, subject, term, session,
                       proposed_ca_score, proposed_exam_score, reason,
                       actor=None):
    """Propose new CA/exam marks for an existing score. Returns record.

    ``student``/``subject`` may be rows, pks, or the school's
    ``student_id`` / subject name. The score must already exist --
    moderation corrects recorded marks, it does not create them
    (use the score grid/import for new marks). Raises
    ``PermissionError`` under teacher-scope enforcement when the
    actor is not assigned to the student's class/subject, and
    ``ValueError`` for a missing reason, out-of-range or unchanged
    marks, an unknown score, or a second pending proposal.
    """
    student = _resolve_student(student)
    subject = _resolve_subject(subject)
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    if not services.can_access_subject(
        actor, student.school_class_id, subject
    ):
        raise PermissionError(_SCOPE_MESSAGE)
    reason = (reason or "").strip() if isinstance(reason, str) else ""
    if not reason:
        raise ValueError(
            "a moderation reason is mandatory: say why the recorded "
            "marks should change"
        )
    score = Score.objects.filter(
        student=student, subject=subject, term=term, session=session,
    ).first()
    if score is None:
        raise ValueError(
            f"no recorded score for {student.student_id} in "
            f"{subject.name} for {session} {term}; enter the marks "
            "first, then moderate them"
        )
    proposed_ca = _mark(proposed_ca_score, "proposed CA score", score.ca_max)
    proposed_exam = _mark(
        proposed_exam_score, "proposed exam score", score.exam_max)
    if _same_marks(score, proposed_ca, proposed_exam):
        raise ValueError(
            "the proposed marks are identical to the recorded marks; "
            "there is nothing to moderate"
        )
    pending = ModerationRecord.objects.filter(
        student=student, subject=subject, term=term, session=session,
        status=ModerationRecord.Status.PROPOSED,
    ).first()
    if pending is not None:
        raise ValueError(
            f"moderation #{pending.pk} for this score is already "
            "awaiting a decision; approve or reject it before "
            "proposing another change"
        )
    with transaction.atomic():
        record = ModerationRecord.objects.create(
            student=student,
            subject=subject,
            score=score,
            term=term,
            session=session,
            original_ca_score=score.ca_score,
            original_exam_score=score.exam_score,
            original_ca_max=score.ca_max,
            original_exam_max=score.exam_max,
            proposed_ca_score=proposed_ca,
            proposed_exam_score=proposed_exam,
            reason=reason,
            proposer=_actor_fk(actor),
            proposer_label=services._actor_label(actor),
            status=ModerationRecord.Status.PROPOSED,
        )
        services._write_audit(
            "moderation_proposed", actor=actor, student=student,
            detail=_detail(record, "Proposed"),
        )
    return record


def _check_decider(record, actor):
    refusal = services.can_decide_moderation(actor, record.proposer_id)
    if refusal is not None:
        raise PermissionError(refusal)
    if not services.can_access_student(actor, record.student):
        raise PermissionError(_SCOPE_MESSAGE)


def decide_moderation(record, action, actor=None, note=""):
    """Approve or reject a proposed moderation. Returns the record.

    Approving writes the proposed marks onto the ``Score`` (the
    originals stay on the record); rejecting leaves the score
    untouched. Only ``proposed`` records can be decided, and
    approving a stale proposal -- one whose original marks no
    longer match the score -- is refused rather than clobbering
    newer marks.
    """
    if action not in ("approve", "reject"):
        raise ValueError(
            f"unknown moderation action {action!r} "
            "(expected 'approve' or 'reject')"
        )
    record = _resolve_record(record)
    _check_decider(record, actor)
    if record.status != ModerationRecord.Status.PROPOSED:
        raise ValueError(
            f"moderation #{record.pk} is already {record.status}; "
            "only a proposed moderation can be decided"
        )
    note = (note or "").strip() if isinstance(note, str) else ""
    with transaction.atomic():
        # Re-read under the transaction so a concurrent decision or
        # score edit is seen before anything is written.
        record = ModerationRecord.objects.select_for_update().get(
            pk=record.pk)
        if record.status != ModerationRecord.Status.PROPOSED:
            raise ValueError(
                f"moderation #{record.pk} is already {record.status}; "
                "only a proposed moderation can be decided"
            )
        if action == "approve":
            score = Score.objects.select_for_update().filter(
                student_id=record.student_id,
                subject_id=record.subject_id,
                term=record.term, session=record.session,
            ).first()
            if score is None:
                raise ValueError(
                    "the score this moderation targets no longer "
                    "exists; reject the proposal instead"
                )
            if not _same_marks(
                score, record.original_ca_score,
                record.original_exam_score,
            ):
                raise ValueError(
                    "this proposal is stale: the recorded marks have "
                    "changed since it was proposed, so approving it "
                    "would overwrite newer marks. Reject it and "
                    "propose against the current marks."
                )
            score.ca_score = record.proposed_ca_score
            score.exam_score = record.proposed_exam_score
            score.save(update_fields=["ca_score", "exam_score",
                                      "updated_at"])
            record.score = score
            record.status = ModerationRecord.Status.APPROVED
        else:
            record.status = ModerationRecord.Status.REJECTED
        record.approver = _actor_fk(actor)
        record.approver_label = services._actor_label(actor)
        record.decision_note = note
        record.decided_at = timezone.now()
        record.save()
        services._write_audit(
            f"moderation_{record.status}", actor=actor,
            student=record.student,
            detail=_detail(
                record,
                "Approved" if action == "approve" else "Rejected",
            ) + (f" Note: {note}" if note else ""),
        )
    if action == "approve":
        services.bump_cache_version()
    return record


def reverse_moderation(record, actor=None, note=""):
    """Reverse an approved moderation, restoring the original marks.

    Same approver/separation gate as deciding. Refused when the
    score no longer holds this record's proposed marks (a later
    change superseded it), so a reversal never clobbers newer marks.
    """
    record = _resolve_record(record)
    _check_decider(record, actor)
    if record.status != ModerationRecord.Status.APPROVED:
        raise ValueError(
            f"moderation #{record.pk} is {record.status}; only an "
            "approved moderation can be reversed"
        )
    note = (note or "").strip() if isinstance(note, str) else ""
    with transaction.atomic():
        record = ModerationRecord.objects.select_for_update().get(
            pk=record.pk)
        if record.status != ModerationRecord.Status.APPROVED:
            raise ValueError(
                f"moderation #{record.pk} is {record.status}; only "
                "an approved moderation can be reversed"
            )
        score = Score.objects.select_for_update().filter(
            student_id=record.student_id,
            subject_id=record.subject_id,
            term=record.term, session=record.session,
        ).first()
        if score is None:
            raise ValueError(
                "the score this moderation applied to no longer "
                "exists, so there is nothing to restore"
            )
        if not _same_marks(
            score, record.proposed_ca_score, record.proposed_exam_score,
        ):
            raise ValueError(
                "this moderation has been superseded: the recorded "
                "marks no longer match its proposed marks, so "
                "reversing it would overwrite newer marks"
            )
        score.ca_score = record.original_ca_score
        score.exam_score = record.original_exam_score
        score.save(update_fields=["ca_score", "exam_score", "updated_at"])
        record.score = score
        record.status = ModerationRecord.Status.REVERSED
        record.reversed_by = _actor_fk(actor)
        record.reversed_by_label = services._actor_label(actor)
        record.reversed_at = timezone.now()
        if note:
            record.decision_note = note
        record.save()
        services._write_audit(
            "moderation_reversed", actor=actor, student=record.student,
            detail=_detail(record, "Reversed (original marks restored)")
            + (f" Note: {note}" if note else ""),
        )
    services.bump_cache_version()
    return record


# ---------------------------------------------------------------------------
# Staff page
# ---------------------------------------------------------------------------

def _scoped_records(request, term, session, status=""):
    records = ModerationRecord.objects.filter(
        term=term, session=session,
    ).select_related("student", "student__school_class", "subject")
    if status in ModerationRecord.Status.values:
        records = records.filter(status=status)
    scope_user = _scope_user(request)
    if services.teacher_scope_applies(scope_user):
        records = records.filter(
            student__school_class_id__in=services.assigned_class_ids(
                scope_user)
        )
    return records


@staff_required
def moderation_page(request):
    """Score moderation queue + proposal form.

    GET lists records for the term/session (teacher-scoped when
    enforcement is on). POST actions: ``propose`` (student_pk +
    subject_id + proposed marks + mandatory reason),
    ``approve``/``reject``/``reverse`` (record_id + optional note).
    """
    scope_user = _scope_user(request)
    if request.method == "POST":
        term = _term_from(request, "POST")
        session = _session_from(request, "POST")
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "propose":
                record = propose_moderation(
                    request.POST.get("student_pk", ""),
                    request.POST.get("subject_id", ""),
                    term, session,
                    request.POST.get("proposed_ca_score", ""),
                    request.POST.get("proposed_exam_score", ""),
                    request.POST.get("reason", ""),
                    actor=request.user,
                )
                messages.success(
                    request,
                    f"Moderation #{record.pk} proposed for "
                    f"{record.student.full_name} "
                    f"({record.subject.name}); it now awaits an "
                    "approver's decision.",
                )
            elif action in DECISION_ACTIONS:
                record_id = (request.POST.get("record_id") or "").strip()
                if not record_id.isdigit():
                    raise ValueError("choose a moderation record")
                record = get_object_or_404(
                    ModerationRecord.objects.select_related(
                        "student", "subject"),
                    pk=int(record_id),
                )
                note = request.POST.get("note", "")
                if action == "reverse":
                    record = reverse_moderation(
                        record, actor=request.user, note=note)
                    messages.success(
                        request,
                        f"Moderation #{record.pk} reversed; the "
                        "original marks are restored.",
                    )
                else:
                    record = decide_moderation(
                        record, action, actor=request.user, note=note)
                    messages.success(
                        request,
                        f"Moderation #{record.pk} {record.status}.",
                    )
            else:
                messages.error(request, "Unknown moderation action.")
        except PermissionError as exc:
            # Scope refusals get the standard 403 page; approver /
            # separation refusals are explained in place.
            if str(exc) == _SCOPE_MESSAGE:
                return _forbidden_html()
            messages.error(request, str(exc))
        except ValueError as exc:
            messages.error(request, str(exc))
    else:
        term, session = _term_from(request), _session_from(request)
    status = (request.GET.get("status") or "").strip()
    students = services.scoped_students_qs(scope_user).filter(
        is_active=True).order_by("full_name", "student_id")
    return render(
        request,
        "eduassess_django/moderation.html",
        {
            "term": term,
            "session": session,
            "status": status,
            "statuses": ModerationRecord.Status.choices,
            "records": _scoped_records(request, term, session, status),
            "students": students,
            "subjects": Subject.objects.all(),
            "separation_of_duties":
                services.separation_of_duties_enabled(),
            "require_approver": services.require_approver_group(),
        },
    )


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------

@api_staff_required
@api_auth_required("read")
def api_moderations(request):
    """GET/POST api/moderations/ -- list / propose.

    GET (staff session or read/generate API key): records for
    ``term``/``session``, optionally filtered by ``status`` or
    ``class_id``; teacher-scope applies to staff sessions. POST
    (staff session only): propose with ``student_pk`` (or
    ``student_id``), ``subject_id`` (or ``subject`` name),
    ``proposed_ca_score``, ``proposed_exam_score`` and a mandatory
    ``reason``.
    """
    if request.method == "POST":
        failure = _session_staff_or_403(request)
        if failure is not None:
            return failure
        params = _api_params(request)
        try:
            record = propose_moderation(
                params.get("student_pk") or params.get("student_id", ""),
                params.get("subject_id") or params.get("subject", ""),
                params.get("term"), params.get("session", ""),
                params.get("proposed_ca_score", ""),
                params.get("proposed_exam_score", ""),
                params.get("reason", ""),
                actor=request.user,
            )
        except PermissionError as exc:
            if str(exc) == _SCOPE_MESSAGE:
                return _forbidden_json()
            return JsonResponse({"error": str(exc)}, status=403)
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        record = ModerationRecord.objects.select_related(
            "student", "subject").get(pk=record.pk)
        return JsonResponse(
            {"moderation": moderation_record_dict(record)}, status=201)

    term, session = _term_from(request), _session_from(request)
    status = (request.GET.get("status") or "").strip()
    if status and status not in ModerationRecord.Status.values:
        return JsonResponse(
            {"error": f"unknown status {status!r}"}, status=400)
    records = _scoped_records(request, term, session, status)
    raw_class = (request.GET.get("class_id") or "").strip()
    if raw_class.isdigit():
        if not services.can_access_class(
            _scope_user(request), int(raw_class)
        ):
            return _forbidden_json()
        records = records.filter(
            student__school_class_id=int(raw_class))
    rows = [moderation_record_dict(row) for row in records]
    return JsonResponse({
        "term": term,
        "session": session,
        "count": len(rows),
        "moderations": rows,
    })


@api_staff_required
@require_POST
def api_moderation_decide(request, record_id):
    """POST api/moderations/<id>/decide/ -- approve/reject/reverse.

    Staff session only (no API-key scope is a write scope), with
    ``action`` in approve/reject/reverse and an optional ``note``.
    """
    failure = _session_staff_or_403(request)
    if failure is not None:
        return failure
    record = ModerationRecord.objects.select_related(
        "student", "subject").filter(pk=record_id).first()
    if record is None:
        return JsonResponse(
            {"error": "moderation record not found"}, status=404)
    params = _api_params(request)
    action = str(params.get("action") or "").strip()
    if action not in DECISION_ACTIONS:
        return JsonResponse(
            {"error": "action must be approve, reject or reverse"},
            status=400,
        )
    try:
        if action == "reverse":
            record = reverse_moderation(
                record, actor=request.user, note=params.get("note", ""))
        else:
            record = decide_moderation(
                record, action, actor=request.user,
                note=params.get("note", ""))
    except PermissionError as exc:
        if str(exc) == _SCOPE_MESSAGE:
            return _forbidden_json()
        return JsonResponse({"error": str(exc)}, status=403)
    except ValueError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    record = ModerationRecord.objects.select_related(
        "student", "subject").get(pk=record.pk)
    return JsonResponse({"moderation": moderation_record_dict(record)})
