"""Staff-only views for the EduAssess Django layer.

Every view requires a logged-in staff user: student scores and report
comments are not public data. HTML views redirect anonymous users to
the login page and return 403 for logged-in non-staff users. The JSON
API (``api_*`` views) never redirects: anonymous and non-staff callers
both get a ``403`` JSON error, which is easier for API clients to
handle than an HTML login page. State changes are POST-only and
CSRF-protected by Django's middleware plus ``{% csrf_token %}`` in the
templates. No raw SQL is used anywhere; grading/AI rules come from the
``eduassess`` core via ``services``.
"""
from functools import wraps
import inspect

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from eduassess.ai import AIError
from eduassess.csv_io import import_students_csv
from eduassess.report import render_report_card_html

from . import services
from .forms import (
    AttendanceForm, CommentDecisionForm, CSVImportForm, DomainRatingForm,
    GenerateCommentForm, PromotionFinalizeForm, RemarkForm,
)
from .models import (
    Attendance, CommentApproval, DomainRating, PromotionDecision, Remark,
    SchoolClass, Student,
)


def staff_required(view_func):
    """Require an authenticated staff user (login redirect, else 403)."""

    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise PermissionDenied("EduAssess views are for school staff only.")
        return view_func(request, *args, **kwargs)

    return _wrapped


def _term_from(request, source="GET"):
    data = request.GET if source == "GET" else request.POST
    return services.normalise_term(data.get("term"))


def _session_from(request, source="GET"):
    data = request.GET if source == "GET" else request.POST
    return services.normalise_session(data.get("session"))


def _filters(request, source="GET"):
    """(term, session, class_id) from GET/POST; class_id is int or None."""
    data = request.GET if source == "GET" else request.POST
    raw_class_id = (data.get("class_id") or "").strip()
    class_id = int(raw_class_id) if raw_class_id.isdigit() else None
    return _term_from(request, source), _session_from(request, source), class_id


def _period_query(term, session=""):
    from urllib.parse import urlencode

    params = {"term": term}
    if session:
        params["session"] = session
    return "?" + urlencode(params)


@staff_required
def results_list(request):
    """Ranked results for a term, optionally filtered to one class."""
    term, session, class_id = _filters(request)
    results = services.ranked_results(
        term, school_class_id=class_id, session=session
    )
    pk_by_student_id = dict(
        Student.objects.filter(
            student_id__in=[r.student_id for r in results]
        ).values_list("student_id", "pk")
    )
    rows = [
        {"result": r, "pk": pk_by_student_id.get(r.student_id)} for r in results
    ]
    return render(
        request,
        "eduassess_django/results.html",
        {
            "term": term,
            "session": session,
            "results": results,
            "rows": rows,
            "summary": services.summarise(results),
            "classes": SchoolClass.objects.all(),
            "selected_class_id": class_id,
        },
    )


@staff_required
def student_detail(request, pk):
    """One student's scores, result and comment-approval history."""
    student = get_object_or_404(
        Student.objects.select_related("school_class"), pk=pk
    )
    term, session, _class_id = _filters(request)
    result = services.result_for_student(student, term, session=session)
    scores = (
        student.scores.filter(term=term, session=session)
        .select_related("subject")
        .order_by("subject__name")
    )
    comments = student.comment_approvals.filter(
        term=term, session=session
    ).select_related("teacher")
    return render(
        request,
        "eduassess_django/student_detail.html",
        {
            "student": student,
            "term": term,
            "session": session,
            "result": result,
            "scores": scores,
            "comments": comments,
            "generate_form": GenerateCommentForm(
                initial={"term": term, "session": session}
            ),
        },
    )


