"""v1.7 surfaces: question bank, quizzes, online attempts, result SMS.

* ``question-bank/`` -- staff-only bank (answer keys are shown, and
  the page says so): filter/search, create, CSV import (unknown
  subjects are reported per row and skipped -- subjects are never
  invented silently), CSV export of the filtered set, and delete
  (a question already used on a quiz is deactivated instead, so
  printed papers/attempts keep their question row).
* ``quizzes/`` -- staff assemble a paper from the bank per a
  ``topic|difficulty|count`` spec with a recorded seed (core
  ``assemble_paper``; shortfalls are reported, nothing is saved).
  ``quizzes/<pk>/`` shows the snapshotted questions with answers,
  printable paper / staff-only marking scheme (HTML + PDF),
  one-student access-code issuing (only the SHA-256 hash is stored;
  raw codes are shown once, never audited), teacher marking of
  short/essay answers, and the explicit, audited action that
  applies an attempt score to a CA component.
* ``quiz/<code>/`` -- the public attempt page. Students have no
  accounts: the code resolves exactly one attempt by hash, every
  failure (unknown code, online attempts disabled) is the same
  generic 404, the surface is rate-limited before the code is
  resolved, and correct answers/explanations are never put in the
  template context. MCQ answers auto-mark on submission via the
  core; short/essay answers wait for a teacher. Deadlines are
  computed and checked server-side.
* ``sms-results/`` (+ CSV) -- per-student result SMS text previews
  (core ``format_result_sms``: segments/encoding/warnings) and a
  bulk CSV for the school's own SMS provider. Nothing is sent and
  no phone numbers are stored; the CSV phone column is blank.

Teacher scope (v1.1, opt-in) is respected on the staff surfaces:
scoped staff only see/act on quizzes for assigned classes (a
classless quiz is out of view while scope applies), and the SMS
preview is limited to an assigned class. The question bank itself
is school-wide staff data (like subjects), so it is not
class-scoped.
"""
from __future__ import annotations

import hashlib
import math
import secrets
from datetime import timedelta
from urllib.parse import urlencode

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from eduassess.question_bank import (
    QUESTION_DIFFICULTIES, QUESTION_TYPES, BankQuestion,
    InsufficientQuestionsError, Paper, PaperSection, assemble_paper,
    export_questions_csv, mark_mcq, normalise_answer_key,
    parse_questions_csv, render_marking_scheme_html,
    render_marking_scheme_pdf, render_question_paper_html,
    render_question_paper_pdf,
)
from eduassess.sms_text import format_result_sms, result_sms_csv

from . import ratelimit, services
from .models import (
    AssessmentComponent, ComponentScore, Question, Quiz, QuizAttempt,
    QuizQuestion, SchoolClass, Student, Subject,
)
from .views import (
    _branding, _branding_context, _filters, _forbidden_html,
    _scope_user, _verification_code, staff_required,
)

__all__ = [
    "question_bank", "question_bank_export", "question_delete",
    "quiz_list", "quiz_detail", "quiz_paper", "quiz_paper_pdf",
    "quiz_scheme", "quiz_scheme_pdf", "quiz_attempt_mark",
    "quiz_attempt_apply", "quiz_attempt", "sms_results",
    "sms_results_csv",
]

# Unambiguous code alphabet: no 0/O/1/I/L to misread or mistype.
_CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
_LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _int_or_none(raw):
    raw = (raw or "").strip()
    if raw.startswith("-"):
        return -int(raw[1:]) if raw[1:].isdigit() else None
    return int(raw) if raw.isdigit() else None


def _quiz_or_404(pk):
    return get_object_or_404(
        Quiz.objects.select_related(
            "subject", "school_class", "component"
        ),
        pk=pk,
    )


def _quiz_scope_denied(request, quiz):
    # can_access_class is True for everyone while scope does not
    # apply, and False for a classless quiz while it does.
    return not services.can_access_class(
        _scope_user(request), quiz.school_class_id
    )


def _quiz_questions(quiz):
    return list(
        quiz.quiz_questions.select_related("question").order_by(
            "order", "id"
        )
    )


def _total_marks(quiz_questions):
    return round(sum(row.marks for row in quiz_questions), 2)


def _code_hash(code):
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _generate_code():
    def block():
        return "".join(secrets.choice(_CODE_ALPHABET) for _ in range(4))

    return f"EAQ-{block()}-{block()}"


# ---------------------------------------------------------------------------
# Question bank (staff only -- answer keys on show)
# ---------------------------------------------------------------------------

def _question_filters(request):
    data = request.GET
    return {
        "subject_id": _int_or_none(data.get("subject_id")),
        "topic": (data.get("topic") or "").strip(),
        "difficulty": (data.get("difficulty") or "").strip().lower(),
        "type": (data.get("type") or "").strip().lower(),
        "q": (data.get("q") or "").strip(),
    }


def _filtered_questions(filters):
    qs = Question.objects.select_related("subject")
    if filters["subject_id"] is not None:
        qs = qs.filter(subject_id=filters["subject_id"])
    if filters["topic"]:
        qs = qs.filter(topic__iexact=filters["topic"])
    if filters["difficulty"]:
        qs = qs.filter(difficulty=filters["difficulty"])
    if filters["type"]:
        qs = qs.filter(qtype=filters["type"])
    if filters["q"]:
        qs = qs.filter(
            Q(text__icontains=filters["q"])
            | Q(topic__icontains=filters["q"])
        )
    return qs


