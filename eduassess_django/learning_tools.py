"""v1.8 surfaces: assignments, rubrics, mastery, meeting slots.

* ``assignments/`` -- staff create homework for a class/subject
  (optional rubric, CA component, learning objectives);
  ``assignments/<pk>/`` issues one-student submission codes (hash
  only stored, shown once), records paper submissions, grades by
  score and/or rubric with feedback, and applies a grade to a CA
  component only by explicit audited action.
* ``assignment-submit/<code>/`` -- public text submission; the code
  resolves exactly one submission, failures are a generic 404, the
  surface is rate-limited before resolution, lateness is computed
  server-side at submission.
* ``rubrics/`` -- staff rubric builder (core line format) and a
  printable sheet. ``objectives/`` -- learning objectives, linking
  questions/assignments/scores, class mastery heatmap and student
  mastery view (denominators + minimum-evidence rule; insufficient
  evidence is labelled, never a fake percentage).
* ``meetings/`` -- staff publish parent-teacher meeting events and
  slots, roster/printable list, cancellation. Guardians book from
  the portal (one active booking per child per event, one per
  slot -- enforced by conditional unique constraints, so races
  cannot double-book) and can cancel their own booking; every
  booking/cancellation is audited. No external calendar.
* Guardian portal: own child's class assignments, mastery and
  meeting booking; signed guardian links also list that student's
  class assignments. Other children are a plain 404 everywhere.

Teacher scope (v1.1, opt-in) is respected on staff class surfaces.
"""
from __future__ import annotations

import hashlib
import math
import secrets
from datetime import datetime

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from eduassess.assignments import scale_to_max, submission_is_late
from eduassess.mastery import Evidence, compute_mastery
from eduassess.rubrics import (
    grade_rubric, parse_rubric_spec, render_rubric_html,
    rubric_to_dicts,
)

from . import ratelimit, services
from .models import (
    AssessmentComponent, Assignment, AssignmentSubmission,
    ComponentScore, LearningObjective, MeetingBooking, MeetingEvent,
    MeetingSlot, Question, QuizAttempt, Rubric, SchoolClass, Score,
    Student, Subject,
)
from .portal import _child_or_404, guardian_required
from .views import (
    _branding_context, _forbidden_html, _guardian_headers,
    _guardian_rate_limit, _resolve_guardian, _scope_user,
    staff_required,
)

__all__ = [
    "assignments_page", "assignment_detail", "assignment_apply",
    "assignment_submit", "rubrics_page", "rubric_print",
    "objectives_page", "mastery_page", "student_mastery_page",
    "meetings_page", "meeting_detail", "portal_assignments",
    "portal_mastery", "portal_meetings", "guardian_assignments",
    "mastery_rows_for_student", "book_meeting_slot",
    "cancel_meeting_booking",
]

_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


def _int_or_none(raw):
    raw = (str(raw) if raw is not None else "").strip()
    return int(raw) if raw.isdigit() else None


def _float_or_none(raw):
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def _parse_datetime(raw):
    """datetime-local / ISO form value -> aware-or-naive datetime."""
    text = (raw or "").strip()
    if not text:
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    if settings.USE_TZ:
        if timezone.is_naive(value):
            value = timezone.make_aware(
                value, timezone.get_current_timezone()
            )
    elif timezone.is_aware(value):
        value = timezone.make_naive(value, timezone.utc)
    return value


def _scope_denied(request, class_id):
    return class_id is not None and not services.can_access_class(
        _scope_user(request), class_id
    )


def _code_hash(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _generate_code():
    def block():
        return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))

    return f"EAA-{block()}-{block()}"


# ---------------------------------------------------------------------------
# Assignments (staff)
# ---------------------------------------------------------------------------

def _assignments_context(request):
    assignments = list(
        Assignment.objects.select_related(
            "school_class", "subject", "rubric", "component"
        ).prefetch_related("objectives", "submissions")
    )
    if services.teacher_scope_applies(_scope_user(request)):
        allowed = services.assigned_class_ids(_scope_user(request))
        assignments = [
            row for row in assignments
            if row.school_class_id in allowed
        ]
    return {
        "assignments": assignments,
        "classes": services.scoped_classes_qs(_scope_user(request)),
        "subjects": Subject.objects.all(),
        "rubrics": Rubric.objects.select_related("subject"),
        "components": AssessmentComponent.objects.all(),
        "objectives": LearningObjective.objects.select_related(
            "subject"
        ).filter(is_active=True),
    }


