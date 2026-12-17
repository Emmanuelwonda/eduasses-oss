"""v1.5 staff surfaces: interventions, GPA summary, printable lists.

* ``interventions/`` (+ CSV, ``api/interventions/``) -- the
  intervention/remedial list: students flagged by the core rules
  (below pass in a configured core subject, declining term trend,
  attendance risk) with reasons and denominators. **Staff only** --
  there is no guardian route to this data.
* ``gpa-summary/`` (+ CSV, ``api/gpa-summary/``) -- tertiary GPA
  mode: per-student semester GPA and the class summary, present
  only when subjects carry credit units.
* ``class-lists/`` (+ ``class-lists/print/`` HTML and
  ``class-lists/print.pdf``) -- printable register list, blank score
  sheet (component columns when components are configured) and
  seating list (alphabetical, or random with a deterministic seed),
  branding applied.

Teacher scope (v1.1, opt-in) is respected throughout: a scoped
teacher only sees assigned classes, and asking for an unassigned
class is forbidden rather than silently emptied. The maths/rules
come from the framework-free core via ``services``.
"""
from __future__ import annotations

import csv
import io

from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render

from eduassess.security import escape_csv_cell

from . import services
from .models import SchoolClass, Student, Subject
from .views import (
    _branding, _filters, _forbidden_html, _forbidden_json,
    _school_name, _scope_user, _session_from, _term_from,
    api_auth_required, api_staff_required, staff_required,
)

__all__ = [
    "interventions_page", "interventions_csv", "api_interventions",
    "gpa_summary_page", "gpa_summary_csv", "api_gpa_summary",
    "class_lists_page", "class_list_print", "class_list_pdf",
    "interventions_csv_text", "gpa_summary_csv_text",
]


def _class_id_or_none(request):
    raw = (request.GET.get("class_id") or "").strip()
    return int(raw) if raw.isdigit() else None


def _scope_denied(request, class_id):
    return class_id is not None and not services.can_access_class(
        _scope_user(request), class_id
    )


def _period_query(term, session, class_id):
    query = f"term={term}"
    if session:
        query += f"&session={session}"
    if class_id:
        query += f"&class_id={class_id}"
    return query


# --- Interventions -----------------------------------------------------------

def interventions_csv_text(data) -> str:
    """Intervention list as CSV: one row per flag reason."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([
        "student_id", "name", "class_name", "reason_code", "reason",
        "core_subjects_recorded", "terms_with_averages",
        "attendance_days_recorded", "term", "session",
    ])
    for flag in data["flags"]:
        denominators = flag["denominators"]
        for reason in flag["reasons"]:
            writer.writerow([
                escape_csv_cell(flag["student_id"]),
                escape_csv_cell(flag["name"]),
                escape_csv_cell(flag["class_name"]),
                reason["code"],
                escape_csv_cell(reason["message"]),
                denominators["core_subjects_recorded"],
                denominators["terms_with_averages"],
                denominators["attendance_days_recorded"],
                escape_csv_cell(data["term"]),
                escape_csv_cell(data["session"]),
            ])
    return out.getvalue()


@staff_required
def interventions_page(request):
    """Staff intervention/remedial list for one term/session."""
    term, session, class_id = _filters(request)
    if _scope_denied(request, class_id):
        return _forbidden_html()
    data = services.intervention_list_data(
        term, session=session, school_class_id=class_id,
        user=_scope_user(request),
    )
    return render(
        request,
        "eduassess_django/interventions.html",
        {
            "term": term,
            "session": session,
            "classes": services.scoped_classes_qs(_scope_user(request)),
            "selected_class_id": class_id,
            "data": data,
            "csv_query": _period_query(term, session, class_id),
        },
    )


@staff_required
def interventions_csv(request):
    """GET interventions.csv?term=&session=&class_id= -- staff only."""
    term, session, class_id = _filters(request)
    if _scope_denied(request, class_id):
        return _forbidden_html()
    data = services.intervention_list_data(
        term, session=session, school_class_id=class_id,
        user=_scope_user(request),
    )
    response = HttpResponse(
        interventions_csv_text(data),
        content_type="text/csv; charset=utf-8",
    )
    period = f"{session}-{term}" if session else term
    filename = f"interventions-{period}.csv".replace(" ", "-").replace(
        "/", "-"
    )
    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )
    return response


@api_staff_required
@api_auth_required("read")
def api_interventions(request):
    """GET api/interventions/ -- staff/API-key only, never guardians."""
    term, session, class_id = _filters(request)
    if _scope_denied(request, class_id):
        return _forbidden_json()
    return JsonResponse({
        "interventions": services.intervention_list_data(
            term, session=session, school_class_id=class_id,
            user=_scope_user(request),
        ),
    })


# --- GPA summary ---------------------------------------------------------------

def gpa_summary_csv_text(data) -> str:
    """Class GPA summary as CSV, denominators included."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([
        "student_id", "name", "class_name", "average", "gpa",
        "credit_units", "quality_points", "excluded_subjects",
        "term", "session",
    ])
    for row in data["rows"]:
        writer.writerow([
            escape_csv_cell(row["student_id"]),
            escape_csv_cell(row["name"]),
            escape_csv_cell(row["class_name"]),
            row["average"] if row["average"] is not None else "",
            row["gpa"] if row["gpa"] is not None else "",
            row["credit_units"],
            row["quality_points"],
            escape_csv_cell("; ".join(row["excluded_subjects"])),
            escape_csv_cell(data["term"]),
            escape_csv_cell(data["session"]),
        ])
    return out.getvalue()