def _question_bank_context(request, form_values=None):
    filters = _question_filters(request)
    questions = list(_filtered_questions(filters))
    query = urlencode({
        key: value for key, value in filters.items()
        if value not in (None, "")
    })
    return {
        "questions": questions,
        "subjects": Subject.objects.all(),
        "topics": list(
            Question.objects.order_by("topic")
            .values_list("topic", flat=True).distinct()
        ),
        "difficulties": QUESTION_DIFFICULTIES,
        "qtypes": QUESTION_TYPES,
        "filters": filters,
        "form": form_values or {},
        "export_query": query,
    }


def _render_question_bank(request, status=200, form_values=None):
    return render(
        request,
        "eduassess_django/question_bank.html",
        _question_bank_context(request, form_values=form_values),
        status=status,
    )


@staff_required
def question_bank(request):
    """GET/POST question-bank/ -- list/filter, create, CSV import."""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "import":
            return _import_questions(request)
        if action in ("", "create", "add"):
            return _create_question(request)
        messages.error(request, "Unknown question-bank action.")
        return _render_question_bank(request, status=400)
    return _render_question_bank(request)


def _create_question(request):
    form_values = {
        key: (request.POST.get(key) or "")
        for key in (
            "subject_id", "topic", "difficulty", "qtype", "text",
            "options", "answer_key", "marks", "explanation",
        )
    }
    if not form_values["qtype"]:
        form_values["qtype"] = request.POST.get("type") or ""
    subject_id = _int_or_none(form_values["subject_id"])
    subject = (
        Subject.objects.filter(pk=subject_id).first()
        if subject_id is not None else None
    )
    if subject is None:
        messages.error(request, "Choose a subject for the question.")
        return _render_question_bank(
            request, status=400, form_values=form_values
        )
    try:
        marks = float((form_values["marks"] or "1").strip() or 1)
        if not math.isfinite(marks):
            raise ValueError
    except ValueError:
        messages.error(request, "Marks must be a number.")
        return _render_question_bank(
            request, status=400, form_values=form_values
        )
    options = [
        line.strip()
        for line in form_values["options"].splitlines()
        if line.strip()
    ]
    question = Question(
        subject=subject,
        topic=form_values["topic"].strip(),
        difficulty=form_values["difficulty"].strip().lower(),
        qtype=form_values["qtype"].strip().lower(),
        text=form_values["text"].strip(),
        options=options,
        answer_key=form_values["answer_key"].strip(),
        explanation=form_values["explanation"].strip(),
        marks=marks,
        created_by=request.user,
    )
    try:
        # Model clean() runs the core validator and stores the
        # canonical (letter) MCQ key.
        question.full_clean()
    except ValidationError as exc:
        for error in exc.messages:
            messages.error(request, error)
        return _render_question_bank(
            request, status=400, form_values=form_values
        )
    question.save()
    services._write_audit(
        "question_created",
        actor=request.user,
        detail=(
            f"Question created: {subject.name} / {question.topic} "
            f"({question.difficulty}, {question.qtype}, "
            f"{question.marks:g} marks)."
        ),
    )
    messages.success(request, "Question added to the bank.")
    return redirect("eduassess:question_bank")


def _import_questions(request):
    upload = request.FILES.get("file")
    if upload is None:
        messages.error(request, "Choose a CSV file to import.")
        return _render_question_bank(request, status=400)
    try:
        text = services.decode_csv_upload(upload.read())
    except ValueError as exc:
        messages.error(request, str(exc))
        return _render_question_bank(request, status=400)
    parsed, errors = parse_questions_csv(text)
    subjects_by_name = {
        subject.name.strip().lower(): subject
        for subject in Subject.objects.all()
    }
    imported = 0
    for core_question in parsed:
        subject = subjects_by_name.get(
            core_question.subject.strip().lower()
        )
        if subject is None:
            errors.append(
                f"unknown subject {core_question.subject!r} "
                f"(question: {core_question.text[:60]!r}); row "
                "skipped -- create the subject first, subjects are "
                "never invented by import"
            )
            continue
        question = Question(
            subject=subject,
            topic=core_question.topic,
            difficulty=core_question.difficulty,
            qtype=core_question.qtype,
            text=core_question.text,
            options=list(core_question.options),
            answer_key=core_question.answer_key,
            explanation=core_question.explanation,
            marks=core_question.marks,
            created_by=request.user,
        )
        try:
            question.full_clean()
        except ValidationError as exc:
            errors.append(
                f"{core_question.subject} / {core_question.topic}: "
                + "; ".join(exc.messages)
            )
            continue
        question.save()
        imported += 1
    if imported:
        services._write_audit(
            "question_imported",
            actor=request.user,
            detail=(
                f"Question-bank CSV import: {imported} question(s) "
                f"imported, {len(errors)} row(s) skipped."
            ),
        )
    if imported:
        messages.success(
            request, f"Imported {imported} question(s) into the bank."
        )
    else:
        messages.warning(request, "No questions were imported.")
    for error in errors:
        messages.error(request, error)
    return _render_question_bank(request)