@staff_required
def assignments_page(request):
    """GET/POST assignments/ -- list + create."""
    if request.method == "POST":
        class_id = _int_or_none(request.POST.get("school_class_id"))
        subject_id = _int_or_none(request.POST.get("subject_id"))
        school_class = SchoolClass.objects.filter(pk=class_id).first()
        subject = Subject.objects.filter(pk=subject_id).first()
        due_at = _parse_datetime(request.POST.get("due_at"))
        max_marks = _float_or_none(request.POST.get("max_marks") or "10")
        title = (request.POST.get("title") or "").strip()

        def fail(message):
            messages.error(request, message)
            return render(
                request, "eduassess_django/assignments.html",
                _assignments_context(request), status=400,
            )

        if school_class is None or subject is None:
            return fail("Choose a class and a subject.")
        if _scope_denied(request, school_class.pk):
            return _forbidden_html()
        if not title:
            return fail("Give the assignment a title.")
        if due_at is None:
            return fail("Give a valid due date and time.")
        if max_marks is None or max_marks <= 0:
            return fail("Maximum marks must be positive.")
        rubric = Rubric.objects.filter(
            pk=_int_or_none(request.POST.get("rubric_id"))
        ).first()
        component = AssessmentComponent.objects.filter(
            pk=_int_or_none(request.POST.get("component_id"))
        ).first()
        assignment = Assignment(
            school_class=school_class, subject=subject, title=title,
            instructions=(request.POST.get("instructions") or "").strip(),
            due_at=due_at,
            term=services.normalise_term(request.POST.get("term")),
            session=services.normalise_session(
                request.POST.get("session")
            ),
            max_marks=max_marks,
            is_published=bool(request.POST.get("is_published")),
            rubric=rubric, component=component,
            created_by=request.user,
        )
        try:
            assignment.full_clean()
        except ValidationError as exc:
            return fail("; ".join(exc.messages))
        assignment.save()
        objective_ids = [
            value for value in (
                _int_or_none(raw)
                for raw in request.POST.getlist("objective_ids")
            ) if value is not None
        ]
        objectives = LearningObjective.objects.filter(
            pk__in=objective_ids, subject=subject
        )
        assignment.objectives.set(objectives)
        services._write_audit(
            "assignment_created", actor=request.user,
            detail=(
                f"Assignment created: {title} ({subject.name}, "
                f"{school_class}), due {due_at:%Y-%m-%d %H:%M}, "
                f"max {max_marks:g}, published="
                f"{assignment.is_published}."
            ),
        )
        messages.success(request, f"Assignment '{title}' created.")
        return redirect("eduassess:assignment_detail", pk=assignment.pk)
    return render(
        request, "eduassess_django/assignments.html",
        _assignments_context(request),
    )


def _assignment_or_404(pk):
    return get_object_or_404(
        Assignment.objects.select_related(
            "school_class", "subject", "rubric", "component"
        ).prefetch_related("objectives"),
        pk=pk,
    )


def _assignment_detail_context(request, assignment, issued_codes=()):
    submissions = list(
        assignment.submissions.select_related("student").order_by(
            "student__full_name", "id"
        )
    )
    rubric_criteria = []
    if assignment.rubric_id:
        try:
            rubric_criteria = list(assignment.rubric.to_core().criteria)
        except ValueError:
            rubric_criteria = []
    students = Student.objects.filter(
        school_class_id=assignment.school_class_id, is_active=True
    ).order_by("full_name", "student_id")
    return {
        "assignment": assignment,
        "submissions": submissions,
        "students": students,
        "issued_codes": list(issued_codes),
        "rubric_criteria": rubric_criteria,
    }


def _render_assignment_detail(request, assignment, status=200,
                              issued_codes=()):
    return render(
        request, "eduassess_django/assignment_detail.html",
        _assignment_detail_context(
            request, assignment, issued_codes=issued_codes
        ),
        status=status,
    )


def _issue_submission_code(request, assignment, student):
    """Create/reset the issued row with a fresh code; raw code or None.

    One row per assignment+student: reissuing before submission
    replaces the code hash (the old code dies); a submitted/graded
    row is never reset.
    """
    existing = AssignmentSubmission.objects.filter(
        assignment=assignment, student=student
    ).first()
    if existing is not None and existing.status != "issued":
        return None
    for _attempt in range(10):
        code = _generate_code()
        code_hash = _code_hash(code)
        if AssignmentSubmission.objects.filter(
            access_code_hash=code_hash
        ).exclude(pk=existing.pk if existing else None).exists():
            continue
        if existing is None:
            AssignmentSubmission.objects.create(
                assignment=assignment, student=student,
                access_code_hash=code_hash, status="issued",
                source="code", issued_by=request.user,
            )
        else:
            existing.access_code_hash = code_hash
            existing.source = "code"
            existing.issued_by = request.user
            existing.save(update_fields=[
                "access_code_hash", "source", "issued_by",
                "updated_at",
            ])
        return code
    return None  # pragma: no cover - collisions are vanishing