@staff_required
def gpa_summary_page(request):
    """Class GPA summary (tertiary mode) for one term/session."""
    term, session, class_id = _filters(request)
    if _scope_denied(request, class_id):
        return _forbidden_html()
    data = services.class_gpa_summary_data(
        term, session=session, school_class_id=class_id,
        user=_scope_user(request),
    )
    return render(
        request,
        "eduassess_django/gpa_summary.html",
        {
            "term": term,
            "session": session,
            "classes": services.scoped_classes_qs(_scope_user(request)),
            "selected_class_id": class_id,
            "data": data,
            "csv_query": _period_query(term, session, class_id),
        },
    )


@staff_required
def gpa_summary_csv(request):
    """GET gpa-summary.csv?term=&session=&class_id= download."""
    term, session, class_id = _filters(request)
    if _scope_denied(request, class_id):
        return _forbidden_html()
    data = services.class_gpa_summary_data(
        term, session=session, school_class_id=class_id,
        user=_scope_user(request),
    )
    response = HttpResponse(
        gpa_summary_csv_text(data),
        content_type="text/csv; charset=utf-8",
    )
    period = f"{session}-{term}" if session else term
    filename = f"gpa-summary-{period}.csv".replace(" ", "-").replace(
        "/", "-"
    )
    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )
    return response


@api_staff_required
@api_auth_required("read")
def api_gpa_summary(request):
    """GET api/gpa-summary/ -- semester GPAs + class summary JSON."""
    term, session, class_id = _filters(request)
    if _scope_denied(request, class_id):
        return _forbidden_json()
    return JsonResponse({
        "gpa_summary": services.class_gpa_summary_data(
            term, session=session, school_class_id=class_id,
            user=_scope_user(request),
        ),
    })


# --- Printable class lists -----------------------------------------------------

def _class_list_params(request):
    """Validated (school_class, kind, order, seed, subject) or raise.

    Raises Http404 for an unknown class/subject and ValueError with
    a staff-readable message for bad kind/order/seed combinations.
    """
    from eduassess.class_lists import CLASS_LIST_KINDS, CLASS_LIST_ORDERS

    class_id = _class_id_or_none(request)
    school_class = None
    if class_id is not None:
        school_class = SchoolClass.objects.filter(pk=class_id).first()
        if school_class is None:
            raise Http404("class not found")
    kind = (request.GET.get("kind") or "register").strip()
    if kind not in CLASS_LIST_KINDS:
        raise ValueError(f"kind must be one of {CLASS_LIST_KINDS}")
    order = (request.GET.get("order") or "alphabetical").strip()
    if order not in CLASS_LIST_ORDERS:
        raise ValueError(f"order must be one of {CLASS_LIST_ORDERS}")
    seed = (request.GET.get("seed") or "").strip()
    if order == "random" and not seed:
        raise ValueError(
            "random seating needs a seed so the plan is reproducible"
        )
    if order == "random" and kind != "seating":
        raise ValueError("random order is only for the seating list")
    subject = None
    raw_subject = (request.GET.get("subject_id") or "").strip()
    if raw_subject.isdigit():
        subject = Subject.objects.filter(pk=int(raw_subject)).first()
        if subject is None:
            raise Http404("subject not found")
    return school_class, kind, order, seed or None, subject


def _render_class_list(request, as_pdf):
    from eduassess.class_lists import (
        ClassListStudent, render_class_list_html, render_class_list_pdf,
    )

    try:
        school_class, kind, order, seed, subject = _class_list_params(
            request
        )
    except ValueError as exc:
        return HttpResponse(str(exc), status=400,
                            content_type="text/plain; charset=utf-8")
    if school_class is None:
        return HttpResponse(
            "Choose a class (class_id) for the printable list.",
            status=400, content_type="text/plain; charset=utf-8",
        )
    if not services.can_access_class(
        _scope_user(request), school_class.pk
    ):
        return _forbidden_html()
    term, session = _term_from(request), _session_from(request)
    students = [
        ClassListStudent(
            student_id=row.student_id, name=row.full_name
        )
        for row in Student.objects.filter(
            school_class=school_class, is_active=True
        ).order_by("full_name", "student_id")
    ]
    score_columns = None
    if kind == "score_sheet":
        components = services.configured_components()
        if components:
            score_columns = [
                f"{c.name} (max {c.max_score:g})" for c in components
            ] + ["Exam", "Total"]
    kwargs = {
        "class_name": str(school_class),
        "term": term,
        "session": session,
        "subject": subject.name if subject else "",
        "order": order,
        "seed": seed,
        "score_columns": score_columns,
        "school_name": _school_name(),
        "branding": _branding(),
    }
    if as_pdf:
        pdf = render_class_list_pdf(kind, students, **kwargs)
        response = HttpResponse(pdf, content_type="application/pdf")
        filename = f"class-list-{kind}-{school_class.pk}.pdf"
        response["Content-Disposition"] = (
            f'attachment; filename="{filename}"'
        )
        return response
    return HttpResponse(
        render_class_list_html(kind, students, **kwargs),
        content_type="text/html; charset=utf-8",
    )


@staff_required
def class_lists_page(request):
    """Chooser for printable class lists (register/score sheet/seating)."""
    term, session = _term_from(request), _session_from(request)
    return render(
        request,
        "eduassess_django/class_lists.html",
        {
            "term": term,
            "session": session,
            "classes": services.scoped_classes_qs(_scope_user(request)),
            "subjects": Subject.objects.all(),
            "components": services.configured_components(),
        },
    )


@staff_required
def class_list_print(request):
    """GET class-lists/print/?class_id=&kind=&order=&seed= -- HTML."""
    return _render_class_list(request, as_pdf=False)


@staff_required
def class_list_pdf(request):
    """GET class-lists/print.pdf?... -- same list as PDF."""
    return _render_class_list(request, as_pdf=True)