@staff_required
def question_bank_export(request):
    """GET question-bank/export.csv -- filtered bank as CSV (staff)."""
    filters = _question_filters(request)
    questions = list(_filtered_questions(filters))
    services._write_audit(
        "question_bank_exported",
        actor=request.user,
        detail=(
            f"Question bank exported as CSV: {len(questions)} "
            "question(s), answer keys included (staff-only export)."
        ),
    )
    response = HttpResponse(
        export_questions_csv([row.to_core() for row in questions]),
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = (
        'attachment; filename="question-bank.csv"'
    )
    return response


@staff_required
@require_POST
def question_delete(request, pk):
    """POST question-bank/<pk>/delete/ -- delete or deactivate."""
    question = get_object_or_404(
        Question.objects.select_related("subject"), pk=pk
    )
    detail = (
        f"{question.subject.name} / {question.topic} "
        f"({question.difficulty}, {question.qtype})"
    )
    if question.quiz_questions.exists():
        question.is_active = False
        question.save(update_fields=["is_active", "updated_at"])
        services._write_audit(
            "question_deactivated",
            actor=request.user,
            detail=(
                f"Question deactivated (already used on a quiz, so "
                f"not deleted): {detail}."
            ),
        )
        messages.warning(
            request,
            "That question is already used on a quiz, so it was "
            "deactivated instead of deleted. It will not be picked "
            "for new papers.",
        )
    else:
        question.delete()
        services._write_audit(
            "question_deleted",
            actor=request.user,
            detail=f"Question deleted: {detail}.",
        )
        messages.success(request, "Question deleted.")
    return redirect("eduassess:question_bank")


# ---------------------------------------------------------------------------
# Quizzes (staff)
# ---------------------------------------------------------------------------

def _quiz_list_context(request, form_values=None):
    user = _scope_user(request)
    quizzes = Quiz.objects.select_related(
        "subject", "school_class", "component"
    ).prefetch_related("quiz_questions")
    if services.teacher_scope_applies(user):
        quizzes = quizzes.filter(
            school_class_id__in=services.assigned_class_ids(user)
        )
    quizzes = list(quizzes)
    for quiz in quizzes:
        quiz.total_marks_value = _total_marks(
            list(quiz.quiz_questions.all())
        )
        quiz.question_count = len(quiz.quiz_questions.all())
    return {
        "quizzes": quizzes,
        "subjects": Subject.objects.all(),
        "classes": services.scoped_classes_qs(user),
        "components": AssessmentComponent.objects.all(),
        "form": form_values or {},
        "scoped": services.teacher_scope_applies(user),
    }


def _render_quiz_list(request, status=200, form_values=None):
    return render(
        request,
        "eduassess_django/quiz_list.html",
        _quiz_list_context(request, form_values=form_values),
        status=status,
    )


@staff_required
def quiz_list(request):
    """GET/POST quizzes/ -- list (scoped) + assemble a new quiz."""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action in ("", "create", "assemble"):
            return _assemble_quiz(request)
        messages.error(request, "Unknown quiz action.")
        return _render_quiz_list(request, status=400)
    return _render_quiz_list(request)


def _parse_spec(raw):
    """``topic|difficulty|count`` lines -> core spec triples."""
    spec = []
    errors = []
    for line_no, line in enumerate((raw or "").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3:
            errors.append(
                f"Spec line {line_no}: use topic|difficulty|count."
            )
            continue
        topic, difficulty, count_raw = parts
        count = _int_or_none(count_raw)
        if not topic:
            errors.append(f"Spec line {line_no}: topic is empty.")
        elif difficulty.lower() not in QUESTION_DIFFICULTIES:
            errors.append(
                f"Spec line {line_no}: difficulty must be one of "
                + ", ".join(QUESTION_DIFFICULTIES) + "."
            )
        elif count is None or count <= 0:
            errors.append(
                f"Spec line {line_no}: count must be a positive "
                "whole number."
            )
        else:
            spec.append((topic, difficulty.lower(), count))
    if not spec and not errors:
        errors.append(
            "Give a paper spec: one topic|difficulty|count line "
            "per section."
        )
    return spec, errors


def _assemble_quiz(request):
    form_values = {
        key: (request.POST.get(key) or "")
        for key in (
            "title", "subject_id", "class_id", "term", "session",
            "seed", "time_limit_minutes", "max_attempts",
            "component_id", "spec",
        )
    }

    def fail(message):
        messages.error(request, message)
        return _render_quiz_list(
            request, status=400, form_values=form_values
        )

    title = form_values["title"].strip()
    if not title:
        return fail("Give the quiz a title.")
    if len(title) > 200:
        return fail("Quiz title must be 200 characters or fewer.")
    subject_id = _int_or_none(form_values["subject_id"])
    subject = (
        Subject.objects.filter(pk=subject_id).first()
        if subject_id is not None else None
    )
    if subject is None:
        return fail("Choose a subject for the quiz.")
    class_id = _int_or_none(form_values["class_id"])
    school_class = None
    if class_id is not None:
        if not services.can_access_class(_scope_user(request), class_id):
            return _forbidden_html()
        school_class = SchoolClass.objects.filter(pk=class_id).first()
        if school_class is None:
            return fail("That class does not exist.")
    elif services.teacher_scope_applies(_scope_user(request)):
        return fail(
            "Teacher scope is on: choose one of your assigned "
            "classes for the quiz."
        )
    term = services.normalise_term(form_values["term"])
    session = services.normalise_session(form_values["session"])
    if len(term) > 50 or len(session) > 20:
        return fail("Term/session labels are too long.")
    seed_raw = form_values["seed"].strip()
    seed = _int_or_none(seed_raw) if seed_raw else 0
    if seed is None:
        return fail("Seed must be a whole number.")
    time_raw = form_values["time_limit_minutes"].strip()
    time_limit = _int_or_none(time_raw) if time_raw else 0
    if time_limit is None or not 0 <= time_limit <= 720:
        return fail(
            "Time limit must be a whole number of minutes, "
            "0 (no limit) to 720."
        )
    attempts_raw = form_values["max_attempts"].strip()
    max_attempts = _int_or_none(attempts_raw) if attempts_raw else 1
    if max_attempts is None or max_attempts < 1:
        return fail("Maximum attempts must be at least 1.")
    component = None
    component_id = _int_or_none(form_values["component_id"])
    if component_id is not None:
        component = AssessmentComponent.objects.filter(
            pk=component_id
        ).first()
        if component is None:
            return fail("That CA component does not exist.")
    spec, spec_errors = _parse_spec(form_values["spec"])
    if spec_errors:
        for error in spec_errors:
            messages.error(request, error)
        return _render_quiz_list(
            request, status=400, form_values=form_values
        )
    pool = [
        row.to_core()
        for row in Question.objects.filter(
            subject=subject, is_active=True
        ).select_related("subject")
    ]
    try:
        paper = assemble_paper(pool, spec, seed, subject=subject.name)
    except InsufficientQuestionsError as exc:
        return fail(str(exc) + " Nothing was saved.")
    except ValueError as exc:
        return fail(str(exc))
    with transaction.atomic():
        quiz = Quiz.objects.create(
            title=title,
            subject=subject,
            school_class=school_class,
            term=term,
            session=session,
            seed=seed,
            time_limit_minutes=time_limit,
            max_attempts=max_attempts,
            component=component,
            created_by=request.user,
        )
        QuizQuestion.objects.bulk_create([
            QuizQuestion(
                quiz=quiz,
                question_id=core_question.id,
                order=order,
                qtype=core_question.qtype,
                marks=core_question.marks,
                correct_answer=normalise_answer_key(
                    core_question.qtype,
                    core_question.answer_key,
                    core_question.options,
                ),
            )
            for order, core_question in enumerate(
                paper.questions, start=1
            )
        ])
    services._write_audit(
        "quiz_created",
        actor=request.user,
        detail=(
            f"Quiz created: {title} ({subject.name}, "
            f"{session} {term}, seed {seed}, "
            f"{paper.question_count} questions, "
            f"{paper.total_marks:g} marks"
            + (f", class {school_class}" if school_class else "")
            + ")."
        ).replace("  ", " "),
    )
    messages.success(
        request,
        f"Quiz assembled: {paper.question_count} questions, "
        f"{paper.total_marks:g} marks. Online attempts are off "
        "until you enable them.",
    )
    return redirect("eduassess:quiz_detail", pk=quiz.pk)


def _can_apply_component(quiz, attempt, quiz_questions):
    if not quiz.component_id or attempt.component_applied_at:
        return False
    if attempt.total_score is None:
        return False
    if attempt.status == "marked":
        return True
    return attempt.status == "submitted" and not any(
        row.qtype != "mcq" for row in quiz_questions
    )


def _quiz_detail_context(request, quiz, issued_codes=()):
    quiz_questions = _quiz_questions(quiz)
    manual_rows = [
        row for row in quiz_questions if row.qtype != "mcq"
    ]
    attempts = list(
        quiz.attempts.select_related("student").order_by(
            "student__full_name", "id"
        )
    )
    attempt_rows = []
    for attempt in attempts:
        answers = attempt.answers if isinstance(
            attempt.answers, dict
        ) else {}
        manual_marks = attempt.manual_marks if isinstance(
            attempt.manual_marks, dict
        ) else {}
        attempt_rows.append({
            "attempt": attempt,
            "manual_rows": [
                {
                    "quiz_question": row,
                    "answer": answers.get(str(row.pk), ""),
                    "mark": manual_marks.get(str(row.pk), ""),
                }
                for row in manual_rows
            ],
            "needs_marking": bool(manual_rows) and attempt.status in (
                "submitted", "marked"
            ),
            "can_apply": _can_apply_component(
                quiz, attempt, quiz_questions
            ),
        })
    if quiz.school_class_id:
        students = Student.objects.filter(
            school_class_id=quiz.school_class_id, is_active=True
        )
    else:
        students = Student.objects.filter(is_active=True)
    return {
        "quiz": quiz,
        "quiz_questions": quiz_questions,
        "questions": quiz_questions,
        "total_marks": _total_marks(quiz_questions),
        "question_count": len(quiz_questions),
        "attempts": attempts,
        "attempt_rows": attempt_rows,
        "students": students.order_by("full_name", "student_id"),
        "issued_codes": list(issued_codes),
    }


def _render_quiz_detail(request, quiz, status=200, issued_codes=()):
    return render(
        request,
        "eduassess_django/quiz_detail.html",
        _quiz_detail_context(request, quiz, issued_codes=issued_codes),
        status=status,
    )


def _issue_attempt(request, quiz, student, total_marks):
    """Create one attempt + raw code, or None at the attempt cap.

    Expired attempts do not count toward ``max_attempts``. Only
    the code's SHA-256 hash is stored.
    """
    used = (
        quiz.attempts.filter(student=student)
        .exclude(status="expired").count()
    )
    if used >= quiz.max_attempts:
        return None
    for _attempt in range(10):
        code = _generate_code()
        code_hash = _code_hash(code)
        if QuizAttempt.objects.filter(
            access_code_hash=code_hash
        ).exists():
            continue
        QuizAttempt.objects.create(
            quiz=quiz,
            student=student,
            access_code_hash=code_hash,
            status="issued",
            max_score=total_marks,
            issued_by=request.user,
        )
        return code
    return None  # pragma: no cover - hash collisions are vanishing


@staff_required
def quiz_detail(request, pk):
    """GET/POST quizzes/<pk>/ -- staff detail, codes, online toggle."""
    quiz = _quiz_or_404(pk)
    if _quiz_scope_denied(request, quiz):
        return _forbidden_html()
    if request.method != "POST":
        return _render_quiz_detail(request, quiz)
    action = (request.POST.get("action") or "").strip()
    total_marks = _total_marks(_quiz_questions(quiz))
    if action == "toggle_online":
        quiz.is_online_enabled = not quiz.is_online_enabled
        quiz.save(update_fields=["is_online_enabled", "updated_at"])
        state = "enabled" if quiz.is_online_enabled else "disabled"
        services._write_audit(
            "quiz_online_toggled",
            actor=request.user,
            detail=(
                f"Online attempts {state} for quiz {quiz.title} "
                f"({quiz.subject.name})."
            ),
        )
        messages.success(
            request, f"Online attempts {state} for this quiz."
        )
        return redirect("eduassess:quiz_detail", pk=quiz.pk)
    if action == "issue_codes":
        if not quiz.school_class_id:
            messages.error(
                request,
                "This quiz has no class, so codes cannot be issued "
                "in bulk. Issue a code for one student instead.",
            )
            return _render_quiz_detail(request, quiz, status=400)
        students = Student.objects.filter(
            school_class_id=quiz.school_class_id, is_active=True
        ).order_by("full_name", "student_id")
        issued_codes = []
        skipped = 0
        for student in students:
            code = _issue_attempt(request, quiz, student, total_marks)
            if code is None:
                skipped += 1
            else:
                issued_codes.append((student, code))
        services._write_audit(
            "quiz_codes_issued",
            actor=request.user,
            detail=(
                f"Access codes issued for quiz {quiz.title} "
                f"({quiz.subject.name}): {len(issued_codes)} "
                f"issued, {skipped} student(s) skipped at the "
                f"{quiz.max_attempts}-attempt limit. Codes are "
                "shown once and never recorded."
            ),
        )
        messages.success(
            request,
            f"Issued {len(issued_codes)} access code(s)"
            + (
                f"; {skipped} student(s) skipped (already at the "
                "attempt limit)" if skipped else ""
            )
            + ". Copy the codes now -- they are shown only once.",
        )
        return _render_quiz_detail(
            request, quiz, issued_codes=issued_codes
        )
    if action == "issue_code":
        student_id = _int_or_none(request.POST.get("student_id"))
        student = (
            Student.objects.filter(pk=student_id).first()
            if student_id is not None else None
        )
        if student is None:
            messages.error(request, "Choose a student for the code.")
            return _render_quiz_detail(request, quiz, status=400)
        if not services.can_access_student(_scope_user(request), student):
            return _forbidden_html()
        code = _issue_attempt(request, quiz, student, total_marks)
        if code is None:
            messages.error(
                request,
                f"{student.full_name} already has "
                f"{quiz.max_attempts} non-expired attempt(s) for "
                "this quiz, so no new code was issued.",
            )
            return _render_quiz_detail(request, quiz, status=400)
        services._write_audit(
            "quiz_codes_issued",
            actor=request.user,
            student=student,
            detail=(
                f"Access code issued for quiz {quiz.title} "
                f"({quiz.subject.name}): 1 issued. The code is "
                "shown once and never recorded."
            ),
        )
        messages.success(
            request,
            "Access code issued. Copy it now -- it is shown only "
            "once.",
        )
        return _render_quiz_detail(
            request, quiz, issued_codes=[(student, code)]
        )
    messages.error(request, "Unknown quiz action.")
    return _render_quiz_detail(request, quiz, status=400)


def _paper_from_quiz(quiz, quiz_questions):
    """Core Paper from snapshotted rows (topic/difficulty runs)."""
    sections = []
    for row in quiz_questions:
        question = row.question
        core_question = BankQuestion(
            subject=quiz.subject.name,
            topic=question.topic,
            difficulty=question.difficulty,
            qtype=row.qtype,
            text=question.text,
            options=tuple(question.options or ()),
            answer_key=row.correct_answer,
            marks=row.marks,
            explanation=question.explanation,
            id=row.pk,
        )
        if sections and (
            sections[-1].topic == question.topic
            and sections[-1].difficulty == question.difficulty
        ):
            previous = sections.pop()
            sections.append(PaperSection(
                previous.topic,
                previous.difficulty,
                previous.questions + (core_question,),
            ))
        else:
            sections.append(PaperSection(
                question.topic, question.difficulty, (core_question,)
            ))
    return Paper(
        subject=quiz.subject.name,
        sections=tuple(sections),
        seed=quiz.seed,
    )


def _render_paper(request, pk, scheme, as_pdf):
    quiz = _quiz_or_404(pk)
    if _quiz_scope_denied(request, quiz):
        return _forbidden_html()
    paper = _paper_from_quiz(quiz, _quiz_questions(quiz))
    branding = _branding()
    if as_pdf:
        if scheme:
            body = render_marking_scheme_pdf(
                paper, title=quiz.title, branding=branding
            )
        else:
            instructions = (
                f"Time allowed: {quiz.time_limit_minutes} minutes."
                if quiz.time_limit_minutes else ""
            )
            body = render_question_paper_pdf(
                paper, title=quiz.title, branding=branding,
                instructions=instructions,
            )
        response = HttpResponse(body, content_type="application/pdf")
        kind = "scheme" if scheme else "paper"
        response["Content-Disposition"] = (
            f'attachment; filename="quiz-{quiz.pk}-{kind}.pdf"'
        )
        return response
    if scheme:
        body = render_marking_scheme_html(
            paper, title=quiz.title, branding=branding
        )
    else:
        instructions = (
            f"Time allowed: {quiz.time_limit_minutes} minutes."
            if quiz.time_limit_minutes else ""
        )
        body = render_question_paper_html(
            paper, title=quiz.title, branding=branding,
            instructions=instructions,
        )
    return HttpResponse(body, content_type="text/html; charset=utf-8")


@staff_required
def quiz_paper(request, pk):
    """GET quizzes/<pk>/paper/ -- printable paper (no answers)."""
    return _render_paper(request, pk, scheme=False, as_pdf=False)


@staff_required
def quiz_paper_pdf(request, pk):
    """GET quizzes/<pk>/paper.pdf -- same paper as PDF."""
    return _render_paper(request, pk, scheme=False, as_pdf=True)


@staff_required
def quiz_scheme(request, pk):
    """GET quizzes/<pk>/scheme/ -- staff-only marking scheme."""
    return _render_paper(request, pk, scheme=True, as_pdf=False)


@staff_required
def quiz_scheme_pdf(request, pk):
    """GET quizzes/<pk>/scheme.pdf -- same scheme as PDF."""
    return _render_paper(request, pk, scheme=True, as_pdf=True)


@staff_required
@require_POST
def quiz_attempt_mark(request, pk, attempt_id):
    """POST .../attempts/<id>/mark/ -- teacher marks short/essay."""
    quiz = _quiz_or_404(pk)
    if _quiz_scope_denied(request, quiz):
        return _forbidden_html()
    attempt = get_object_or_404(
        QuizAttempt.objects.select_related("student"),
        pk=attempt_id, quiz=quiz,
    )
    if attempt.status not in ("submitted", "marked"):
        messages.error(
            request,
            "Only a submitted attempt can be marked; this attempt "
            f"is {attempt.get_status_display().lower()}.",
        )
        return _render_quiz_detail(request, quiz, status=400)
    quiz_questions = _quiz_questions(quiz)
    manual_rows = [
        row for row in quiz_questions if row.qtype != "mcq"
    ]
    manual_marks = dict(attempt.manual_marks or {})
    errors = []
    for row in manual_rows:
        raw = (request.POST.get(f"mark_{row.pk}") or "").strip()
        if raw == "":
            continue  # blank = not marked (yet); keep any prior mark
        try:
            mark = float(raw)
            if not math.isfinite(mark):
                raise ValueError
        except ValueError:
            errors.append(
                f"Mark for question {row.order} must be a number."
            )
            continue
        if not 0 <= mark <= row.marks:
            errors.append(
                f"Mark for question {row.order} must be between 0 "
                f"and {row.marks:g}."
            )
            continue
        manual_marks[str(row.pk)] = round(mark, 2)
    if errors:
        for error in errors:
            messages.error(request, error)
        return _render_quiz_detail(request, quiz, status=400)
    marked_ids = {
        str(row.pk) for row in manual_rows
        if str(row.pk) in manual_marks
    }
    attempt.manual_marks = {
        str(row.pk): manual_marks[str(row.pk)]
        for row in manual_rows if str(row.pk) in manual_marks
    }
    attempt.manual_score = round(
        sum(attempt.manual_marks.values()), 2
    )
    attempt.max_score = _total_marks(quiz_questions)
    if len(marked_ids) == len(manual_rows):
        attempt.status = "marked"
        attempt.total_score = round(
            (attempt.auto_score or 0) + attempt.manual_score, 2
        )
    else:
        attempt.status = "submitted"
        attempt.total_score = None
    attempt.marked_by = request.user
    attempt.save(update_fields=[
        "manual_marks", "manual_score", "max_score", "status",
        "total_score", "marked_by", "updated_at",
    ])
    services._write_audit(
        "quiz_attempt_marked",
        actor=request.user,
        student=attempt.student,
        detail=(
            f"Quiz attempt marked: {quiz.title} "
            f"({quiz.subject.name}), manual score "
            f"{attempt.manual_score:g}, status {attempt.status}"
            + (
                f", total {attempt.total_score:g}/"
                f"{attempt.max_score:g}"
                if attempt.total_score is not None else ""
            )
            + "."
        ),
    )
    if attempt.status == "marked":
        messages.success(
            request,
            f"Attempt fully marked: {attempt.total_score:g}/"
            f"{attempt.max_score:g}.",
        )
    else:
        messages.success(
            request,
            "Marks saved. The attempt stays submitted until every "
            "short/essay question is marked.",
        )
    return redirect("eduassess:quiz_detail", pk=quiz.pk)


@staff_required
@require_POST
def quiz_attempt_apply(request, pk, attempt_id):
    """POST .../attempts/<id>/apply-component/ -- write CA score."""
    quiz = _quiz_or_404(pk)
    if _quiz_scope_denied(request, quiz):
        return _forbidden_html()
    attempt = get_object_or_404(
        QuizAttempt.objects.select_related("student"),
        pk=attempt_id, quiz=quiz,
    )
    quiz_questions = _quiz_questions(quiz)

    def fail(message):
        messages.error(request, message)
        return _render_quiz_detail(request, quiz, status=400)

    if not quiz.component_id:
        return fail(
            "This quiz has no CA component configured, so its "
            "scores cannot be applied to one."
        )
    if attempt.component_applied_at:
        return fail(
            "This attempt's score was already applied to "
            f"{quiz.component.name}; it is not applied twice."
        )
    if not _can_apply_component(quiz, attempt, quiz_questions):
        return fail(
            "Only a fully marked attempt can be applied to a CA "
            f"component; this attempt is "
            f"{attempt.get_status_display().lower()}."
        )
    max_score = attempt.max_score or _total_marks(quiz_questions)
    if max_score <= 0:
        return fail("This quiz has no marks to apply.")
    score = round(
        attempt.total_score / max_score * quiz.component.max_score, 2
    )
    with transaction.atomic():
        ComponentScore.objects.update_or_create(
            student=attempt.student,
            subject=quiz.subject,
            component=quiz.component,
            term=quiz.term,
            session=quiz.session,
            defaults={"score": score},
        )
        attempt.component_applied_at = timezone.now()
        attempt.component_applied_by = request.user
        attempt.save(update_fields=[
            "component_applied_at", "component_applied_by",
            "updated_at",
        ])
    services._write_audit(
        "quiz_score_applied_to_component",
        actor=request.user,
        student=attempt.student,
        detail=(
            f"Quiz score applied to CA component: {quiz.title} "
            f"({quiz.subject.name}, {quiz.session} {quiz.term}) "
            f"total {attempt.total_score:g}/{max_score:g} recorded "
            f"as {score:g}/{quiz.component.max_score:g} for "
            f"component {quiz.component.name}."
        ).replace("  ", " "),
    )
    messages.success(
        request,
        f"Recorded {score:g}/{quiz.component.max_score:g} for "
        f"{quiz.component.name} ({quiz.subject.name}, "
        f"{quiz.session} {quiz.term}).".replace("  ", " "),
    )
    return redirect("eduassess:quiz_detail", pk=quiz.pk)


# ---------------------------------------------------------------------------
# Public online attempt (code is the only credential)
# ---------------------------------------------------------------------------

def _attempt_headers(response):
    # The URL itself is the credential: keep it out of caches,
    # search indexes and Referer headers (as guardian links).
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    return response


def _attempt_404():
    return _attempt_headers(HttpResponse(
        "Not found.", status=404,
        content_type="text/plain; charset=utf-8",
    ))


def _safe_attempt_questions(quiz_questions):
    """Question dicts for the student page -- never any answers."""
    safe = []
    for row in quiz_questions:
        safe.append({
            "id": row.pk,
            "order": row.order,
            "qtype": row.qtype,
            "text": row.question.text,
            "marks": row.marks,
            "field_name": f"q_{row.pk}",
            "options": [
                {"letter": _LETTERS[index], "text": option}
                for index, option in enumerate(
                    row.question.options or ()
                )
            ],
        })
    return safe


def _render_attempt(request, attempt, quiz_questions, status=200):
    quiz = attempt.quiz
    context = _branding_context()
    context.update({
        "attempt": attempt,
        "quiz": quiz,
        "student": attempt.student,
        "status": attempt.status,
        "questions": (
            _safe_attempt_questions(quiz_questions)
            if attempt.status == "in_progress" else []
        ),
        "question_count": len(quiz_questions),
        "total_marks": _total_marks(quiz_questions),
        "deadline_at": attempt.deadline_at,
    })
    return _attempt_headers(render(
        request,
        "eduassess_django/quiz_attempt.html",
        context,
        status=status,
    ))


def _expire_attempt(attempt):
    attempt.status = "expired"
    attempt.save(update_fields=["status", "updated_at"])


def _deadline_passed(attempt):
    return (
        attempt.deadline_at is not None
        and timezone.now() > attempt.deadline_at
    )


def quiz_attempt(request, code):
    """GET/POST quiz/<code>/ -- public, rate-limited, generic 404s."""
    result = ratelimit.check_rate_limit(
        request, "quiz_attempt",
        *ratelimit.rate_limit_for("EDUASSESS_RATE_LIMIT_QUIZ"),
    )
    if not result.allowed:
        response = HttpResponse(
            "Too many requests. Please try again later.",
            status=429,
            content_type="text/plain; charset=utf-8",
        )
        response["Retry-After"] = str(result.retry_after)
        return _attempt_headers(response)
    canonical_code = code.strip().upper()
    attempt = (
        QuizAttempt.objects.select_related(
            "quiz", "quiz__subject", "student"
        )
        .filter(access_code_hash=_code_hash(canonical_code))
        .first()
    )
    if attempt is None or not attempt.quiz.is_online_enabled:
        return _attempt_404()
    quiz = attempt.quiz
    quiz_questions = _quiz_questions(quiz)

    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "start" and attempt.status == "issued":
            now = timezone.now()
            attempt.started_at = now
            attempt.deadline_at = (
                now + timedelta(minutes=quiz.time_limit_minutes)
                if quiz.time_limit_minutes else None
            )
            attempt.status = "in_progress"
            attempt.max_score = _total_marks(quiz_questions)
            attempt.save(update_fields=[
                "started_at", "deadline_at", "status", "max_score",
                "updated_at",
            ])
            return _attempt_headers(redirect(
                "eduassess:quiz_attempt", code=canonical_code
            ))
        if action == "submit" and attempt.status == "in_progress":
            if _deadline_passed(attempt):
                _expire_attempt(attempt)
                messages.error(
                    request,
                    "The time limit for this quiz has passed, so "
                    "the attempt expired and the answers were not "
                    "marked.",
                )
                return _render_attempt(request, attempt, quiz_questions)
            answers = {}
            for row in quiz_questions:
                value = (
                    request.POST.get(f"q_{row.pk}") or ""
                ).strip()
                if row.qtype == "mcq":
                    value = value.upper()
                answers[str(row.pk)] = value
            core_questions = [
                BankQuestion(
                    subject=quiz.subject.name,
                    topic=row.question.topic,
                    difficulty=row.question.difficulty,
                    qtype=row.qtype,
                    text=row.question.text,
                    options=tuple(row.question.options or ()),
                    answer_key=row.correct_answer,
                    marks=row.marks,
                    id=row.pk,
                )
                for row in quiz_questions
            ]
            auto_score, _mcq_max, _detail = mark_mcq(
                core_questions,
                {row.pk: answers[str(row.pk)] for row in quiz_questions},
            )
            has_manual = any(
                row.qtype != "mcq" for row in quiz_questions
            )
            attempt.answers = answers
            attempt.auto_score = auto_score
            attempt.max_score = _total_marks(quiz_questions)
            attempt.submitted_at = timezone.now()
            if has_manual:
                attempt.status = "submitted"
                attempt.total_score = None
            else:
                attempt.status = "marked"
                attempt.total_score = auto_score
            attempt.save(update_fields=[
                "answers", "auto_score", "max_score", "submitted_at",
                "status", "total_score", "updated_at",
            ])
            services._write_audit(
                "quiz_attempt_submitted",
                actor=None,
                student=attempt.student,
                detail=(
                    f"Quiz attempt submitted online: {quiz.title} "
                    f"({quiz.subject.name}), auto score "
                    f"{auto_score:g}/{attempt.max_score:g}, status "
                    f"{attempt.status}."
                ),
            )
            return _render_attempt(request, attempt, quiz_questions)
        # Any other POST (restart/resubmit of a finished attempt,
        # unknown action): fall through to the status/questions
        # page below without changing anything.

    if attempt.status == "in_progress" and _deadline_passed(attempt):
        _expire_attempt(attempt)
    return _render_attempt(request, attempt, quiz_questions)


# ---------------------------------------------------------------------------
# Result SMS text (staff; generation only, nothing is sent)
# ---------------------------------------------------------------------------

def _sms_data(request, class_id, term, session, include_position):
    """(rows, skipped_no_scores, class_size) for one class/period."""
    if class_id is None:
        return [], 0, 0
    if SchoolClass.objects.filter(pk=class_id).first() is None:
        raise Http404("class not found")
    ranked = services.ranked_results(
        term, school_class_id=class_id, session=session,
        user=_scope_user(request),
    )
    with_subjects = [result for result in ranked if result.subjects]
    skipped = len(ranked) - len(with_subjects)
    class_size = len(with_subjects)
    branding = _branding()
    school_name = branding.name if branding is not None else ""
    term_label = f"{session} {term}".strip()
    rows = []
    for result in with_subjects:
        try:
            code = _verification_code(result, term, session) or ""
        except Exception:
            code = ""
        sms = format_result_sms(
            result.name,
            result.average,
            position=result.position if include_position else None,
            class_size=class_size if include_position else None,
            term=term_label,
            school_name=school_name,
            verification_code=code,
        )
        rows.append({
            "student_id": result.student_id,
            "name": result.name,
            "average": result.average,
            "position": result.position,
            "sms": sms,
            "text": sms.text,
            "segments": sms.segments,
            "encoding": sms.encoding,
            "warnings": sms.warnings,
        })
    return rows, skipped, class_size


def _sms_params(request):
    term, session, class_id = _filters(request)
    include_position = (
        (request.GET.get("position") or "").strip().lower()
        in ("1", "true", "yes", "on")
    )
    return term, session, class_id, include_position


def _sms_query(term, session, class_id, include_position):
    params = {"term": term, "class_id": class_id}
    if session:
        params["session"] = session
    if include_position:
        params["position"] = "1"
    return urlencode(params)


@staff_required
def sms_results(request):
    """GET sms-results/ -- SMS text preview for one class/period."""
    term, session, class_id, include_position = _sms_params(request)
    if class_id is not None and not services.can_access_class(
        _scope_user(request), class_id
    ):
        return _forbidden_html()
    rows, skipped, class_size = _sms_data(
        request, class_id, term, session, include_position
    )
    return render(
        request,
        "eduassess_django/sms_results.html",
        {
            "term": term,
            "session": session,
            "classes": services.scoped_classes_qs(_scope_user(request)),
            "selected_class_id": class_id,
            "include_position": include_position,
            "rows": rows,
            "skipped_no_scores": skipped,
            "class_size": class_size,
            "csv_query": (
                _sms_query(term, session, class_id, include_position)
                if class_id is not None else ""
            ),
        },
    )


@staff_required
def sms_results_csv(request):
    """GET sms-results.csv -- bulk CSV for the school's provider."""
    term, session, class_id, include_position = _sms_params(request)
    if class_id is None:
        return HttpResponse(
            "Choose a class (class_id) for the result SMS export.",
            status=400, content_type="text/plain; charset=utf-8",
        )
    if not services.can_access_class(_scope_user(request), class_id):
        return _forbidden_html()
    rows, skipped, _class_size = _sms_data(
        request, class_id, term, session, include_position
    )
    school_class = SchoolClass.objects.get(pk=class_id)
    services._write_audit(
        "sms_results_exported",
        actor=request.user,
        detail=(
            f"Result SMS CSV exported for {school_class} "
            f"({session} {term}): {len(rows)} message(s), "
            f"{skipped} student(s) skipped with no scores. "
            "Nothing was sent; the phone column is blank for the "
            "school's own provider."
        ).replace("  ", " "),
    )
    response = HttpResponse(
        result_sms_csv(rows),
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = (
        'attachment; filename="sms-results.csv"'
    )
    return response