@staff_required
def assignment_detail(request, pk):
    """GET/POST assignments/<pk>/ -- codes, paper, grading."""
    assignment = _assignment_or_404(pk)
    if _scope_denied(request, assignment.school_class_id):
        return _forbidden_html()
    if request.method != "POST":
        return _render_assignment_detail(request, assignment)
    action = (request.POST.get("action") or "").strip()

    def fail(message):
        messages.error(request, message)
        return _render_assignment_detail(request, assignment, status=400)

    if action in ("issue_codes", "issue_code"):
        if action == "issue_codes":
            students = list(Student.objects.filter(
                school_class_id=assignment.school_class_id,
                is_active=True,
            ).order_by("full_name", "student_id"))
        else:
            student = Student.objects.filter(
                pk=_int_or_none(request.POST.get("student_id"))
            ).first()
            if student is None:
                return fail("Choose a student for the code.")
            if student.school_class_id != assignment.school_class_id:
                return fail(
                    "That student is not in this assignment's class."
                )
            students = [student]
        issued, skipped = [], 0
        for student in students:
            code = _issue_submission_code(request, assignment, student)
            if code is None:
                skipped += 1
            else:
                issued.append((student, code))
        services._write_audit(
            "assignment_codes_issued", actor=request.user,
            detail=(
                f"Submission codes issued for {assignment.title} "
                f"({assignment.subject.name}): {len(issued)} issued, "
                f"{skipped} skipped (already submitted/graded). "
                "Codes are shown once and never recorded."
            ),
        )
        messages.success(
            request,
            f"Issued {len(issued)} submission code(s)"
            + (f"; {skipped} skipped" if skipped else "")
            + ". Copy the codes now -- they are shown only once.",
        )
        return _render_assignment_detail(
            request, assignment, issued_codes=issued
        )

    if action == "record_paper":
        student = Student.objects.filter(
            pk=_int_or_none(request.POST.get("student_id"))
        ).first()
        if student is None:
            return fail("Choose a student.")
        if student.school_class_id != assignment.school_class_id:
            return fail("That student is not in this assignment's class.")
        submitted_at = _parse_datetime(
            request.POST.get("submitted_at")
        ) or timezone.now()
        submission, _created = (
            AssignmentSubmission.objects.get_or_create(
                assignment=assignment, student=student,
                defaults={"source": "paper"},
            )
        )
        if submission.status == "graded":
            return fail("That submission is already graded.")
        submission.source = "paper"
        submission.submission_text = (
            request.POST.get("submission_text") or ""
        ).strip() or submission.submission_text
        submission.submitted_at = submitted_at
        submission.is_late = submission_is_late(
            submitted_at, assignment.due_at
        )
        submission.status = "submitted"
        submission.save()
        services._write_audit(
            "assignment_paper_recorded", actor=request.user,
            student=student,
            detail=(
                f"Paper submission recorded for {assignment.title} "
                f"({assignment.subject.name}); late="
                f"{submission.is_late}."
            ),
        )
        messages.success(
            request,
            f"Paper submission recorded for {student.full_name}"
            + (" (late)." if submission.is_late else "."),
        )
        return redirect("eduassess:assignment_detail", pk=assignment.pk)

    if action == "grade":
        submission = get_object_or_404(
            AssignmentSubmission.objects.select_related("student"),
            pk=_int_or_none(request.POST.get("submission_id")),
            assignment=assignment,
        )
        if submission.status == "issued":
            return fail("Nothing has been submitted to grade yet.")
        feedback = (request.POST.get("feedback") or "").strip()
        selections = {}
        grade_score = None
        if assignment.rubric_id:
            try:
                rubric = assignment.rubric.to_core()
            except ValueError as exc:
                return fail(f"Rubric is invalid: {exc}")
            for criterion in rubric.criteria:
                label = (
                    request.POST.get(f"rubric_{criterion.name}") or ""
                ).strip()
                if label:
                    selections[criterion.name] = label
            if selections:
                try:
                    grade = grade_rubric(rubric, selections)
                except ValueError as exc:
                    return fail(str(exc))
                grade_score = grade.scaled_to(assignment.max_marks)
        if grade_score is None:
            grade_score = _float_or_none(request.POST.get("grade_score"))
            if grade_score is None or not (
                0 <= grade_score <= assignment.max_marks
            ):
                return fail(
                    "Grade must be between 0 and "
                    f"{assignment.max_marks:g}"
                    + (" (or select every rubric level)."
                       if assignment.rubric_id else ".")
                )
            grade_score = round(grade_score, 2)
        submission.grade_score = grade_score
        submission.feedback = feedback
        submission.rubric_selections = selections
        submission.status = "graded"
        submission.graded_by = request.user
        submission.graded_at = timezone.now()
        submission.save(update_fields=[
            "grade_score", "feedback", "rubric_selections", "status",
            "graded_by", "graded_at", "updated_at",
        ])
        services._write_audit(
            "assignment_graded", actor=request.user,
            student=submission.student,
            detail=(
                f"Assignment graded: {assignment.title} "
                f"({assignment.subject.name}) "
                f"{grade_score:g}/{assignment.max_marks:g}"
                + (" by rubric" if selections else "")
                + f"; late={submission.is_late}."
            ),
        )
        messages.success(
            request,
            f"Graded {submission.student.full_name}: "
            f"{grade_score:g}/{assignment.max_marks:g}.",
        )
        return redirect("eduassess:assignment_detail", pk=assignment.pk)

    return fail("Unknown assignment action.")


