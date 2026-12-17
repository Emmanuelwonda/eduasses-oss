"""Staff-only views for the EduAssess Django layer.

Every view requires a logged-in staff user: student scores and report
comments are not public data. State changes are POST-only and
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
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from eduassess.ai import AINotConfigured, InvalidAIOutput
from eduassess.csv_io import import_students_csv
from eduassess.report import render_report_card_html

from . import services
from .forms import CommentDecisionForm, CSVImportForm, GenerateCommentForm
from .models import CommentApproval, SchoolClass, Student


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


@staff_required
def results_list(request):
    """Ranked results for a term, optionally filtered to one class."""
    term = _term_from(request)
    class_id = request.GET.get("class_id") or None
    results = services.ranked_results(term, school_class_id=class_id)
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
            "results": results,
            "rows": rows,
            "summary": services.summarise(results),
            "classes": SchoolClass.objects.all(),
            "selected_class_id": int(class_id) if class_id and class_id.isdigit() else None,
        },
    )


@staff_required
def student_detail(request, pk):
    """One student's scores, result and comment-approval history."""
    student = get_object_or_404(
        Student.objects.select_related("school_class"), pk=pk
    )
    term = _term_from(request)
    result = services.result_for_student(student, term)
    scores = (
        student.scores.filter(term=term)
        .select_related("subject")
        .order_by("subject__name")
    )
    comments = student.comment_approvals.filter(term=term).select_related("teacher")
    return render(
        request,
        "eduassess_django/student_detail.html",
        {
            "student": student,
            "term": term,
            "result": result,
            "scores": scores,
            "comments": comments,
            "generate_form": GenerateCommentForm(initial={"term": term}),
        },
    )


@staff_required
def csv_import(request):
    """Import students/scores from an uploaded core-format CSV."""
    if request.method == "POST":
        form = CSVImportForm(request.POST, request.FILES)
        if form.is_valid():
            term = form.cleaned_data["term"]
            try:
                text = services.decode_csv_upload(form.cleaned_data["csv_file"].read())
                core_students = import_students_csv(text)
                counts = services.import_core_students(
                    core_students, term=term, actor=request.user
                )
            except ValueError as exc:
                form.add_error("csv_file", str(exc))
            else:
                messages.success(
                    request,
                    "Imported {scores} score(s) for {students} student(s) "
                    "({term}).".format(term=term, **counts),
                )
                return redirect(f"{_results_url()}?term={term}")
    else:
        form = CSVImportForm(initial={"term": _term_from(request)})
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
    term = form.cleaned_data["term"] if form.is_valid() else _term_from(request, "POST")
    try:
        approval = services.create_comment_suggestion(
            student, term=term, actor=request.user
        )
    except (AINotConfigured, InvalidAIOutput, ValueError) as exc:
        messages.error(request, f"Could not generate a comment: {exc}")
    else:
        messages.success(
            request,
            f"Comment suggestion created via {approval.provider} provider. "
            "It is pending your approval and will not print until approved.",
        )
    return redirect(f"{_student_url(student)}?term={term}")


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
            return redirect(f"{_student_url(approval.student)}?term={approval.term}")
        edited_text = form.cleaned_data["edited_text"]
    try:
        services.apply_comment_decision(
            approval, action, teacher=request.user, edited_text=edited_text
        )
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, f"Comment {approval.status}.")
    return redirect(f"{_student_url(approval.student)}?term={approval.term}")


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
    term = _term_from(request)
    result, workflow = services.report_workflow(student, term)
    html = render_report_card_html(result, workflow, school_name=_school_name())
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
    term = _term_from(request)
    result, workflow = services.report_workflow(student, term)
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
    pdf = _call_pdf_renderer(render_report_card_pdf, result, workflow, term)
    if isinstance(pdf, str):
        pdf = pdf.encode("utf-8")
    response = HttpResponse(pdf, content_type="application/pdf")
    filename = f"report-card-{student.student_id}-{term}.pdf".replace(" ", "-")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _call_pdf_renderer(renderer, result, workflow, term=""):
    """Call the core PDF renderer with the arguments it accepts."""
    params = inspect.signature(renderer).parameters
    kwargs = {}
    if "school_name" in params:
        kwargs["school_name"] = _school_name()
    if "term" in params:
        kwargs["term"] = term
    if "workflow" in params or len(params) >= 2:
        return renderer(result, workflow, **kwargs)
    return renderer(result, **kwargs)