@staff_required
def csv_import(request):
    """Import students/scores from an uploaded core-format CSV."""
    if request.method == "POST":
        form = CSVImportForm(request.POST, request.FILES)
        if form.is_valid():
            term = form.cleaned_data["term"]
            session = form.cleaned_data.get("session", "")
            try:
                text = services.decode_csv_upload(form.cleaned_data["csv_file"].read())
                if form.cleaned_data.get("dry_run"):
                    report = services.dry_run_csv(text)
                    return render(
                        request,
                        "eduassess_django/import.html",
                        {"form": form, "dry_run_report": report},
                    )
                core_students = import_students_csv(text)
                counts = services.import_core_students(
                    core_students, term=term, actor=request.user, session=session
                )
            except ValueError as exc:
                form.add_error("csv_file", str(exc))
            else:
                # Redirect to the period actually imported when the CSV
                # carried a single term/session of its own.
                periods = {
                    (services.normalise_session(getattr(s, "session", "") or session),
                     services.normalise_term(getattr(s, "term", "") or term))
                    for s in core_students
                }
                if len(periods) == 1:
                    session, term = periods.pop()
                messages.success(
                    request,
                    "Imported {scores} score(s) for {students} student(s) "
                    "({term}).".format(term=term, **counts),
                )
                return redirect(f"{_results_url()}{_period_query(term, session)}")
    else:
        form = CSVImportForm(initial={"term": _term_from(request), "session": _session_from(request)})
    return render(request, "eduassess_django/import.html", {"form": form})


def _results_url():
    from django.urls import reverse

    return reverse("eduassess:results")


@staff_required
@require_POST
def generate_comment(request, pk):
    """Generate a pending AI comment suggestion for a student."""
    student = get_object_or_404(Student, pk=pk)
    form = GenerateCommentForm(request.POST)
    style = language = None
    if form.is_valid():
        term = form.cleaned_data["term"]
        session = form.cleaned_data.get("session", "")
        style = form.cleaned_data.get("style") or None
        language = form.cleaned_data.get("language") or None
    else:
        term = _term_from(request, "POST")
        session = _session_from(request, "POST")
    try:
        approval = services.create_comment_suggestion(
            student, term=term, actor=request.user, session=session,
            style=style, language=language,
        )
    except AIError as exc:
        # Honest reason code, no stack trace, no fake comment.
        messages.error(
            request,
            f"Could not generate a comment [{exc.code}]: {exc}",
        )
    except ValueError as exc:
        messages.error(request, f"Could not generate a comment: {exc}")
    else:
        messages.success(
            request,
            f"Comment suggestion created via {approval.provider} provider. "
            "It is pending your approval and will not print until approved.",
        )
    return redirect(f"{_student_url(student)}{_period_query(term, session)}")


def _student_url(student):
    from django.urls import reverse

    return reverse("eduassess:student_detail", kwargs={"pk": student.pk})


def _decide(request, approval_id, action):
    approval = get_object_or_404(
        CommentApproval.objects.select_related("student"), pk=approval_id
    )
    edited_text = None
    if action == services.ACTION_EDIT:
        form = CommentDecisionForm(
            {"action": action, "edited_text": request.POST.get("edited_text", "")}
        )
        if not form.is_valid():
            messages.error(
                request,
                "Edited comment text must not be empty.",
            )
            return redirect(f"{_student_url(approval.student)}{_period_query(approval.term, approval.session)}")
        edited_text = form.cleaned_data["edited_text"]
    try:
        services.apply_comment_decision(
            approval, action, teacher=request.user, edited_text=edited_text
        )
    except (ValueError, PermissionError) as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Comment {approval.status}.")
    return redirect(f"{_student_url(approval.student)}{_period_query(approval.term, approval.session)}")


@staff_required
@require_POST
def approve_comment(request, approval_id):
    """Approve a pending suggestion exactly as written."""
    return _decide(request, approval_id, services.ACTION_APPROVE)


@staff_required
@require_POST
def edit_comment(request, approval_id):
    """Edit a pending suggestion and approve the edited text."""
    return _decide(request, approval_id, services.ACTION_EDIT)