@staff_required
@require_POST
def assignment_apply(request, pk, submission_id):
    """POST assignments/<pk>/submissions/<id>/apply-component/."""
    assignment = _assignment_or_404(pk)
    if _scope_denied(request, assignment.school_class_id):
        return _forbidden_html()
    submission = get_object_or_404(
        AssignmentSubmission.objects.select_related("student"),
        pk=submission_id, assignment=assignment,
    )

    def fail(message):
        messages.error(request, message)
        return _render_assignment_detail(request, assignment, status=400)

    if not assignment.component_id:
        return fail(
            "This assignment has no CA component configured, so "
            "grades cannot be applied to one."
        )
    if submission.component_applied_at:
        return fail(
            "This grade was already applied to "
            f"{assignment.component.name}; it is not applied twice."
        )
    if submission.status != "graded" or submission.grade_score is None:
        return fail("Only a graded submission can be applied.")
    score = scale_to_max(
        submission.grade_score, assignment.max_marks,
        assignment.component.max_score,
    )
    with transaction.atomic():
        ComponentScore.objects.update_or_create(
            student=submission.student,
            subject=assignment.subject,
            component=assignment.component,
            term=assignment.term,
            session=assignment.session,
            defaults={"score": score},
        )
        submission.component_applied_at = timezone.now()
        submission.component_applied_by = request.user
        submission.save(update_fields=[
            "component_applied_at", "component_applied_by",
            "updated_at",
        ])
    services._write_audit(
        "assignment_grade_applied_to_component", actor=request.user,
        student=submission.student,
        detail=(
            f"Assignment grade applied to CA component: "
            f"{assignment.title} ({assignment.subject.name}, "
            f"{assignment.session} {assignment.term}) "
            f"{submission.grade_score:g}/{assignment.max_marks:g} "
            f"recorded as {score:g}/"
            f"{assignment.component.max_score:g} for component "
            f"{assignment.component.name}."
        ).replace("  ", " "),
    )
    messages.success(
        request,
        f"Recorded {score:g}/{assignment.component.max_score:g} for "
        f"{assignment.component.name} ({assignment.subject.name}).",
    )
    return redirect("eduassess:assignment_detail", pk=assignment.pk)


# ---------------------------------------------------------------------------
# Public code submission
# ---------------------------------------------------------------------------

def _submit_headers(response):
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    return response


def assignment_submit(request, code):
    """GET/POST assignment-submit/<code>/ -- one student's submission."""
    result = ratelimit.check_rate_limit(
        request, "assignment",
        *ratelimit.rate_limit_for("EDUASSESS_RATE_LIMIT_ASSIGNMENT"),
    )
    if not result.allowed:
        return _submit_headers(HttpResponse(
            "Too many requests. Try again later.", status=429,
            content_type="text/plain; charset=utf-8",
        ))
    submission = (
        AssignmentSubmission.objects.select_related(
            "assignment__subject", "assignment__school_class", "student"
        ).filter(access_code_hash=_code_hash((code or "").strip().upper()))
        .first()
    )
    if submission is None or not submission.assignment.is_published:
        return _submit_headers(HttpResponse(
            "Not found.", status=404,
            content_type="text/plain; charset=utf-8",
        ))
    assignment = submission.assignment
    if request.method == "POST":
        if submission.status == "graded":
            messages.error(
                request, "This submission has already been graded."
            )
        else:
            text = (request.POST.get("submission_text") or "").strip()
            if not text:
                messages.error(request, "Write your submission first.")
            else:
                now = timezone.now()
                submission.submission_text = text
                submission.submitted_at = now
                submission.is_late = submission_is_late(
                    now, assignment.due_at
                )
                submission.status = "submitted"
                submission.source = "code"
                submission.save(update_fields=[
                    "submission_text", "submitted_at", "is_late",
                    "status", "source", "updated_at",
                ])
                services._write_audit(
                    "assignment_submitted", student=submission.student,
                    detail=(
                        f"Assignment submitted by code: "
                        f"{assignment.title} "
                        f"({assignment.subject.name}); late="
                        f"{submission.is_late}."
                    ),
                )
                messages.success(
                    request,
                    "Submission received"
                    + (" (recorded as late)." if submission.is_late
                       else "."),
                )
    context = _branding_context()
    context.update({"assignment": assignment, "submission": submission})
    return _submit_headers(render(
        request, "eduassess_django/assignment_submit.html", context
    ))


# ---------------------------------------------------------------------------
# Rubrics (staff)
# ---------------------------------------------------------------------------

@staff_required
def rubrics_page(request):
    """GET/POST rubrics/ -- list + builder (core line format)."""
    if request.method == "POST":
        title = (request.POST.get("title") or "").strip()
        subject = Subject.objects.filter(
            pk=_int_or_none(request.POST.get("subject_id"))
        ).first()
        try:
            core = parse_rubric_spec(
                title, request.POST.get("criteria_spec") or ""
            )
        except ValueError as exc:
            messages.error(request, str(exc))
            return render(
                request, "eduassess_django/rubrics.html",
                {
                    "rubrics": Rubric.objects.select_related("subject"),
                    "subjects": Subject.objects.all(),
                    "form": {
                        "title": title,
                        "criteria_spec": request.POST.get(
                            "criteria_spec"
                        ) or "",
                    },
                },
                status=400,
            )
        rubric = Rubric(
            title=title, subject=subject,
            criteria=rubric_to_dicts(core), created_by=request.user,
        )
        rubric.full_clean()
        rubric.save()
        services._write_audit(
            "rubric_created", actor=request.user,
            detail=(
                f"Rubric created: {title} "
                f"({len(core.criteria)} criteria)."
            ),
        )
        messages.success(request, f"Rubric '{title}' created.")
        return redirect("eduassess:rubrics")
    return render(
        request, "eduassess_django/rubrics.html",
        {
            "rubrics": Rubric.objects.select_related("subject"),
            "subjects": Subject.objects.all(),
            "form": {},
        },
    )


@staff_required
def rubric_print(request, pk):
    """GET rubrics/<pk>/print/ -- printable rubric sheet."""
    rubric = get_object_or_404(Rubric, pk=pk)
    try:
        core = rubric.to_core()
    except ValueError as exc:
        return HttpResponse(
            f"Rubric is invalid: {exc}", status=400,
            content_type="text/plain; charset=utf-8",
        )
    school_name = ""
    context = _branding_context()
    branding = context.get("branding")
    if branding is not None:
        school_name = getattr(branding, "school_name", "") or ""
    return HttpResponse(
        render_rubric_html(core, school_name=school_name),
        content_type="text/html; charset=utf-8",
    )


# ---------------------------------------------------------------------------
# Learning objectives + mastery
# ---------------------------------------------------------------------------

def _min_evidence():
    try:
        return max(1, int(getattr(
            settings, "EDUASSESS_MASTERY_MIN_EVIDENCE", 3
        )))
    except (TypeError, ValueError):
        return 3


def _evidence_for_objective(student, objective):
    """Linked evidence for one student+objective, from real rows only.

    Sources: graded assignment submissions whose assignment links
    the objective; recorded scores linked to the objective; marked
    quiz attempts at questions linked to the objective (MCQ earned
    is full marks or zero, short/essay is the teacher's mark).
    """
    evidence = []
    submissions = AssignmentSubmission.objects.filter(
        student=student, status="graded",
        grade_score__isnull=False,
        assignment__objectives=objective,
    ).select_related("assignment")
    for row in submissions:
        evidence.append(Evidence(
            earned=row.grade_score,
            possible=row.assignment.max_marks,
            source="assignment",
        ))
    for row in Score.objects.filter(
        student=student, objectives=objective
    ):
        evidence.append(Evidence(
            earned=row.ca_score + row.exam_score,
            possible=row.ca_max + row.exam_max,
            source="score",
        ))
    attempts = QuizAttempt.objects.filter(
        student=student, status__in=("submitted", "marked"),
    ).prefetch_related("quiz__quiz_questions__question__objectives")
    for attempt in attempts:
        answers = attempt.answers if isinstance(
            attempt.answers, dict
        ) else {}
        manual = attempt.manual_marks if isinstance(
            attempt.manual_marks, dict
        ) else {}
        for row in attempt.quiz.quiz_questions.all():
            if objective.pk not in {
                item.pk for item in row.question.objectives.all()
            }:
                continue
            if row.qtype == "mcq":
                answer = str(answers.get(str(row.pk), "")).strip()
                if not answer and attempt.status != "marked":
                    continue
                earned = (
                    row.marks
                    if answer.upper() == (row.correct_answer or "")
                    .strip().upper() and answer
                    else 0.0
                )
            else:
                if str(row.pk) not in manual:
                    continue
                earned = float(manual[str(row.pk)])
            evidence.append(Evidence(
                earned=earned, possible=row.marks, source="quiz",
            ))
    return evidence


def mastery_rows_for_student(student, objectives=None):
    """[{objective, result, sources}] with denominators, honest gaps."""
    if objectives is None:
        objectives = LearningObjective.objects.select_related(
            "subject"
        ).filter(is_active=True)
    rows = []
    for objective in objectives:
        evidence = _evidence_for_objective(student, objective)
        rows.append({
            "objective": objective,
            "result": compute_mastery(
                evidence, min_evidence=_min_evidence()
            ),
            "sources": sorted({item.source for item in evidence}),
        })
    return rows


@staff_required
def objectives_page(request):
    """GET/POST objectives/ -- create + link evidence sources."""
    if request.method == "POST":
        action = (request.POST.get("action") or "create").strip()

        def fail(message):
            messages.error(request, message)
            return render(
                request, "eduassess_django/objectives.html",
                _objectives_context(request), status=400,
            )

        if action == "create":
            subject = Subject.objects.filter(
                pk=_int_or_none(request.POST.get("subject_id"))
            ).first()
            if subject is None:
                return fail("Choose a subject.")
            objective = LearningObjective(
                subject=subject,
                code=(request.POST.get("code") or "").strip(),
                title=(request.POST.get("title") or "").strip(),
                description=(
                    request.POST.get("description") or ""
                ).strip(),
                sort_order=_int_or_none(
                    request.POST.get("sort_order")
                ) or 0,
            )
            try:
                objective.full_clean()
            except ValidationError as exc:
                return fail("; ".join(exc.messages))
            objective.save()
            services._write_audit(
                "objective_created", actor=request.user,
                detail=(
                    f"Learning objective created: {subject.name} "
                    f"{objective.code} {objective.title}."
                ),
            )
            messages.success(
                request, f"Objective {objective.code} created."
            )
            return redirect("eduassess:objectives")
        if action in ("link_question", "link_assignment", "link_score"):
            objective = LearningObjective.objects.filter(
                pk=_int_or_none(request.POST.get("objective_id"))
            ).first()
            if objective is None:
                return fail("Choose an objective.")
            if action == "link_question":
                target = Question.objects.filter(
                    pk=_int_or_none(request.POST.get("question_id"))
                ).first()
                label = "question"
            elif action == "link_assignment":
                target = Assignment.objects.filter(
                    pk=_int_or_none(request.POST.get("assignment_id"))
                ).first()
                label = "assignment"
            else:
                target = Score.objects.filter(
                    pk=_int_or_none(request.POST.get("score_id"))
                ).first()
                label = "score"
            if target is None:
                return fail(f"Choose a {label} to link.")
            if target.subject_id != objective.subject_id:
                return fail(
                    f"That {label} is for a different subject than "
                    "the objective; link refused."
                )
            target.objectives.add(objective)
            services._write_audit(
                "objective_linked", actor=request.user,
                detail=(
                    f"Objective {objective.code} "
                    f"({objective.subject.name}) linked to "
                    f"{label} #{target.pk}."
                ),
            )
            messages.success(
                request,
                f"Objective {objective.code} linked to the {label}.",
            )
            return redirect("eduassess:objectives")
        return fail("Unknown objectives action.")
    return render(
        request, "eduassess_django/objectives.html",
        _objectives_context(request),
    )