@staff_required
@require_POST
def reject_comment(request, approval_id):
    """Reject a pending suggestion; it will never print."""
    return _decide(request, approval_id, services.ACTION_REJECT)


def _school_name():
    return getattr(settings, "EDUASSESS_SCHOOL_NAME", "School")


@staff_required
def report_card_html(request, pk):
    """Print-ready HTML report card (approved comment only, if any)."""
    student = get_object_or_404(Student, pk=pk)
    term, session, _class_id = _filters(request)
    result, workflow = services.report_workflow(student, term, session=session)
    extras = services.report_extras(student, term, session)
    html = render_report_card_html(
        result, workflow, school_name=_school_name(), extras=extras
    )
    return HttpResponse(html, content_type="text/html; charset=utf-8")


@staff_required
def report_card_pdf(request, pk):
    """PDF report card via the optional core PDF renderer.

    ``eduassess.pdf_report.render_report_card_pdf`` is an optional
    core module. When it is not installed/available this view says so
    plainly (HTTP 503) and points staff at the HTML report card
    instead of pretending a PDF exists.
    """
    student = get_object_or_404(Student, pk=pk)
    term, session, _class_id = _filters(request)
    result, workflow = services.report_workflow(student, term, session=session)
    try:
        from eduassess.pdf_report import render_report_card_pdf
    except ImportError:
        return HttpResponse(
            "PDF report cards are not available in this installation "
            "(eduassess.pdf_report is missing). Use the HTML report "
            "card and print/save it as PDF from your browser instead.",
            status=503,
            content_type="text/plain; charset=utf-8",
        )
    extras = services.report_extras(student, term, session)
    pdf = _call_pdf_renderer(
        render_report_card_pdf, result, workflow, term, session, extras=extras
    )
    if isinstance(pdf, str):
        pdf = pdf.encode("utf-8")
    response = HttpResponse(pdf, content_type="application/pdf")
    period = f"{session}-{term}" if session else term
    filename = f"report-card-{student.student_id}-{period}.pdf".replace(" ", "-").replace("/", "-")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _call_pdf_renderer(renderer, result, workflow, term="", session="", extras=None):
    """Call the core PDF renderer with the arguments it accepts."""
    params = inspect.signature(renderer).parameters
    kwargs = {}
    if "school_name" in params:
        kwargs["school_name"] = _school_name()
    if "term" in params:
        kwargs["term"] = term
    if "session" in params:
        kwargs["session"] = session
    if "extras" in params and extras is not None:
        kwargs["extras"] = extras
    if "workflow" in params or len(params) >= 2:
        return renderer(result, workflow, **kwargs)
    return renderer(result, **kwargs)


# ---------------------------------------------------------------------------
# Broadsheet / analytics pages, bulk ZIP download, and the JSON API (v0.3)
# ---------------------------------------------------------------------------

def _filter_context(request):
    term, session, class_id = _filters(request)
    return {
        "term": term,
        "session": session,
        "classes": SchoolClass.objects.all(),
        "selected_class_id": class_id,
    }, (term, session, class_id)


@staff_required
def broadsheet_page(request):
    """Class broadsheet: every student's subject totals/grades/position."""
    context, (term, session, class_id) = _filter_context(request)
    results = services.ranked_results(
        term, school_class_id=class_id, session=session
    )
    try:
        sheet = services.get_broadsheet(results)
    except ImportError:
        return HttpResponse(
            "Broadsheet is not available in this installation "
            "(eduassess.broadsheet is missing).",
            status=503,
            content_type="text/plain; charset=utf-8",
        )
    subjects = list(sheet.get("subjects", []))
    rows = []
    for row in sheet.get("rows", []):
        scores = row.get("scores", {}) or {}
        grades = row.get("grades", {}) or {}
        rows.append({
            "row": row,
            "cells": [
                {"score": scores.get(subject), "grade": grades.get(subject, "")}
                for subject in subjects
            ],
        })
    context.update({"subjects": subjects, "rows": rows})
    return render(request, "eduassess_django/broadsheet.html", context)