def _objectives_context(request):
    return {
        "objectives": LearningObjective.objects.select_related(
            "subject"
        ),
        "subjects": Subject.objects.all(),
        "classes": services.scoped_classes_qs(_scope_user(request)),
        "questions": Question.objects.select_related("subject")[:200],
        "assignments": Assignment.objects.select_related(
            "subject", "school_class"
        )[:200],
        "scores": Score.objects.select_related(
            "student", "subject"
        )[:200],
        "min_evidence": _min_evidence(),
    }


@staff_required
def mastery_page(request):
    """GET objectives/mastery/?class_id=&subject_id= -- heatmap."""
    class_id = _int_or_none(request.GET.get("class_id"))
    subject_id = _int_or_none(request.GET.get("subject_id"))
    if class_id is not None and _scope_denied(request, class_id):
        return _forbidden_html()
    school_class = (
        SchoolClass.objects.filter(pk=class_id).first()
        if class_id else None
    )
    objectives = LearningObjective.objects.select_related(
        "subject"
    ).filter(is_active=True)
    if subject_id:
        objectives = objectives.filter(subject_id=subject_id)
    objectives = list(objectives)
    rows = []
    if school_class is not None:
        students = Student.objects.filter(
            school_class=school_class, is_active=True
        ).order_by("full_name", "student_id")
        for student in students:
            rows.append({
                "student": student,
                "cells": mastery_rows_for_student(student, objectives),
            })
    return render(
        request, "eduassess_django/mastery.html",
        {
            "classes": services.scoped_classes_qs(_scope_user(request)),
            "subjects": Subject.objects.all(),
            "school_class": school_class,
            "objectives": objectives,
            "rows": rows,
            "min_evidence": _min_evidence(),
        },
    )


@staff_required
def student_mastery_page(request, pk):
    """GET objectives/student/<pk>/ -- one student's mastery."""
    student = get_object_or_404(
        Student.objects.select_related("school_class"), pk=pk
    )
    if not services.can_access_student(_scope_user(request), student):
        return _forbidden_html()
    return render(
        request, "eduassess_django/student_mastery.html",
        {
            "student": student,
            "rows": mastery_rows_for_student(student),
            "min_evidence": _min_evidence(),
        },
    )


# ---------------------------------------------------------------------------
# Parent-teacher meeting slots
# ---------------------------------------------------------------------------

def book_meeting_slot(slot, student, guardian=None, actor=None):
    """Book ``slot`` for ``student``; ValueError with a plain reason.

    Clash-proof: the checks run under ``select_for_update`` and the
    conditional unique constraints are the final guard, so a race
    surfaces as a refused booking, never a double-booking.
    """
    event = slot.event
    if not event.is_published:
        raise ValueError("This meeting event is not published.")
    if (
        event.school_class_id
        and student.school_class_id != event.school_class_id
    ):
        raise ValueError(
            "This meeting event is for a different class."
        )
    try:
        with transaction.atomic():
            locked = MeetingSlot.objects.select_for_update().get(
                pk=slot.pk
            )
            if MeetingBooking.objects.filter(
                slot=locked, status="booked"
            ).exists():
                raise ValueError("That slot is already booked.")
            if MeetingBooking.objects.filter(
                event=event, student=student, status="booked"
            ).exists():
                raise ValueError(
                    "This child already has a booking for this "
                    "event; cancel it before booking another slot."
                )
            booking = MeetingBooking.objects.create(
                slot=locked, event=event, student=student,
                guardian=guardian, status="booked",
            )
    except IntegrityError:
        raise ValueError(
            "That slot was just booked by someone else, or this "
            "child already has a booking for this event."
        ) from None
    services._write_audit(
        "meeting_booked", actor=actor, student=student,
        detail=(
            f"Meeting booked: {event.title} "
            f"{slot.starts_at:%Y-%m-%d %H:%M}"
            + (f" with {slot.teacher_label}" if slot.teacher_label
               else "")
            + "."
        ),
    )
    return booking


def cancel_meeting_booking(booking, actor=None, actor_label=""):
    """Cancel an active booking (audited); frees the slot."""
    if booking.status != "booked":
        raise ValueError("That booking is not active.")
    booking.status = "cancelled"
    booking.cancelled_at = timezone.now()
    booking.cancelled_by_label = (
        actor_label
        or (actor.get_username() if actor is not None
            and hasattr(actor, "get_username") else "")
    )
    booking.save(update_fields=[
        "status", "cancelled_at", "cancelled_by_label", "updated_at",
    ])
    services._write_audit(
        "meeting_booking_cancelled", actor=actor,
        student=booking.student,
        detail=(
            f"Meeting booking cancelled: {booking.event.title} "
            f"{booking.slot.starts_at:%Y-%m-%d %H:%M} by "
            f"{booking.cancelled_by_label or 'unknown'}."
        ),
    )
    return booking