@staff_required
def analytics_page(request):
    """Per-subject analytics: mean/median/pass rate/grade distribution."""
    context, (term, session, class_id) = _filter_context(request)
    results = services.ranked_results(
        term, school_class_id=class_id, session=session
    )
    try:
        analytics = services.get_subject_analytics(results)
    except ImportError:
        return HttpResponse(
            "Analytics is not available in this installation "
            "(eduassess.broadsheet is missing).",
            status=503,
            content_type="text/plain; charset=utf-8",
        )
    rows = []
    for subject in sorted(analytics):
        stats = dict(analytics[subject] or {})
        distribution = stats.get("distribution") or {}
        stats["subject"] = subject
        stats["distribution_items"] = sorted(distribution.items())
        rows.append(stats)
    context.update({"analytics_rows": rows})
    return render(request, "eduassess_django/analytics.html", context)


@staff_required
@require_POST
def bulk_report_zip(request):
    """Download a ZIP of report-card PDFs (approved comments only).

    POST-only with CSRF (form on the broadsheet page). Students without
    a teacher-approved comment get no PDF; the core lists them in the
    manifest inside the ZIP instead.
    """
    term, session, class_id = _filters(request, "POST")
    try:
        zip_bytes, _manifest = services.build_bulk_zip(
            term, session=session, school_class_id=class_id,
            school_name=_school_name(),
        )
    except ImportError:
        return HttpResponse(
            "Bulk report download is not available in this installation "
            "(eduassess.bulk is missing).",
            status=503,
            content_type="text/plain; charset=utf-8",
        )
    period = f"{session}-{term}" if session else term
    filename = f"report-cards-{period}.zip".replace(" ", "-").replace("/", "-")
    response = HttpResponse(zip_bytes, content_type="application/zip")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def api_staff_required(view_func):
    """JSON API gate: anonymous and non-staff callers get 403 JSON.

    Unlike the HTML views there is no redirect to a login page; API
    clients authenticate with the same session cookie as the staff
    pages and receive ``{"error": ...}`` on failure.
    """

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        user = getattr(request, "user", None)
        if user is None or not user.is_authenticated:
            return JsonResponse(
                {"error": "authentication required"}, status=403
            )
        if not user.is_staff:
            return JsonResponse(
                {"error": "staff access required"}, status=403
            )
        return view_func(request, *args, **kwargs)

    return _wrapped


def _api_results(request):
    term, session, class_id = _filters(request)
    results = services.ranked_results(
        term, school_class_id=class_id, session=session
    )
    return term, session, class_id, results


@api_staff_required
def api_results(request):
    """GET api/results/?term=&session=&class_id= -- ranked results JSON."""
    term, session, class_id, results = _api_results(request)
    return JsonResponse({
        "term": term,
        "session": session,
        "class_id": class_id,
        "summary": services.summarise(results),
        "results": [
            services.result_to_dict(r, term=term, session=session)
            for r in results
        ],
    })


@api_staff_required
def api_broadsheet(request):
    """GET api/broadsheet/?term=&session=&class_id= -- broadsheet JSON."""
    term, session, class_id, results = _api_results(request)
    try:
        sheet = services.get_broadsheet(results)
    except ImportError:
        return JsonResponse(
            {"error": "broadsheet is not available in this installation"},
            status=503,
        )
    return JsonResponse({
        "term": term, "session": session, "class_id": class_id,
        "broadsheet": sheet,
    })


@api_staff_required
def api_analytics(request):
    """GET api/analytics/?term=&session=&class_id= -- subject analytics JSON."""
    term, session, class_id, results = _api_results(request)
    try:
        analytics = services.get_subject_analytics(results)
    except ImportError:
        return JsonResponse(
            {"error": "analytics is not available in this installation"},
            status=503,
        )
    return JsonResponse({
        "term": term, "session": session, "class_id": class_id,
        "analytics": analytics,
    })