@staff_required
def meetings_page(request):
    """GET/POST meetings/ -- events list + create event/slot."""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        def fail(message):
            messages.error(request, message)
            return render(
                request, "eduassess_django/meetings.html",
                _meetings_context(request), status=400,
            )

        if action == "create_event":
            title = (request.POST.get("title") or "").strip()
            if not title:
                return fail("Give the meeting event a title.")
            school_class = SchoolClass.objects.filter(
                pk=_int_or_none(request.POST.get("school_class_id"))
            ).first()
            if school_class is not None and _scope_denied(
                request, school_class.pk
            ):
                return _forbidden_html()
            event = MeetingEvent(
                title=title,
                description=(
                    request.POST.get("description") or ""
                ).strip(),
                school_class=school_class,
                term=services.normalise_term(request.POST.get("term")),
                session=services.normalise_session(
                    request.POST.get("session")
                ),
                is_published=bool(request.POST.get("is_published")),
                created_by=request.user,
            )
            event.save()
            services._write_audit(
                "meeting_event_created", actor=request.user,
                detail=f"Meeting event created: {title}.",
            )
            messages.success(request, f"Meeting event '{title}' created.")
            return redirect("eduassess:meeting_detail", pk=event.pk)
        if action == "add_slot":
            event = get_object_or_404(
                MeetingEvent,
                pk=_int_or_none(request.POST.get("event_id")),
            )
            starts_at = _parse_datetime(request.POST.get("starts_at"))
            ends_at = _parse_datetime(request.POST.get("ends_at"))
            if starts_at is None or ends_at is None:
                return fail("Give valid slot start and end times.")
            slot = MeetingSlot(
                event=event, starts_at=starts_at, ends_at=ends_at,
                location=(request.POST.get("location") or "").strip(),
                teacher_label=(
                    request.POST.get("teacher_label") or ""
                ).strip(),
            )
            try:
                slot.full_clean()
            except ValidationError as exc:
                return fail("; ".join(exc.messages))
            slot.save()
            services._write_audit(
                "meeting_slot_created", actor=request.user,
                detail=(
                    f"Meeting slot added: {event.title} "
                    f"{starts_at:%Y-%m-%d %H:%M}."
                ),
            )
            messages.success(request, "Slot added.")
            return redirect("eduassess:meeting_detail", pk=event.pk)
        return fail("Unknown meetings action.")
    return render(
        request, "eduassess_django/meetings.html",
        _meetings_context(request),
    )


def _meetings_context(request):
    events = list(
        MeetingEvent.objects.select_related("school_class")
        .prefetch_related("slots__bookings__student")
    )
    if services.teacher_scope_applies(_scope_user(request)):
        allowed = services.assigned_class_ids(_scope_user(request))
        events = [
            event for event in events
            if event.school_class_id is None
            or event.school_class_id in allowed
        ]
    return {
        "events": events,
        "classes": services.scoped_classes_qs(_scope_user(request)),
    }


@staff_required
def meeting_detail(request, pk):
    """GET/POST meetings/<pk>/ -- roster, printable, cancel, add slot."""
    event = get_object_or_404(
        MeetingEvent.objects.select_related("school_class"), pk=pk
    )
    if event.school_class_id and _scope_denied(
        request, event.school_class_id
    ):
        return _forbidden_html()
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "add_slot":
            starts_at = _parse_datetime(request.POST.get("starts_at"))
            ends_at = _parse_datetime(request.POST.get("ends_at"))
            if starts_at is None or ends_at is None:
                messages.error(
                    request, "Give valid slot start and end times."
                )
                return _render_meeting_detail(request, event, status=400)
            slot = MeetingSlot(
                event=event, starts_at=starts_at, ends_at=ends_at,
                location=(request.POST.get("location") or "").strip(),
                teacher_label=(
                    request.POST.get("teacher_label") or ""
                ).strip(),
            )
            try:
                slot.full_clean()
            except ValidationError as exc:
                messages.error(request, "; ".join(exc.messages))
                return _render_meeting_detail(request, event, status=400)
            slot.save()
            services._write_audit(
                "meeting_slot_created", actor=request.user,
                detail=(
                    f"Meeting slot added: {event.title} "
                    f"{starts_at:%Y-%m-%d %H:%M}."
                ),
            )
            messages.success(request, "Slot added.")
            return redirect("eduassess:meeting_detail", pk=event.pk)
        if action == "cancel_booking":
            booking = get_object_or_404(
                MeetingBooking.objects.select_related(
                    "slot", "event", "student"
                ),
                pk=_int_or_none(request.POST.get("booking_id")),
                event=event,
            )
            try:
                cancel_meeting_booking(booking, actor=request.user)
            except ValueError as exc:
                messages.error(request, str(exc))
                return _render_meeting_detail(request, event, status=400)
            messages.success(
                request,
                f"Booking cancelled for {booking.student.full_name}; "
                "the slot is free again.",
            )
            return redirect("eduassess:meeting_detail", pk=event.pk)
        messages.error(request, "Unknown meeting action.")
        return _render_meeting_detail(request, event, status=400)
    return _render_meeting_detail(request, event)