# ---------------------------------------------------------------------------
# v0.4: report-card data entry, transcript, promotion, API additions
# ---------------------------------------------------------------------------

@staff_required
def report_data(request, pk):
    """Enter attendance, domain ratings, remarks; compute/finalize promotion.

    One page, POST actions: ``attendance``, ``domain_rating``,
    ``remark``, ``compute_promotion``, ``finalize_promotion``. All
    state changes are POST + CSRF; promotion finalization is
    approver-gated when the host enables it (see services).
    """
    student = get_object_or_404(
        Student.objects.select_related("school_class"), pk=pk
    )
    term, session, _class_id = _filters(request)
    if request.method == "POST":
        action = request.POST.get("action", "")
        term = _term_from(request, "POST")
        session = _session_from(request, "POST")
        try:
            if action == "attendance":
                form = AttendanceForm(request.POST)
                if not form.is_valid():
                    raise ValueError(_form_error_text(form))
                data = form.cleaned_data
                Attendance.objects.update_or_create(
                    student=student, term=data["term"],
                    session=data["session"],
                    defaults={
                        "days_present": data["days_present"],
                        "days_absent": data["days_absent"],
                        "total_days": data["total_days"],
                        "recorded_by": request.user,
                    },
                )
                messages.success(request, "Attendance saved.")
            elif action == "domain_rating":
                form = DomainRatingForm(request.POST)
                if not form.is_valid():
                    raise ValueError(_form_error_text(form))
                data = form.cleaned_data
                DomainRating.objects.update_or_create(
                    student=student, term=data["term"],
                    session=data["session"], domain=data["domain"],
                    trait=data["trait"],
                    defaults={"rating": data["rating"],
                              "rated_by": request.user},
                )
                messages.success(request, "Domain rating saved.")
            elif action == "remark":
                form = RemarkForm(request.POST)
                if not form.is_valid():
                    raise ValueError(_form_error_text(form))
                data = form.cleaned_data
                Remark.objects.update_or_create(
                    student=student, term=data["term"],
                    session=data["session"], role=data["role"],
                    defaults={
                        "text": data["text"],
                        "author": request.user,
                        "author_label": data["author_label"],
                    },
                )
                messages.success(request, "Remark saved.")
            elif action == "compute_promotion":
                row = services.compute_promotion(
                    student, term, session=session, actor=request.user
                )
                messages.success(
                    request,
                    f"Promotion computed: {row.decision} "
                    f"({'finalized' if row.finalized else 'draft, not finalized'}).",
                )
            elif action == "finalize_promotion":
                form = PromotionFinalizeForm(request.POST)
                if not form.is_valid():
                    raise ValueError(_form_error_text(form))
                row = get_object_or_404(
                    PromotionDecision, student=student,
                    term=term, session=session,
                )
                services.finalize_promotion(
                    row, request.user,
                    override_decision=form.cleaned_data["override_decision"] or None,
                    note=form.cleaned_data["note"],
                )
                messages.success(request, f"Promotion finalized: {row.decision}.")
            else:
                messages.error(request, f"Unknown action: {action!r}")
        except (ValueError, PermissionError) as exc:
            messages.error(request, str(exc))
        return redirect(
            f"{_report_data_url(student)}{_period_query(term, session)}"
        )

    initial = {"term": term, "session": session}
    context = {
        "student": student,
        "term": term,
        "session": session,
        "extras": services.report_extras(student, term, session),
        "attendance": Attendance.objects.filter(
            student=student, term=term, session=session
        ).first(),
        "ratings": DomainRating.objects.filter(
            student=student, term=term, session=session
        ),
        "remarks": Remark.objects.filter(
            student=student, term=term, session=session
        ),
        "promotion": PromotionDecision.objects.filter(
            student=student, term=term, session=session
        ).first(),
        "attendance_form": AttendanceForm(initial=initial),
        "domain_form": DomainRatingForm(initial=initial),
        "remark_form": RemarkForm(initial=initial),
        "finalize_form": PromotionFinalizeForm(),
        "domain_config": services.domain_config(),
    }
    return render(request, "eduassess_django/report_data.html", context)


def _report_data_url(student):
    from django.urls import reverse

    return reverse("eduassess:report_data", kwargs={"pk": student.pk})


def _form_error_text(form):
    parts = []
    for field, errors in form.errors.items():
        for error in errors:
            parts.append(f"{field}: {error}")
    return "; ".join(parts) or "invalid form"


@staff_required
def transcript_page(request, pk):
    """Cumulative transcript page across all recorded terms/sessions."""
    student = get_object_or_404(Student, pk=pk)
    transcript = services.transcript_for_student(student)
    return render(
        request,
        "eduassess_django/transcript.html",
        {"student": student, "transcript": transcript},
    )


@staff_required
def transcript_pdf(request, pk):
    student = get_object_or_404(Student, pk=pk)
    from eduassess.transcript import render_transcript_pdf

    pdf = render_transcript_pdf(
        services.transcript_for_student(student), school_name=_school_name()
    )
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="transcript-{student.student_id}.pdf"'
    )
    return response


@staff_required
def transcript_csv(request, pk):
    student = get_object_or_404(Student, pk=pk)
    from eduassess.transcript import export_transcript_csv

    text = export_transcript_csv(services.transcript_for_student(student))
    response = HttpResponse(text, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="transcript-{student.student_id}.csv"'
    )
    return response


@api_staff_required
def api_transcript(request, pk):
    """GET api/transcript/<pk>/ -- cumulative transcript JSON."""
    student = get_object_or_404(Student, pk=pk)
    transcript = services.transcript_for_student(student)
    return JsonResponse({"transcript": transcript.to_dict()})


@api_staff_required
def api_promotions(request):
    """GET api/promotions/?term=&session=&class_id= -- decisions JSON."""
    term, session, class_id = _filters(request)
    return JsonResponse({
        "term": term,
        "session": session,
        "class_id": class_id,
        "promotions": services.promotion_list(
            term, session=session, school_class_id=class_id
        ),
    })


@api_staff_required
@require_POST
def api_generate_comment(request, pk):
    """POST api/students/<pk>/generate-comment/ -- pending suggestion JSON.

    AI failures return HTTP 503 with a stable reason ``code``
    (not_configured/auth/rate_limit/timeout/invalid_response/
    monthly_cap_exceeded) and no stack trace. Success is 201 with the
    pending suggestion's provenance; it still needs teacher approval
    before it can print.
    """
    student = get_object_or_404(Student, pk=pk)
    term = _term_from(request, "POST")
    session = _session_from(request, "POST")
    style = (request.POST.get("style") or "").strip() or None
    language = (request.POST.get("language") or "").strip() or None
    try:
        approval = services.create_comment_suggestion(
            student, term=term, actor=request.user, session=session,
            style=style, language=language,
        )
    except AIError as exc:
        return JsonResponse(
            {"error": str(exc), "code": exc.code}, status=503
        )
    except ValueError as exc:
        return JsonResponse({"error": str(exc), "code": "invalid_request"},
                            status=400)
    return JsonResponse({
        "id": approval.pk,
        "student_id": student.student_id,
        "term": approval.term,
        "session": approval.session,
        "status": approval.status,
        "provider": approval.provider,
        "prompt_version": approval.prompt_version,
        "style": approval.style,
        "language": approval.language,
        "usage": approval.usage,
        "suggestion_text": approval.suggestion_text,
    }, status=201)


@api_staff_required
def api_ai_usage(request):
    """GET api/ai-usage/ -- this month's calls/cap/reported usage JSON."""
    try:
        summary = services.ai_usage_summary()
    except ValueError as exc:
        return JsonResponse({"error": str(exc), "code": "invalid_request"},
                            status=400)
    return JsonResponse({"ai_usage": summary})