def _render_meeting_detail(request, event, status=200):
    slots = list(
        event.slots.prefetch_related("bookings__student")
        .order_by("starts_at", "teacher_label", "id")
    )
    rows = []
    for slot in slots:
        booking = next(
            (row for row in slot.bookings.all()
             if row.status == "booked"),
            None,
        )
        rows.append({"slot": slot, "booking": booking})
    return render(
        request, "eduassess_django/meeting_detail.html",
        {"event": event, "rows": rows},
        status=status,
    )


# ---------------------------------------------------------------------------
# Guardian portal + signed link
# ---------------------------------------------------------------------------

def _class_assignments(student):
    if not student.school_class_id:
        return []
    return list(
        Assignment.objects.select_related("subject", "school_class")
        .filter(
            school_class_id=student.school_class_id,
            is_published=True,
        ).order_by("due_at", "id")
    )


@guardian_required
def portal_assignments(request, pk):
    """GET portal/students/<pk>/assignments/ -- own child's class."""
    student = _child_or_404(request.guardian_profile, pk)
    submissions = {
        row.assignment_id: row
        for row in AssignmentSubmission.objects.filter(student=student)
    }
    rows = [
        {
            "assignment": assignment,
            "submission": submissions.get(assignment.pk),
        }
        for assignment in _class_assignments(student)
    ]
    context = _branding_context()
    context.update({"student": student, "rows": rows})
    return render(
        request, "eduassess_django/portal_assignments.html", context
    )


@guardian_required
def portal_mastery(request, pk):
    """GET portal/students/<pk>/mastery/ -- own child only."""
    student = _child_or_404(request.guardian_profile, pk)
    context = _branding_context()
    context.update({
        "student": student,
        "rows": mastery_rows_for_student(student),
        "min_evidence": _min_evidence(),
    })
    return render(
        request, "eduassess_django/portal_mastery.html", context
    )


@guardian_required
def portal_meetings(request, pk):
    """GET/POST portal/students/<pk>/meetings/ -- book/cancel own."""
    student = _child_or_404(request.guardian_profile, pk)
    profile = request.guardian_profile
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "book":
            slot = MeetingSlot.objects.select_related("event").filter(
                pk=_int_or_none(request.POST.get("slot_id"))
            ).first()
            if slot is None:
                raise Http404("Slot not found.")
            try:
                book_meeting_slot(
                    slot, student, guardian=profile,
                    actor=request.user,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
                return _render_portal_meetings(
                    request, student, status=400
                )
            messages.success(
                request,
                f"Booked {slot.event.title} on "
                f"{slot.starts_at:%Y-%m-%d %H:%M} for "
                f"{student.full_name}.",
            )
            return redirect(
                "eduassess:portal_meetings", pk=student.pk
            )
        if action == "cancel":
            booking = MeetingBooking.objects.select_related(
                "slot", "event", "student"
            ).filter(
                pk=_int_or_none(request.POST.get("booking_id")),
                student=student, guardian=profile,
            ).first()
            if booking is None:
                raise Http404("Booking not found.")
            try:
                cancel_meeting_booking(booking, actor=request.user)
            except ValueError as exc:
                messages.error(request, str(exc))
                return _render_portal_meetings(
                    request, student, status=400
                )
            messages.success(request, "Booking cancelled.")
            return redirect(
                "eduassess:portal_meetings", pk=student.pk
            )
        messages.error(request, "Unknown meeting action.")
        return _render_portal_meetings(request, student, status=400)
    return _render_portal_meetings(request, student)


def _render_portal_meetings(request, student, status=200):
    events = MeetingEvent.objects.filter(is_published=True)
    if student.school_class_id:
        from django.db.models import Q

        events = events.filter(
            Q(school_class__isnull=True)
            | Q(school_class_id=student.school_class_id)
        )
    else:
        events = events.filter(school_class__isnull=True)
    my_bookings = {
        row.event_id: row
        for row in MeetingBooking.objects.select_related("slot")
        .filter(student=student, status="booked")
    }
    event_rows = []
    for event in events.prefetch_related("slots__bookings"):
        slot_rows = []
        for slot in event.slots.all():
            booked = any(
                row.status == "booked" for row in slot.bookings.all()
            )
            slot_rows.append({"slot": slot, "booked": booked})
        event_rows.append({
            "event": event,
            "slots": slot_rows,
            "my_booking": my_bookings.get(event.pk),
        })
    context = _branding_context()
    context.update({"student": student, "event_rows": event_rows})
    return render(
        request, "eduassess_django/portal_meetings.html", context,
        status=status,
    )


def guardian_assignments(request, token):
    """GET guardian/<token>/assignments/ -- signed-link class list.

    Same generic-404 discipline as the signed report link: unknown,
    expired or revoked tokens are indistinguishable. Shows only
    that student's class assignments (published), no submissions.
    """
    limited = _guardian_rate_limit(request)
    if limited is not None:
        return limited
    row = _resolve_guardian(token)
    if row is None:
        return _guardian_headers(HttpResponse(
            "Not found.", status=404,
            content_type="text/plain; charset=utf-8",
        ))
    student = row.student
    context = _branding_context()
    context.update({
        "student": student,
        "assignments": _class_assignments(student),
    })
    return _guardian_headers(render(
        request, "eduassess_django/guardian_assignments.html", context
    ))
