"""Views for the EduAssess Django layer.

Staff HTML views require a logged-in staff user: student scores and
report comments are not public data. They redirect anonymous users to
the login page and return 403 for logged-in non-staff users. The JSON
API (``api_*`` views) never redirects: callers authenticate either
with a staff session or with a scoped API key (``Authorization:
Bearer <key>`` / ``X-Api-Key``; see ``api_auth_required``) and get a
``403`` JSON error on failure. The one public surface is the guardian
report link (``guardian/<token>/``): the unguessable signed token is
the only identifier, every failure is the same generic 404, and only
that student's teacher-approved report for the link's term/session is
shown. State changes are POST-only; session-authenticated POSTs stay
CSRF-protected (API-key requests are exempt, as the key header itself
cannot be sent by a cross-site form). No raw SQL is used anywhere;
grading/AI/access rules come from the ``eduassess`` core via
``services``.
"""
from functools import wraps
import inspect

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import (
    Http404, HttpResponse, HttpResponseForbidden, JsonResponse,
)
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from eduassess.ai import AIError
from eduassess.csv_io import import_students_csv
from eduassess.report import render_report_card_html

from . import ratelimit, services
from .forms import (
    ApiKeyForm, AttendanceForm, AuditFilterForm, BackupRestoreForm,
    BulkGenerateForm, CommentDecisionForm, CSVImportForm, DomainRatingForm,
    GenerateCommentForm, GuardianLinkForm, NotificationForm,
    PromotionFinalizeForm, RemarkForm, SchoolSettingsForm, VerifyReportForm,
)
from .models import (
    Attendance, CommentApproval, DomainRating, PromotionDecision, Remark,
    SchoolClass, Student, Subject,
)


def staff_required(view_func):
    """Require an authenticated staff user (login redirect, else 403).

    A guardian profile (v1.4) grants no staff access: non-staff
    guardians are refused here like any non-staff user, while a staff
    user who also has a guardian profile keeps staff access.
    """

    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        if not request.user.is_staff:
            raise PermissionDenied("EduAssess views are for school staff only.")
        return view_func(request, *args, **kwargs)

    return _wrapped


# ---------------------------------------------------------------------------
# v1.1: teacher scope helpers
#
# Enforcement is opt-in (EDUASSESS_ENFORCE_TEACHER_SCOPE, default
# off): with it off every check below passes and behaviour is exactly
# the pre-v1.1 behaviour. With it on, non-exempt staff only see/act
# on assigned classes; approvers/superusers are exempt. API-key-only
# requests are unaffected (``_scope_user`` returns None for them, and
# the service helpers allow None): a key's read/generate scope stays
# its only limit, as before v1.1.
# ---------------------------------------------------------------------------

SCOPE_FORBIDDEN_MESSAGE = (
    "Teacher scope: this class/student is not assigned to you. "
    "Ask an approver to assign it if you need access."
)


def _scope_user(request):
    """Staff session user for scope checks, or None (API-key/system)."""
    if getattr(request, "api_key", None) is not None:
        return None
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.is_staff:
        return user
    return None


def _forbidden_html():
    return HttpResponseForbidden(SCOPE_FORBIDDEN_MESSAGE)


def _forbidden_json():
    return JsonResponse(
        {"error": SCOPE_FORBIDDEN_MESSAGE, "code": "teacher_scope_forbidden"},
        status=403,
    )


def _student_scope_denied(request, student):
    return not services.can_access_student(_scope_user(request), student)


def _admin_scope_denied(request):
    """Whole-school admin surfaces are exempt-only when scope is on.

    Backup/restore, the audit log, API keys, the notification outbox
    and school settings expose or change every class's data, so a
    scope-limited teacher cannot use them while enforcement is on.
    """
    return services.teacher_scope_applies(_scope_user(request))


def _verification_code(result, term, session):
    """Secret-derived printed code, or False when core lacks it.

    False (not None) is passed to renderers that accept the kwarg so
    they never fall back to an unsecreted auto code that staff
    verification (secret-derived) would not match.
    """
    try:
        return services.report_verification_code(result, term, session)
    except ImportError:
        return False


# ---------------------------------------------------------------------------
# v0.9: rate limiting + upload limits
#
# Buckets/settings live in ``ratelimit`` (EDUASSESS_RATE_LIMIT_*,
# fail-open on cache errors). Every 429 body is generic and identical
# regardless of whether the underlying token/key/student exists, and
# the guardian check runs before the token is resolved, so limiting
# cannot be used to enumerate links, keys or students.
# ---------------------------------------------------------------------------

DEFAULT_MAX_UPLOAD_BYTES = 5 * 1024 * 1024
DEFAULT_MAX_BACKUP_BYTES = 20 * 1024 * 1024
_NO_BACKUP_DATA = object()


def _rate_limited_json(result):
    response = JsonResponse(
        {"error": "too many requests", "code": "rate_limited"}, status=429
    )
    response["Retry-After"] = str(result.retry_after)
    return response


def _rate_limited_text(result):
    response = HttpResponse(
        "Too many requests. Please try again later.",
        status=429,
        content_type="text/plain; charset=utf-8",
    )
    response["Retry-After"] = str(result.retry_after)
    return response


def _generate_bucket(request):
    """Per-actor generate bucket (still keyed by hashed client IP)."""
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return f"generate:user:{user.pk}"
    row = getattr(request, "api_key", None)
    if row is not None:
        return f"generate:api-key:{getattr(row, 'pk', '')}"
    return "generate"


def _verify_bucket(request):
    """Per-actor verification bucket (still keyed by hashed client IP)."""
    user = getattr(request, "user", None)
    if user is not None and getattr(user, "is_authenticated", False):
        return f"verify:user:{user.pk}"
    row = getattr(request, "api_key", None)
    if row is not None:
        return f"verify:api-key:{getattr(row, 'pk', '')}"
    return "verify"


def _max_upload_bytes(setting_name, default):
    """Positive int setting, else ``default`` (fail safe, not open)."""
    try:
        value = int(getattr(settings, setting_name, default))
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def _upload_error(upload, allowed_extensions, setting_name, default_max,
                  label):
    """Clear error string for a bad upload, or ``None`` if acceptable.

    Checked from ``upload.size``/name and a peeked magic prefix
    *before* the whole file is read into memory. A non-positive or
    unparsable ``setting_name`` falls back to the default limit rather
    than disabling it.
    """
    import os

    name = getattr(upload, "name", "") or ""
    extension = os.path.splitext(name)[1].lower()
    if extension not in allowed_extensions:
        allowed = " or ".join(sorted(allowed_extensions))
        return (
            f"Unsupported file type {extension or '(none)'!r}: "
            f"upload a {allowed} file."
        )
    max_bytes = _max_upload_bytes(setting_name, default_max)
    size = getattr(upload, "size", None)
    if size is not None and size > max_bytes:
        return (
            f"{label} is too large ({size} bytes); the limit is "
            f"{max_bytes} bytes ({max_bytes / (1024 * 1024):g} MB, "
            f"setting {setting_name}). Split the file or ask an "
            "administrator to raise the limit."
        )
    # Content sniff: peek at the first bytes, then rewind. If the
    # upload is not seekable, skip sniffing rather than consume it --
    # the parsers still validate the full content afterwards.
    try:
        head = upload.read(512)
        upload.seek(0)
    except Exception:
        return None
    if isinstance(head, str):
        head = head.encode("utf-8", "ignore")
    if extension == ".xlsx" and not head.startswith(b"PK\x03\x04"):
        return "This .xlsx file is not a valid XLSX (ZIP) file."
    if extension == ".csv" and (head.startswith(b"PK\x03\x04")
                                 or b"\x00" in head):
        return "This .csv file does not look like CSV text."
    if extension == ".json" and head.lstrip()[:1] not in (b"{", b"["):
        return "This .json file does not look like a backup JSON file."
    return None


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
        term, school_class_id=class_id, session=session,
        user=_scope_user(request),
    )
    pk_by_student_id = dict(
        Student.objects.filter(
            student_id__in=[r.student_id for r in results]
        ).values_list("student_id", "pk")
    )
    # v1.3: approved-moderation markers (subject names per student).
    moderated = services.moderated_subject_map(term, session)
    # v1.5: subjects whose CA is derived from component scores.
    ca_derived = services.component_subject_map(term, session)
    rows = [
        {
            "result": r,
            "pk": pk_by_student_id.get(r.student_id),
            "moderated_subjects": moderated.get(r.student_id, set()),
            "ca_derived_subjects": ca_derived.get(r.student_id, set()),
        }
        for r in results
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
            "classes": services.scoped_classes_qs(_scope_user(request)),
            "selected_class_id": class_id,
        },
    )


@staff_required
def student_detail(request, pk):
    """One student's scores, result and comment-approval history."""
    student = get_object_or_404(
        Student.objects.select_related("school_class"), pk=pk
    )
    if _student_scope_denied(request, student):
        return _forbidden_html()
    term, session, _class_id = _filters(request)
    result = services.result_for_student(student, term, session=session)
    scores = (
        student.scores.filter(term=term, session=session)
        .select_related("subject")
        .order_by("subject__name")
    )
    comments = student.comment_approvals.filter(
        term=term, session=session
    ).select_related("teacher", "generated_by")
    # v1.3: subjects whose score carries an approved moderation.
    moderated_subjects = services.moderated_subject_map(
        term, session, student_ids=[student.student_id],
    ).get(student.student_id, set())
    ca_derived_subjects = services.component_subject_map(
        term, session, student_ids=[student.student_id],
    ).get(student.student_id, set())
    return render(
        request,
        "eduassess_django/student_detail.html",
        {
            "student": student,
            "term": term,
            "session": session,
            "result": result,
            "scores": scores,
            "moderated_subjects": moderated_subjects,
            "ca_derived_subjects": ca_derived_subjects,
            "comments": comments,
            "generate_form": GenerateCommentForm(
                initial={"term": term, "session": session}
            ),
        },
    )


def _import_scope_error(request, core_students, term, session):
    """Teacher-scope rejection message for parsed rows, or None."""
    try:
        services.validate_import_scope(
            core_students, _scope_user(request), term=term, session=session
        )
    except ValueError as exc:
        return str(exc)
    return None


@staff_required
def csv_import(request):
    """Import students/scores from an uploaded CSV or XLSX file.

    Both formats carry the core columns and share validation/errors;
    XLSX is detected by extension or ZIP magic bytes and parsed by
    ``eduassess.xlsx_io`` (dry-run report identical in shape to CSV).
    """
    if request.method == "POST":
        form = CSVImportForm(request.POST, request.FILES)
        if form.is_valid():
            term = form.cleaned_data["term"]
            session = form.cleaned_data.get("session", "")
            upload = form.cleaned_data["csv_file"]
            upload_error = _upload_error(
                upload, {".csv", ".xlsx"},
                "EDUASSESS_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES,
                "Scores file",
            )
            if upload_error:
                form.add_error("csv_file", upload_error)
                return render(
                    request, "eduassess_django/import.html", {"form": form}
                )
            try:
                raw = upload.read()
                if len(raw) > _max_upload_bytes(
                        "EDUASSESS_MAX_UPLOAD_BYTES",
                        DEFAULT_MAX_UPLOAD_BYTES):
                    raise ValueError(
                        "Scores file is too large; the limit is "
                        f"{_max_upload_bytes('EDUASSESS_MAX_UPLOAD_BYTES', DEFAULT_MAX_UPLOAD_BYTES)} "
                        "bytes (setting EDUASSESS_MAX_UPLOAD_BYTES)."
                    )
                if services.is_xlsx_upload(upload.name, raw):
                    try:
                        from eduassess.xlsx_io import import_students_xlsx
                    except ImportError:
                        form.add_error(
                            "csv_file",
                            "XLSX import is not available in this "
                            "installation (eduassess.xlsx_io is "
                            "missing). Upload the same columns as CSV.",
                        )
                        return render(
                            request, "eduassess_django/import.html",
                            {"form": form},
                        )
                    if form.cleaned_data.get("dry_run"):
                        # Surface a teacher-scope rejection in the
                        # dry run too (parse failures fall through to
                        # the row-error report below).
                        try:
                            parsed = import_students_xlsx(raw)
                        except ValueError:
                            parsed = None
                        scope_error = (
                            _import_scope_error(request, parsed, term, session)
                            if parsed is not None else None
                        )
                        if scope_error:
                            form.add_error("csv_file", scope_error)
                            return render(
                                request, "eduassess_django/import.html",
                                {"form": form},
                            )
                        report = services.dry_run_xlsx(
                            raw, term=term, session=session)
                        return render(
                            request,
                            "eduassess_django/import.html",
                            {"form": form, "dry_run_report": report},
                        )
                    core_students = import_students_xlsx(raw)
                    counts = services.import_core_students(
                        core_students, term=term, actor=request.user,
                        session=session, source="xlsx",
                    )
                else:
                    text = services.decode_csv_upload(raw)
                    if form.cleaned_data.get("dry_run"):
                        try:
                            parsed = import_students_csv(text)
                        except ValueError:
                            parsed = None
                        scope_error = (
                            _import_scope_error(request, parsed, term, session)
                            if parsed is not None else None
                        )
                        if scope_error:
                            form.add_error("csv_file", scope_error)
                            return render(
                                request, "eduassess_django/import.html",
                                {"form": form},
                            )
                        report = services.dry_run_csv(
                            text, term=term, session=session)
                        return render(
                            request,
                            "eduassess_django/import.html",
                            {"form": form, "dry_run_report": report},
                        )
                    core_students = import_students_csv(text)
                    counts = services.import_core_students(
                        core_students, term=term, actor=request.user,
                        session=session,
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
    """Generate a pending comment suggestion (AI or template)."""
    student = get_object_or_404(Student, pk=pk)
    if _student_scope_denied(request, student):
        return _forbidden_html()
    form = GenerateCommentForm(request.POST)
    style = language = None
    source = "ai"
    if form.is_valid():
        term = form.cleaned_data["term"]
        session = form.cleaned_data.get("session", "")
        style = form.cleaned_data.get("style") or None
        language = form.cleaned_data.get("language") or None
        source = form.cleaned_data.get("source") or "ai"
    else:
        term = _term_from(request, "POST")
        session = _session_from(request, "POST")
    limit_result = ratelimit.check_setting_rate_limit(
        request, "EDUASSESS_RATE_LIMIT_GENERATE", _generate_bucket(request)
    )
    if not limit_result.allowed:
        messages.error(
            request,
            "Too many comment generation requests. Please wait "
            f"{limit_result.retry_after} seconds and try again.",
        )
        response = redirect(
            f"{_student_url(student)}{_period_query(term, session)}"
        )
        response["Retry-After"] = str(limit_result.retry_after)
        return response
    try:
        if source == "template":
            approval = services.create_template_comment_suggestion(
                student, term=term, actor=request.user, session=session,
                style=style, language=language,
            )
        else:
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
        origin = (
            "from a template (no AI)"
            if approval.provider == "template"
            else f"via {approval.provider} provider"
        )
        messages.success(
            request,
            f"Comment suggestion created {origin}. "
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
    if _student_scope_denied(request, approval.student):
        return _forbidden_html()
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
    branding = _branding()
    if branding is not None and branding.name:
        return branding.name
    return getattr(settings, "EDUASSESS_SCHOOL_NAME", "School")


def _branding():
    """Effective branding, or ``None`` when misconfigured.

    A branding typo in server settings must not take report pages
    (least of all the public guardian page) down with a 500: those
    fall back to the plain school name, and the school-settings page
    surfaces the validation error/warning for staff to fix.
    """
    try:
        return services.effective_branding()
    except ValueError:
        return None


def _layout():
    """Effective report layout, or ``None`` when misconfigured."""
    try:
        return services.effective_layout()
    except ValueError:
        return None


def _branding_context():
    """Template context: branding + readable header text colour."""
    branding = _branding()
    return {
        "branding": branding,
        "school_name": (
            branding.name if branding is not None and branding.name
            else _school_name()
        ),
        "header_text_colour": services.branding_text_colour(
            branding.primary_colour if branding is not None else None
        ),
    }


@staff_required
def report_card_html(request, pk):
    """Print-ready HTML report card (approved comment only, if any)."""
    student = get_object_or_404(
        Student.objects.select_related("school_class"), pk=pk
    )
    if _student_scope_denied(request, student):
        return _forbidden_html()
    term, session, _class_id = _filters(request)
    result, workflow = services.report_workflow(student, term, session=session)
    extras = services.report_extras(student, term, session)
    kwargs = {"school_name": _school_name(), "extras": extras}
    params = inspect.signature(render_report_card_html).parameters
    if "branding" in params:
        kwargs["branding"] = _branding()
    if "layout" in params:
        kwargs["layout"] = _layout()
    if "verification_code" in params:
        kwargs["verification_code"] = _verification_code(result, term, session)
    html = render_report_card_html(result, workflow, **kwargs)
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
    if _student_scope_denied(request, student):
        return _forbidden_html()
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
        render_report_card_pdf, result, workflow, term, session, extras=extras,
        verification_code=_verification_code(result, term, session),
    )
    if isinstance(pdf, str):
        pdf = pdf.encode("utf-8")
    response = HttpResponse(pdf, content_type="application/pdf")
    period = f"{session}-{term}" if session else term
    filename = f"report-card-{student.student_id}-{period}.pdf".replace(" ", "-").replace("/", "-")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _call_pdf_renderer(renderer, result, workflow, term="", session="",
                       extras=None, verification_code=None):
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
    if "branding" in params:
        kwargs["branding"] = _branding()
    if "layout" in params:
        kwargs["layout"] = _layout()
    if "verification_code" in params:
        # Explicit secret-derived code (or False = off); never leave
        # the renderer to derive an unsecreted auto code.
        kwargs["verification_code"] = (
            verification_code if verification_code is not None else False
        )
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
        "classes": services.scoped_classes_qs(_scope_user(request)),
        "selected_class_id": class_id,
    }, (term, session, class_id)


@staff_required
def broadsheet_page(request):
    """Class broadsheet: every student's subject totals/grades/position."""
    context, (term, session, class_id) = _filter_context(request)
    try:
        # Cached by versioned key; invalidated on score changes.
        sheet = services.cached_broadsheet(
            term, session=session, school_class_id=class_id,
            user=_scope_user(request),
        )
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
        # v1.3: approved-moderation markers annotated by services.
        moderated = set(row.get("moderated_subjects") or ())
        ca_derived = set(row.get("ca_derived_subjects") or ())
        rows.append({
            "row": row,
            "cells": [
                {
                    "score": scores.get(subject),
                    "grade": grades.get(subject, ""),
                    "moderated": subject in moderated,
                    "ca_derived": subject in ca_derived,
                }
                for subject in subjects
            ],
        })
    context.update({"subjects": subjects, "rows": rows})
    return render(request, "eduassess_django/broadsheet.html", context)


@staff_required
def analytics_page(request):
    """Per-subject analytics: mean/median/pass rate/grade distribution."""
    context, (term, session, class_id) = _filter_context(request)
    try:
        analytics = services.cached_subject_analytics(
            term, session=session, school_class_id=class_id,
            user=_scope_user(request),
        )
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
            branding=_branding(), layout=_layout(),
            user=_scope_user(request),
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


def _api_key_raw(request):
    """Raw API key from ``X-Api-Key`` or ``Authorization: Bearer``."""
    headers = getattr(request, "headers", {}) or {}
    raw = (headers.get("X-Api-Key") or "").strip()
    if raw:
        return raw
    authorization = (headers.get("Authorization") or "").strip()
    scheme, _, credential = authorization.partition(" ")
    if scheme.lower() == "bearer" and credential.strip():
        return credential.strip()
    return None


def _authenticate_api_key(request):
    """ApiKey row for the request's key header, or ``None``.

    Cached on the request so stacked decorators authenticate (and
    stamp ``last_used_at``) once. Any failure -- unknown, revoked or
    malformed key, or the service being unavailable -- is simply
    "not authenticated"; the caller decides the generic 403.
    """
    if hasattr(request, "_eduassess_api_key_row"):
        return request._eduassess_api_key_row
    row = None
    raw = _api_key_raw(request)
    authenticate = getattr(services, "authenticate_api_key", None)
    if raw and authenticate is not None:
        try:
            row = authenticate(raw)
        except Exception:
            row = None
        if row is not None and not _row_is_active(row):
            row = None
    request._eduassess_api_key_row = row
    return row


def _row_is_active(row):
    """``is_active`` as property or method; missing means active."""
    value = getattr(row, "is_active", True)
    if callable(value):
        value = value()
    return bool(value)


def _api_key_allows(row, scope):
    allows = getattr(services, "api_key_allows", None)
    if allows is not None:
        try:
            return bool(allows(row, scope))
        except Exception:
            return False
    # Fallback if the service helper is absent: generate implies read.
    row_scope = getattr(row, "scope", "")
    return row_scope == scope or (row_scope == "generate" and scope == "read")


def _csrf_dummy_view(request):  # pragma: no cover - never called
    return None


def _csrf_failure(request):
    """Run Django's CSRF check manually; failure response or ``None``.

    API views are marked ``csrf_exempt`` so key-authenticated requests
    are not blocked, but session-authenticated POSTs must keep the
    protection they had before API keys existed, so the gate re-runs
    the middleware's own check for them.
    """
    from django.middleware.csrf import CsrfViewMiddleware

    middleware = CsrfViewMiddleware(lambda req: None)
    return middleware.process_view(request, _csrf_dummy_view, (), {})


def _api_gate(request, scope):
    """``None`` if the request may proceed, else a 403 response.

    ``scope`` is ``"read"``/``"generate"``, or ``None`` for "staff
    session or any valid key" (``api_staff_required``). A valid key
    with sufficient scope passes without CSRF (a cross-site form
    cannot set the key header); a staff session passes only with the
    usual CSRF check on unsafe methods; everyone else gets the same
    403 JSON the API has always returned.

    Invalid API keys from unauthenticated callers are rate-limited
    (``EDUASSESS_RATE_LIMIT_API_AUTH_FAILURES``, failures only: valid
    keys and staff sessions are never counted, and a staff session is
    never blocked by someone else's failures from the same address).
    Once the failure budget is spent, further key attempts get a
    generic 429 -- identical whether the key exists or not.
    """
    user = getattr(request, "user", None)
    authenticated = bool(user is not None and user.is_authenticated)
    is_staff = bool(authenticated and user.is_staff)
    raw_key = _api_key_raw(request)
    if raw_key and not authenticated:
        peek = ratelimit.peek_setting_rate_limit(
            request, "EDUASSESS_RATE_LIMIT_API_AUTH_FAILURES",
            "api_auth_failures",
        )
        if not peek.allowed:
            return _rate_limited_json(peek)
    row = _authenticate_api_key(request) if raw_key else None
    if row is not None and (scope is None or _api_key_allows(row, scope)):
        request.api_key = row
        return None
    if authenticated:
        failure = _csrf_failure(request)
        if failure is not None:
            return failure
        if is_staff:
            return None
        return JsonResponse({"error": "staff access required"}, status=403)
    if row is not None:
        # Valid key, insufficient scope: an authorisation failure,
        # not counted against the auth-failure budget.
        return JsonResponse(
            {"error": "insufficient scope", "code": "insufficient_scope"},
            status=403,
        )
    if raw_key:
        # Count this invalid-key failure (only failures are counted).
        result = ratelimit.check_setting_rate_limit(
            request, "EDUASSESS_RATE_LIMIT_API_AUTH_FAILURES",
            "api_auth_failures",
        )
        if not result.allowed:
            return _rate_limited_json(result)
    return JsonResponse({"error": "authentication required"}, status=403)


def api_staff_required(view_func):
    """JSON API gate: staff session or any valid API key, else 403 JSON.

    Unlike the HTML views there is no redirect to a login page.
    Scope enforcement for key callers is layered on with
    ``api_auth_required`` underneath this decorator.
    """

    @wraps(view_func)
    def _wrapped(request, *args, **kwargs):
        failure = _api_gate(request, None)
        if failure is not None:
            return failure
        return view_func(request, *args, **kwargs)

    # CSRF is enforced selectively inside _api_gate (session POSTs),
    # so the middleware must not block key-authenticated requests.
    _wrapped.csrf_exempt = True
    return _wrapped


def api_auth_required(scope="read"):
    """Require a staff session or an API key allowed ``scope``.

    Usage: ``@api_auth_required("read")`` /
    ``@api_auth_required("generate")``. Failures are 403 JSON, never
    a login redirect. Session POSTs keep CSRF protection; requests
    authenticated by a sufficiently-scoped key are CSRF-exempt.
    """

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            failure = _api_gate(request, scope)
            if failure is not None:
                return failure
            return view_func(request, *args, **kwargs)

        _wrapped.csrf_exempt = True
        return _wrapped

    return decorator


def _api_actor(request):
    """Actor for audit trails: the staff user, or the key's label.

    A key never impersonates its creator in the audit log; actions
    taken with it are attributed to ``api-key:<name>``.
    """
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.is_staff:
        return user
    row = getattr(request, "api_key", None)
    if row is not None:
        label = getattr(row, "name", "") or getattr(row, "prefix", "") \
            or getattr(row, "pk", "")
        return f"api-key:{label}"
    return None


def _api_params(request):
    """POST form fields merged with a JSON body, if one was sent."""
    params = dict(request.POST.items())
    content_type = (getattr(request, "content_type", "") or "").lower()
    if "application/json" in content_type:
        import json

        try:
            body = json.loads(request.body.decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError):
            body = {}
        if isinstance(body, dict):
            for key, value in body.items():
                params.setdefault(key, value)
    return params


def _api_results(request):
    term, session, class_id = _filters(request)
    results = services.ranked_results(
        term, school_class_id=class_id, session=session,
        user=_scope_user(request),
    )
    return term, session, class_id, results


@api_staff_required
@api_auth_required("read")
def api_results(request):
    """GET api/results/?term=&session=&class_id=&q=&page=&per_page=

    Ranked results JSON with search (``q`` matches student_id, name
    or class_name, case-insensitively) and pagination. The original
    keys (``term``/``session``/``class_id``/``summary``/``results``)
    are unchanged; ``summary`` still describes the whole filtered-by-
    class cohort, and pagination metadata is added under
    ``pagination`` (plus top-level aliases). Without ``per_page``
    the whole (searched) cohort is returned on one page, as before
    pagination existed, up to the core paginator's 100-per-page cap.
    """
    term, session, class_id, results = _api_results(request)
    # v1.3: one marker-map query for the cohort (additive fields,
    # present only on moderated subjects/results).
    moderated = services.moderated_subject_map(term, session)
    dicts = [
        services.result_to_dict(
            r, term=term, session=session,
            moderated_subjects=moderated.get(r.student_id, set()),
        )
        for r in results
    ]
    query = request.GET.get("q", "") or request.GET.get("search", "")
    filtered = _search_filter(dicts, query)
    page = request.GET.get("page", 1)
    per_page = request.GET.get("per_page")
    if per_page is None:
        per_page = min(max(len(filtered), 1), 100)
    try:
        paged = _paginate(filtered, page, per_page)
    except ValueError:
        return JsonResponse(
            {"error": "page and per_page must be integers"}, status=400
        )
    pagination = {
        key: paged[key]
        for key in ("page", "per_page", "total", "total_pages",
                    "has_next", "has_previous")
    }
    return JsonResponse({
        "term": term,
        "session": session,
        "class_id": class_id,
        "query": query,
        "summary": services.summarise(results),
        "results": paged["results"],
        "pagination": pagination,
        **pagination,
    })


def _search_filter(dicts, query):
    try:
        from eduassess.access import search_filter
    except ImportError:  # core helper absent: same semantics inline
        needle = (query or "").strip().casefold()
        if not needle:
            return list(dicts)
        fields = ("student_id", "full_name", "name", "class_name")
        return [
            d for d in dicts
            if any(needle in str(d.get(f, "")).casefold() for f in fields)
        ]
    return search_filter(dicts, query)


def _paginate(items, page, per_page):
    try:
        from eduassess.access import paginate
    except ImportError:  # core helper absent: same semantics inline
        import math

        page = max(1, int(page))
        per_page = min(100, max(1, int(per_page)))
        total = len(items)
        total_pages = math.ceil(total / per_page) if total else 0
        start = (page - 1) * per_page
        return {
            "results": list(items)[start:start + per_page],
            "page": page, "per_page": per_page, "total": total,
            "total_pages": total_pages,
            "has_next": page < total_pages,
            "has_previous": page > 1,
        }
    return paginate(items, page, per_page)


@api_staff_required
@api_auth_required("read")
def api_broadsheet(request):
    """GET api/broadsheet/?term=&session=&class_id= -- broadsheet JSON."""
    term, session, class_id = _filters(request)
    try:
        sheet = services.cached_broadsheet(
            term, session=session, school_class_id=class_id,
            user=_scope_user(request),
        )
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
@api_auth_required("read")
def api_analytics(request):
    """GET api/analytics/?term=&session=&class_id= -- subject analytics JSON."""
    term, session, class_id = _filters(request)
    try:
        analytics = services.cached_subject_analytics(
            term, session=session, school_class_id=class_id,
            user=_scope_user(request),
        )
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
    if _student_scope_denied(request, student):
        return _forbidden_html()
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
    student = get_object_or_404(
        Student.objects.select_related("school_class"), pk=pk
    )
    if _student_scope_denied(request, student):
        return _forbidden_html()
    transcript = services.transcript_for_student(student)
    context = {"student": student, "transcript": transcript,
               "layout": _layout()}
    context.update(_branding_context())
    return render(request, "eduassess_django/transcript.html", context)


@staff_required
def transcript_pdf(request, pk):
    student = get_object_or_404(Student, pk=pk)
    if _student_scope_denied(request, student):
        return _forbidden_html()
    from eduassess.transcript import render_transcript_pdf

    kwargs = {"school_name": _school_name()}
    params = inspect.signature(render_transcript_pdf).parameters
    if "branding" in params:
        kwargs["branding"] = _branding()
    if "layout" in params:
        kwargs["layout"] = _layout()
    pdf = render_transcript_pdf(
        services.transcript_for_student(student), **kwargs
    )
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="transcript-{student.student_id}.pdf"'
    )
    return response


@staff_required
def transcript_csv(request, pk):
    student = get_object_or_404(Student, pk=pk)
    if _student_scope_denied(request, student):
        return _forbidden_html()
    from eduassess.transcript import export_transcript_csv

    text = export_transcript_csv(services.transcript_for_student(student))
    response = HttpResponse(text, content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = (
        f'attachment; filename="transcript-{student.student_id}.csv"'
    )
    return response


@api_staff_required
@api_auth_required("read")
def api_transcript(request, pk):
    """GET api/transcript/<pk>/ -- cumulative transcript JSON."""
    student = get_object_or_404(Student, pk=pk)
    if _student_scope_denied(request, student):
        return _forbidden_json()
    transcript = services.transcript_for_student(student)
    return JsonResponse({"transcript": transcript.to_dict()})


@api_staff_required
@api_auth_required("read")
def api_promotions(request):
    """GET api/promotions/?term=&session=&class_id= -- decisions JSON."""
    term, session, class_id = _filters(request)
    return JsonResponse({
        "term": term,
        "session": session,
        "class_id": class_id,
        "promotions": services.promotion_list(
            term, session=session, school_class_id=class_id,
            user=_scope_user(request),
        ),
    })


@api_staff_required
@api_auth_required("generate")
@require_POST
def api_generate_comment(request, pk):
    """POST api/students/<pk>/generate-comment/ -- pending suggestion JSON.

    AI failures return HTTP 503 with a stable reason ``code``
    (not_configured/auth/rate_limit/timeout/invalid_response/
    monthly_cap_exceeded) and no stack trace. Success is 201 with the
    pending suggestion's provenance; it still needs teacher approval
    before it can print. Rate-limited per actor
    (``EDUASSESS_RATE_LIMIT_GENERATE``) with a generic 429 JSON.
    """
    limit_result = ratelimit.check_setting_rate_limit(
        request, "EDUASSESS_RATE_LIMIT_GENERATE", _generate_bucket(request)
    )
    if not limit_result.allowed:
        return _rate_limited_json(limit_result)
    student = get_object_or_404(Student, pk=pk)
    if _student_scope_denied(request, student):
        return _forbidden_json()
    params = _api_params(request)
    term = services.normalise_term(params.get("term"))
    session = services.normalise_session(params.get("session"))
    style = str(params.get("style") or "").strip() or None
    language = str(params.get("language") or "").strip() or None
    source = str(params.get("source") or "ai").strip().lower()
    if source not in ("ai", "template"):
        return JsonResponse(
            {"error": "source must be 'ai' or 'template'",
             "code": "invalid_request"},
            status=400,
        )
    try:
        if source == "template":
            approval = services.create_template_comment_suggestion(
                student, term=term, actor=_api_actor(request),
                session=session, style=style, language=language,
            )
        else:
            approval = services.create_comment_suggestion(
                student, term=term, actor=_api_actor(request),
                session=session, style=style, language=language,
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
@api_auth_required("read")
def api_ai_usage(request):
    """GET api/ai-usage/ -- this month's calls/cap/reported usage JSON."""
    try:
        summary = services.ai_usage_summary()
    except ValueError as exc:
        return JsonResponse({"error": str(exc), "code": "invalid_request"},
                            status=400)
    return JsonResponse({"ai_usage": summary})


# ---------------------------------------------------------------------------
# v0.6: dashboard, guardian links, API keys, notification outbox
#
# The models/services behind these views (GuardianAccessLink, ApiKey,
# NotificationOutbox and their service functions) are looked up lazily
# via _service()/_model() so this module still imports -- and the
# pre-v0.6 views keep working -- in an installation where they are
# absent; the affected pages then say so plainly instead of crashing.
# ---------------------------------------------------------------------------

def _service(name):
    return getattr(services, name, None)


def _model(name):
    try:
        from . import models
    except ImportError:
        return None
    return getattr(models, name, None)


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _field(obj, name, default=None):
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


# --- Dashboard -------------------------------------------------------------

def _subject_rows(analytics):
    """Normalise subject_analytics (dict or list) to template rows."""
    if isinstance(analytics, dict):
        items = [(subject, analytics[subject]) for subject in sorted(analytics)]
    elif isinstance(analytics, (list, tuple)):
        items = [
            (_field(stats, "subject") or _field(stats, "name") or "", stats)
            for stats in analytics
        ]
    else:
        items = []
    rows = []
    for subject, stats in items:
        stats = stats or {}
        distribution = _field(stats, "distribution") or {}
        if isinstance(distribution, dict):
            distribution_items = list(distribution.items())
        else:
            distribution_items = list(distribution)
        pass_rate = _field(stats, "pass_rate")
        try:
            pass_rate = float(pass_rate) if pass_rate is not None else None
        except (TypeError, ValueError):
            pass_rate = None
        rows.append({
            "subject": subject,
            "count": _field(stats, "count"),
            "mean": _field(stats, "mean"),
            "median": _field(stats, "median"),
            "minimum": _field(stats, "minimum"),
            "maximum": _field(stats, "maximum"),
            "pass_rate": pass_rate,
            "distribution_items": distribution_items,
        })
    return rows


def _grade_rows(distribution, subject_rows):
    """Normalise grade_distribution to rows with count + percent.

    Falls back to aggregating the per-subject distributions when the
    dashboard payload carries no overall distribution.
    """
    pairs = []
    if isinstance(distribution, dict):
        pairs = list(distribution.items())
    elif isinstance(distribution, (list, tuple)):
        for entry in distribution:
            if isinstance(entry, (list, tuple)) and len(entry) == 2:
                pairs.append((entry[0], entry[1]))
            else:
                grade = _field(entry, "grade") or _field(entry, "label") or ""
                count = _field(entry, "count")
                if count is None:
                    count = _field(entry, "value", 0)
                pairs.append((grade, count))
    if not pairs:
        totals = {}
        for row in subject_rows:
            for grade, count in row["distribution_items"]:
                totals[grade] = totals.get(grade, 0) + (count or 0)
        pairs = list(totals.items())
    cleaned = []
    for grade, count in pairs:
        try:
            count = int(count)
        except (TypeError, ValueError):
            count = 0
        cleaned.append((str(grade), count))
    total = sum(count for _grade, count in cleaned)
    return [
        {
            "grade": grade,
            "count": count,
            "percent": round(100.0 * count / total, 2) if total else 0.0,
        }
        for grade, count in cleaned
    ]


def _audit_rows(entries):
    rows = []
    for entry in entries or []:
        rows.append({
            "action": _field(entry, "action", ""),
            "actor_label": _field(entry, "actor_label", "")
                           or str(_field(entry, "actor", "") or ""),
            "student": _field(entry, "student", ""),
            "detail": _field(entry, "detail", ""),
            "created_at": _field(entry, "created_at", ""),
        })
    return rows


def _svg_chart(pairs, title):
    """Accessible inline SVG via the core, or "" when unavailable."""
    if not pairs:
        return ""
    try:
        from eduassess.access import svg_bar_chart
    except ImportError:
        return ""
    try:
        return svg_bar_chart(pairs, title)
    except (TypeError, ValueError):
        return ""


@staff_required
def dashboard(request):
    """Staff dashboard: counts, pending approvals, charts + tables.

    Charts are inline SVG from the core (no external assets) and are
    always paired with the same numbers as a data table, so nothing
    is conveyed by the picture alone.
    """
    term, session, _class_id = _filters(request)
    dashboard_data = _service("dashboard_data")
    if dashboard_data is None:
        return HttpResponse(
            "The dashboard is not available in this installation "
            "(services.dashboard_data is missing).",
            status=503,
            content_type="text/plain; charset=utf-8",
        )
    data = dict(dashboard_data(term, session, user=_scope_user(request)) or {})
    subject_rows = _subject_rows(data.get("subject_analytics"))
    grade_rows = _grade_rows(data.get("grade_distribution"), subject_rows)
    ai_usage = data.get("ai_usage")
    if not isinstance(ai_usage, dict):
        ai_usage = {"calls": ai_usage} if ai_usage is not None else {}
    summary = data.get("summary")
    if not isinstance(summary, dict):
        summary = {}
    context = {
        "term": term,
        "session": session,
        "data": data,
        "class_count": data.get("class_count"),
        "student_count": data.get("student_count"),
        "pending_approvals": data.get("pending_approvals"),
        "approved_comments": data.get("approved_comments"),
        "ai_usage": ai_usage,
        "summary": summary,
        "recent_audit": _audit_rows(data.get("recent_audit")),
        "subject_rows": subject_rows,
        "grade_rows": grade_rows,
        "pass_rate_chart": _svg_chart(
            [(row["subject"], row["pass_rate"]) for row in subject_rows
             if row["pass_rate"] is not None],
            "Subject pass rates (%)",
        ),
        "grade_chart": _svg_chart(
            [(row["grade"], row["percent"]) for row in grade_rows],
            "Grade distribution (% of subject results)",
        ),
    }
    # v1.4: every current announcement, whatever its audience.
    # Imported lazily: portal imports helpers from this module.
    from . import portal

    portal.record_due_announcements()
    context["announcements"] = portal.announcements_for_staff()
    context.update(_branding_context())
    return render(request, "eduassess_django/dashboard.html", context)


# --- Guardian links --------------------------------------------------------

def _guardian_link_dict(row):
    return {
        "id": getattr(row, "pk", None),
        "label": getattr(row, "label", ""),
        "term": getattr(row, "term", ""),
        "session": getattr(row, "session", ""),
        "expires_at": _iso(getattr(row, "expires_at", None)),
        "revoked_at": _iso(getattr(row, "revoked_at", None)),
        "created_at": _iso(getattr(row, "created_at", None)),
        "last_accessed_at": _iso(getattr(row, "last_accessed_at", None)),
        "access_count": getattr(row, "access_count", None),
        "is_active": _row_is_active(row),
    }


def _guardian_url(request, token):
    from django.urls import reverse

    path = reverse("eduassess:guardian_report", kwargs={"token": token})
    return request.build_absolute_uri(path)


def _guardian_links_url(student):
    from django.urls import reverse

    return reverse("eduassess:guardian_links", kwargs={"pk": student.pk})


@staff_required
def guardian_links(request, pk):
    """Staff page: list, issue and revoke a student's guardian links.

    The signed link is shown exactly once, in the response to the
    issuing POST; only its hash is stored, so it cannot be shown
    again -- issue a new link instead. Revoking takes effect
    immediately.
    """
    student = get_object_or_404(
        Student.objects.select_related("school_class"), pk=pk
    )
    if _student_scope_denied(request, student):
        return _forbidden_html()
    term, session, _class_id = _filters(request)
    form = GuardianLinkForm(initial={"days": 30})
    issued_url = ""
    issued_link = None
    if request.method == "POST":
        action = request.POST.get("action", "issue")
        term, session, _class_id = _filters(request, "POST")
        if action == "revoke":
            model = _model("GuardianAccessLink")
            revoke = _service("revoke_guardian_link")
            row = None
            if model is not None:
                row = model.objects.filter(
                    pk=request.POST.get("link_id"), student=student
                ).first()
            if row is None or revoke is None:
                messages.error(request, "That guardian link was not found.")
            else:
                try:
                    revoke(row, request.user)
                except (ValueError, PermissionError) as exc:
                    messages.error(request, str(exc))
                else:
                    messages.success(
                        request,
                        "Guardian link revoked. It no longer opens "
                        "the report.",
                    )
            return redirect(
                f"{_guardian_links_url(student)}{_period_query(term, session)}"
            )
        form = GuardianLinkForm(request.POST)
        issue = _service("issue_guardian_link")
        if not form.is_valid():
            messages.error(request, _form_error_text(form))
        elif issue is None:
            messages.error(
                request,
                "Guardian links are not available in this installation "
                "(services.issue_guardian_link is missing).",
            )
        else:
            try:
                issued_link, token = issue(
                    student, term, session,
                    form.cleaned_data["days"], request.user,
                    form.cleaned_data["label"],
                )
            except (ValueError, PermissionError) as exc:
                messages.error(request, str(exc))
            else:
                issued_url = _guardian_url(request, token)
                messages.success(
                    request,
                    "Guardian link created. Copy it now: for security "
                    "it is shown only once and cannot be retrieved "
                    "later.",
                )
                form = GuardianLinkForm(initial={"days": 30})
    model = _model("GuardianAccessLink")
    links = (
        model.objects.filter(student=student)
        .select_related("student", "created_by")
        .order_by("-created_at", "-id")
        if model is not None else []
    )
    return render(
        request,
        "eduassess_django/guardian_links.html",
        {
            "student": student,
            "term": term,
            "session": session,
            "form": form,
            "links": links,
            "issued_url": issued_url,
            "issued_link": issued_link,
            "unavailable": model is None or _service("issue_guardian_link") is None,
        },
    )


def _session_staff_or_403(request):
    """Guardian-link API is staff-session only, never API-key."""
    user = getattr(request, "user", None)
    if user is not None and user.is_authenticated and user.is_staff:
        return None
    return JsonResponse({"error": "staff access required"}, status=403)


@api_staff_required
@require_POST
def api_issue_guardian_link(request, pk):
    """POST api/students/<pk>/guardian-links/ -- issue a link (staff).

    Staff session only (an API key, even generate-scope, cannot mint
    guardian links), so session CSRF protection applies. The signed
    URL is returned once, in this response.
    """
    failure = _session_staff_or_403(request)
    if failure is not None:
        return failure
    try:
        student = Student.objects.get(pk=pk)
    except Student.DoesNotExist:
        return JsonResponse({"error": "student not found"}, status=404)
    if _student_scope_denied(request, student):
        return _forbidden_json()
    params = _api_params(request)
    form = GuardianLinkForm({
        "days": params.get("days", 30),
        "label": params.get("label", ""),
    })
    if not form.is_valid():
        return JsonResponse(
            {"error": _form_error_text(form),
             "errors": {k: list(v) for k, v in form.errors.items()}},
            status=400,
        )
    issue = _service("issue_guardian_link")
    if issue is None:
        return JsonResponse(
            {"error": "guardian links are not available in this "
                      "installation"},
            status=503,
        )
    term = services.normalise_term(params.get("term"))
    session = services.normalise_session(params.get("session"))
    try:
        row, token = issue(
            student, term, session, form.cleaned_data["days"],
            request.user, form.cleaned_data["label"],
        )
    except (ValueError, PermissionError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    payload = _guardian_link_dict(row)
    payload.update({
        "student_id": student.student_id,
        "url": _guardian_url(request, token),
        "guardian_link": _guardian_link_dict(row),
    })
    return JsonResponse(payload, status=201)


@api_staff_required
@require_POST
def api_revoke_guardian_link(request, link_id):
    """POST api/guardian-links/<id>/revoke/ -- revoke a link (staff)."""
    failure = _session_staff_or_403(request)
    if failure is not None:
        return failure
    model = _model("GuardianAccessLink")
    revoke = _service("revoke_guardian_link")
    if model is None or revoke is None:
        return JsonResponse(
            {"error": "guardian links are not available in this "
                      "installation"},
            status=503,
        )
    row = model.objects.select_related("student").filter(pk=link_id).first()
    if row is None:
        return JsonResponse({"error": "guardian link not found"}, status=404)
    if _student_scope_denied(request, row.student):
        return _forbidden_json()
    try:
        revoke(row, request.user)
    except (ValueError, PermissionError) as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    payload = _guardian_link_dict(row)
    payload["revoked"] = True
    return JsonResponse(payload)


def _guardian_404():
    # One generic message for every failure: unknown, expired,
    # revoked, malformed token, no approved report yet, or (v1.4)
    # the term not yet released to guardians. Nothing here may
    # distinguish those cases or enumerate students.
    return Http404("Report not found.")


def _resolve_guardian(token):
    """GuardianAccessLink row for a token, or ``None`` on any failure."""
    resolve = _service("resolve_guardian_link")
    if resolve is None or not token:
        return None
    try:
        row = resolve(token)
    except Exception:
        return None
    if row is None or getattr(row, "student", None) is None:
        return None
    # Defence in depth: re-check revocation/expiry even though the
    # service is expected to have done so.
    if getattr(row, "revoked_at", None) is not None:
        return None
    expires_at = getattr(row, "expires_at", None)
    if expires_at is not None:
        from django.utils import timezone

        now = timezone.now()
        if timezone.is_naive(expires_at):
            from datetime import timezone as dt_timezone

            expires_at = timezone.make_aware(expires_at, dt_timezone.utc)
        if now >= expires_at:
            return None
    if not _row_is_active(row):
        return None
    return row


def _guardian_report(token):
    """(row, student, term, session, result, workflow) or raise 404.

    The report is the link's student and term/session only, and only
    once a teacher has approved a comment: a pending or rejected
    suggestion is indistinguishable from no report at all.
    """
    row = _resolve_guardian(token)
    if row is None:
        raise _guardian_404()
    student = row.student
    term = services.normalise_term(getattr(row, "term", None))
    session = services.normalise_session(getattr(row, "session", ""))
    try:
        result, workflow = services.report_workflow(
            student, term, session=session
        )
    except Exception:
        raise _guardian_404()
    approved_text = getattr(workflow, "approved_text", "") if workflow else ""
    if workflow is None or not (approved_text or "").strip():
        raise _guardian_404()
    # v1.4 report-release gate: an unreleased term is the same
    # generic 404 as every other link failure, so the signed link
    # leaks nothing about the release schedule. (The authenticated
    # guardian portal, where the guardian already knows the child,
    # shows a generic not-available page instead.) Imported lazily:
    # portal imports helpers from this module.
    from . import portal

    if not portal.is_released(student, term, session):
        raise _guardian_404()
    return row, student, term, session, result, workflow


def _guardian_headers(response):
    # The URL itself is the credential: keep it out of caches,
    # search indexes and Referer headers.
    response["Cache-Control"] = "no-store"
    response["X-Robots-Tag"] = "noindex, nofollow"
    response["Referrer-Policy"] = "no-referrer"
    return response


def _guardian_rate_limit(request):
    """Generic 429 response when over the guardian budget, else None.

    Checked before the token is resolved, so the response is identical
    for valid, expired, revoked and invented tokens.
    """
    result = ratelimit.check_setting_rate_limit(
        request, "EDUASSESS_RATE_LIMIT_GUARDIAN", "guardian"
    )
    if result.allowed:
        return None
    return _guardian_headers(_rate_limited_text(result))


def guardian_report(request, token):
    """GET guardian/<token>/ -- the approved report, or generic 404."""
    limited = _guardian_rate_limit(request)
    if limited is not None:
        return limited
    row, student, term, session, result, workflow = _guardian_report(token)
    from django.urls import reverse

    context = _branding_context()
    context.update({
            "layout": _layout(),
            "student": student,
            "term": term,
            "session": session,
            "result": result,
            "approved_text": workflow.approved_text,
            "verification_code": _verification_code(result, term, session) or "",
            "extras": services.report_extras(student, term, session),
            "expires_at": getattr(row, "expires_at", None),
            "pdf_url": reverse(
                "eduassess:guardian_report_pdf", kwargs={"token": token}
            ),
    })
    response = render(
        request, "eduassess_django/guardian_report.html", context
    )
    return _guardian_headers(response)


def guardian_report_pdf(request, token):
    """GET guardian/<token>/report.pdf -- same gate as the HTML page."""
    limited = _guardian_rate_limit(request)
    if limited is not None:
        return limited
    row, student, term, session, result, workflow = _guardian_report(token)
    try:
        from eduassess.pdf_report import render_report_card_pdf
    except ImportError:
        return _guardian_headers(HttpResponse(
            "PDF report cards are not available in this installation. "
            "Use the web report page instead.",
            status=503,
            content_type="text/plain; charset=utf-8",
        ))
    extras = services.report_extras(student, term, session)
    pdf = _call_pdf_renderer(
        render_report_card_pdf, result, workflow, term, session,
        extras=extras,
        verification_code=_verification_code(result, term, session),
    )
    if isinstance(pdf, str):
        pdf = pdf.encode("utf-8")
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = 'attachment; filename="report-card.pdf"'
    return _guardian_headers(response)


# --- API keys page ---------------------------------------------------------

@staff_required
def api_keys(request):
    """Staff page: list, create (raw key shown once) and revoke keys."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    form = ApiKeyForm(initial={"scope": "read"})
    raw_key = ""
    created_key = None
    if request.method == "POST":
        action = request.POST.get("action", "create")
        if action == "revoke":
            model = _model("ApiKey")
            revoke = _service("revoke_api_key")
            row = None
            if model is not None:
                row = model.objects.filter(
                    pk=request.POST.get("key_id")
                ).first()
            if row is None or revoke is None:
                messages.error(request, "That API key was not found.")
            else:
                try:
                    revoke(row, request.user)
                except (ValueError, PermissionError) as exc:
                    messages.error(request, str(exc))
                else:
                    messages.success(
                        request,
                        "API key revoked. It can no longer call the API.",
                    )
            from django.urls import reverse

            return redirect(reverse("eduassess:api_keys"))
        form = ApiKeyForm(request.POST)
        create = _service("create_api_key")
        if not form.is_valid():
            messages.error(request, _form_error_text(form))
        elif create is None:
            messages.error(
                request,
                "API keys are not available in this installation "
                "(services.create_api_key is missing).",
            )
        else:
            try:
                created_key, raw_key = create(
                    form.cleaned_data["name"],
                    form.cleaned_data["scope"],
                    request.user,
                )
            except (ValueError, PermissionError) as exc:
                messages.error(request, str(exc))
                raw_key = ""
            else:
                messages.success(
                    request,
                    "API key created. Copy it now: for security it is "
                    "shown only once and cannot be retrieved later.",
                )
                form = ApiKeyForm(initial={"scope": "read"})
    model = _model("ApiKey")
    keys = (
        model.objects.select_related("created_by")
        .order_by("-created_at", "-id")
        if model is not None else []
    )
    return render(
        request,
        "eduassess_django/api_keys.html",
        {
            "form": form,
            "keys": keys,
            "raw_key": raw_key,
            "created_key": created_key,
            "unavailable": model is None or _service("create_api_key") is None,
        },
    )


# --- Notification outbox page ----------------------------------------------

@staff_required
def outbox(request):
    """Staff page: pending queued notifications + queue a new one.

    Honest by construction: queueing records the message only.
    EduAssess ships no email/SMS/WhatsApp sender, so nothing here has
    been delivered until the host school connects its own service
    and drains the outbox.
    """
    if _admin_scope_denied(request):
        return _forbidden_html()
    term, session, _class_id = _filters(request)
    form = NotificationForm(initial={"term": term, "session": session})
    if request.method == "POST":
        form = NotificationForm(request.POST)
        queue = _service("queue_report_notification")
        if not form.is_valid():
            messages.error(request, _form_error_text(form))
        elif queue is None:
            messages.error(
                request,
                "Notifications are not available in this installation "
                "(services.queue_report_notification is missing).",
            )
        else:
            data = form.cleaned_data
            student = Student.objects.filter(pk=data["student_id"]).first()
            if student is None:
                messages.error(
                    request,
                    "No student with that database ID was found.",
                )
            else:
                try:
                    row = queue(
                        student, data["term"], data["session"],
                        data["channel"], data["recipient"],
                        request.user, "",
                    )
                except (ValueError, PermissionError) as exc:
                    messages.error(request, str(exc))
                else:
                    status = getattr(row, "status", "")
                    if status == "pending":
                        note = ("It is pending for the school's own "
                                "sender; EduAssess has not sent it.")
                    else:
                        note = ("Nothing has been sent: no sending "
                                "service is configured for this channel.")
                    messages.success(
                        request,
                        f"Notification queued for {student.full_name} "
                        f"via {data['channel']} (status: {status}). "
                        f"{note}",
                    )
                    from django.urls import reverse

                    return redirect(reverse("eduassess:outbox"))
    pending = _service("pending_notifications")
    notifications = []
    if pending is not None:
        try:
            notifications = list(pending(100))
        except TypeError:
            notifications = list(pending())
    return render(
        request,
        "eduassess_django/outbox.html",
        {
            "form": form,
            "term": term,
            "session": session,
            "notifications": notifications,
            "unavailable": pending is None,
        },
    )


# ---------------------------------------------------------------------------
# v0.7: score-entry grid, XLSX downloads, backup/restore, audit viewer,
# health check, school settings page
# ---------------------------------------------------------------------------

def _selected_class_subject(request, source="GET"):
    """(school_class, subject) from class_id/subject_id, or (None, None)."""
    data = request.GET if source == "GET" else request.POST
    school_class = subject = None
    raw_class = (data.get("class_id") or "").strip()
    raw_subject = (data.get("subject_id") or "").strip()
    if raw_class.isdigit():
        school_class = SchoolClass.objects.filter(pk=int(raw_class)).first()
    if raw_subject.isdigit():
        subject = Subject.objects.filter(pk=int(raw_subject)).first()
    return school_class, subject


def _grid_subjects(scope_user, school_class):
    """Subjects offered on the grid (scope-filtered when enforced)."""
    subjects = Subject.objects.all()
    if school_class is None or not services.teacher_scope_applies(scope_user):
        return subjects
    from .models import TeacherAssignment

    assignments = TeacherAssignment.objects.filter(
        user_id=scope_user.pk, school_class=school_class
    )
    if assignments.filter(subject__isnull=True).exists():
        return subjects
    return subjects.filter(
        pk__in=assignments.values_list("subject_id", flat=True)
    )


@staff_required
def score_grid(request):
    """Score-entry grid: one class + subject + term/session (staff).

    GET shows every student in the class with CA/exam inputs
    prefilled from stored scores. POST saves valid rows, reports
    each invalid cell by student and field, and treats blank cells
    as "leave unchanged" -- never zero (see
    ``services.save_score_grid``). Plain HTML table, labelled inputs,
    natural tab order for keyboard entry.
    """
    report = None
    submitted = {}
    if request.method == "POST":
        term, session = _term_from(request, "POST"), _session_from(request, "POST")
        school_class, subject = _selected_class_subject(request, "POST")
        submitted = request.POST
        if school_class is not None and not services.can_access_subject(
            _scope_user(request), school_class.pk, subject
        ):
            return _forbidden_html()
        if school_class is None or subject is None:
            messages.error(
                request, "Choose a class and a subject before saving."
            )
        else:
            report = services.save_score_grid(
                school_class, subject, term, session, request.POST,
                actor=request.user,
            )
            if report["errors"]:
                messages.error(
                    request,
                    f"Saved {report['saved']} score(s); "
                    f"{len(report['errors'])} cell error(s) below -- "
                    "those rows were not saved.",
                )
            else:
                messages.success(
                    request,
                    f"Saved {report['saved']} score(s) for "
                    f"{subject.name} ({term}); "
                    f"{report['skipped']} blank row(s) skipped.",
                )
    else:
        term, session = _term_from(request), _session_from(request)
        school_class, subject = _selected_class_subject(request)
    # Teacher scope (v1.1): the class must be assigned, and the
    # subject covered by a whole-class or that-subject assignment.
    scope_user = _scope_user(request)
    if school_class is not None and not services.can_access_subject(
        scope_user, school_class.pk, subject
    ):
        return _forbidden_html()
    rows = []
    from .models import AssessmentComponent

    components = list(AssessmentComponent.objects.all())
    ca_max, exam_max = services.score_maximums()
    if school_class is not None and subject is not None:
        rows = services.score_grid_rows(school_class, subject, term, session)
        if request.method == "POST":
            # Keep what staff typed on screen (especially error rows)
            # instead of silently replacing it with stored values.
            for row in rows:
                row["ca_value"] = submitted.get(
                    f"ca_{row['student_pk']}", row["ca_value"]
                )
                row["exam_value"] = submitted.get(
                    f"exam_{row['student_pk']}", row["exam_value"]
                )
                for component in components:
                    key = f"comp_{component.pk}_{row['student_pk']}"
                    if key in submitted:
                        row["component_values"][component.pk] = (
                            submitted[key]
                        )
                        for cell in row.get("component_cells", []):
                            if cell["component_id"] == component.pk:
                                cell["value"] = submitted[key]
    return render(
        request,
        "eduassess_django/score_grid.html",
        {
            "term": term,
            "session": session,
            "classes": services.scoped_classes_qs(scope_user),
            "subjects": _grid_subjects(scope_user, school_class),
            "selected_class": school_class,
            "selected_subject": subject,
            "rows": rows,
            "components": components,
            "report": report,
            "ca_max": ca_max,
            "exam_max": exam_max,
        },
    )


def _xlsx_download(rows, sheet_name, filename):
    """XLSX attachment via the core writer, or an honest 503."""
    try:
        from eduassess.xlsx_io import write_xlsx
    except ImportError:
        return HttpResponse(
            "XLSX download is not available in this installation "
            "(eduassess.xlsx_io is missing).",
            status=503,
            content_type="text/plain; charset=utf-8",
        )
    response = HttpResponse(
        write_xlsx(rows, sheet_name=sheet_name),
        content_type=services.XLSX_CONTENT_TYPE,
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


def _download_filename(stem, term, session, extension):
    period = f"{session}-{term}" if session else term
    return f"{stem}-{period}.{extension}".replace(" ", "-").replace("/", "-")


@staff_required
def broadsheet_xlsx(request):
    """GET broadsheet.xlsx?term=&session=&class_id= -- staff download."""
    term, session, class_id = _filters(request)
    results = services.ranked_results(
        term, school_class_id=class_id, session=session,
        user=_scope_user(request),
    )
    return _xlsx_download(
        services.broadsheet_xlsx_rows(results),
        "Broadsheet",
        _download_filename("broadsheet", term, session, "xlsx"),
    )


@staff_required
def results_xlsx(request):
    """GET results.xlsx?term=&session=&class_id= -- staff download."""
    term, session, class_id = _filters(request)
    results = services.ranked_results(
        term, school_class_id=class_id, session=session,
        user=_scope_user(request),
    )
    return _xlsx_download(
        services.results_xlsx_rows(results),
        "Results",
        _download_filename("results", term, session, "xlsx"),
    )


@staff_required
def backup_page(request):
    """Backup download + two-step restore (dry-run, then confirm).

    The restore file is re-uploaded for the apply step; nothing is
    stashed server-side between steps. Backups never contain API
    keys, guardian token hashes or notification recipients (see
    ``services.BACKUP_EXCLUDED``).
    """
    if _admin_scope_denied(request):
        return _forbidden_html()
    report = None
    if request.method == "POST":
        form = BackupRestoreForm(request.POST, request.FILES)
        if form.is_valid():
            import json

            upload = form.cleaned_data["backup_file"]
            upload_error = _upload_error(
                upload, {".json"},
                "EDUASSESS_MAX_BACKUP_BYTES", DEFAULT_MAX_BACKUP_BYTES,
                "Backup file",
            )
            raw = b""
            if upload_error:
                form.add_error("backup_file", upload_error)
            else:
                raw = upload.read()
                if len(raw) > _max_upload_bytes(
                        "EDUASSESS_MAX_BACKUP_BYTES",
                        DEFAULT_MAX_BACKUP_BYTES):
                    form.add_error(
                        "backup_file",
                        "Backup file is too large; the limit is "
                        f"{_max_upload_bytes('EDUASSESS_MAX_BACKUP_BYTES', DEFAULT_MAX_BACKUP_BYTES)} "
                        "bytes (setting EDUASSESS_MAX_BACKUP_BYTES).",
                    )
                    raw = b""
            data = _NO_BACKUP_DATA
            if not form.errors:
                try:
                    data = json.loads(raw.decode("utf-8-sig"))
                except (ValueError, UnicodeDecodeError) as exc:
                    form.add_error(
                        "backup_file",
                        f"Not a valid backup JSON file: {exc}",
                    )
            if data is not _NO_BACKUP_DATA:
                apply = form.cleaned_data["action"] == "apply"
                report = services.import_backup(
                    data, dry_run=not apply, actor=request.user
                )
                if apply and not report["errors"]:
                    messages.success(
                        request,
                        "Backup restore applied: created "
                        f"{report['created_total']}, updated "
                        f"{report['updated_total']}.",
                    )
                elif apply:
                    messages.error(
                        request,
                        "Restore applied with errors -- valid records "
                        "were restored; see the report below.",
                    )
                else:
                    messages.success(
                        request,
                        "Dry run complete: nothing was changed. "
                        "Review the report, then re-upload the same "
                        "file with the confirmation ticked to apply.",
                    )
    else:
        form = BackupRestoreForm()
    return render(
        request,
        "eduassess_django/backup.html",
        {
            "form": form,
            "report": report,
            "excluded": services.BACKUP_EXCLUDED,
            "report_sections": (
                [
                    {
                        "section": section,
                        "created": report["created"].get(section, 0),
                        "updated": report["updated"].get(section, 0),
                    }
                    for section in services.BACKUP_SECTIONS
                ]
                if report else []
            ),
        },
    )


@staff_required
def backup_download(request):
    """GET backup/download/ -- whole-school backup JSON (staff)."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    import json
    from datetime import date

    payload = services.export_backup()
    response = HttpResponse(
        json.dumps(payload, indent=2),
        content_type="application/json",
    )
    response["Content-Disposition"] = (
        f'attachment; filename="eduassess-backup-{date.today().isoformat()}.json"'
    )
    return response


def _audit_filter_values(request):
    """(form, values) for audit filters; values None when invalid."""
    form = AuditFilterForm(request.GET)
    if not form.is_valid():
        return form, None
    return form, {
        "action": form.cleaned_data.get("action") or "",
        "actor": form.cleaned_data.get("actor") or "",
        "date_from": form.cleaned_data.get("date_from"),
        "date_to": form.cleaned_data.get("date_to"),
    }


@staff_required
def audit_log_page(request):
    """Audit viewer: filter by action, actor and date range (staff)."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    form, values = _audit_filter_values(request)
    entries = []
    if values is not None:
        entries = list(services.audit_entries(**values, limit=200))
    else:
        messages.error(request, "Invalid audit filter values.")
    return render(
        request,
        "eduassess_django/audit.html",
        {
            "form": form,
            "entries": entries,
            "actions": services.audit_actions(),
            "selected_action": request.GET.get("action", ""),
            "query_string": request.GET.urlencode(),
        },
    )


@staff_required
def audit_csv(request):
    """GET audit.csv with the viewer's filters -- staff CSV export."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    _form, values = _audit_filter_values(request)
    if values is None:
        return HttpResponse(
            "Invalid audit filter values (dates must be YYYY-MM-DD, "
            "from <= to).",
            status=400,
            content_type="text/plain; charset=utf-8",
        )
    entries = services.audit_entries(**values, limit=5000)
    response = HttpResponse(
        services.audit_csv_text(entries),
        content_type="text/csv; charset=utf-8",
    )
    response["Content-Disposition"] = 'attachment; filename="audit-log.csv"'
    return response


@api_staff_required
@api_auth_required("read")
def api_health(request):
    """GET api/health/ -- version/db/AI-presence/counts JSON.

    Staff session or read-scoped API key, like the other API views.
    ``ai_configured`` reports key presence only, never the key.
    """
    return JsonResponse(services.health_status())


@staff_required
def school_settings_page(request):
    """Edit school settings (staff); effective values prefilled.

    Saving stores the SchoolSettings singleton, which then wins over
    ``EDUASSESS_*`` Django settings and the core defaults (see
    ``services.effective_school_settings``). Until the first save,
    nothing is stored and behaviour is unchanged.
    """
    if _admin_scope_denied(request):
        return _forbidden_html()
    import json

    branding_error = ""
    try:
        branding = services.effective_branding()
        layout = services.effective_layout()
    except ValueError as exc:
        # Misconfigured EDUASSESS_BRANDING/EDUASSESS_REPORT_LAYOUT:
        # show the error and prefill defaults so staff can fix it here
        # (saving stores a row, which then wins over server settings).
        branding_error = str(exc)
        branding = layout = None
    if request.method == "POST" and request.POST.get("action") in (
        "add_component", "delete_component",
    ):
        # v1.5 CA component configuration, managed on this page.
        from .models import AssessmentComponent

        if request.POST["action"] == "add_component":
            try:
                component = AssessmentComponent(
                    name=(request.POST.get("component_name") or "").strip(),
                    max_score=float(request.POST.get("component_max") or ""),
                    weight=float(request.POST.get("component_weight") or ""),
                )
                component.full_clean()
            except (TypeError, ValueError) as exc:
                messages.error(
                    request,
                    "Component not added: name, a positive maximum "
                    f"and a positive weight are required ({exc}).",
                )
            except Exception as exc:  # ValidationError from full_clean
                messages.error(request, f"Component not added: {exc}")
            else:
                component.save()
                services.bump_cache_version()
                messages.success(
                    request,
                    f"CA component {component.name!r} added. Recorded "
                    "component scores now derive the CA total and win "
                    "over manual CA.",
                )
        else:
            raw_id = (request.POST.get("component_id") or "").strip()
            component = (
                AssessmentComponent.objects.filter(pk=int(raw_id)).first()
                if raw_id.isdigit() else None
            )
            if component is None:
                messages.error(request, "Component not found.")
            else:
                name = component.name
                component.delete()
                services.bump_cache_version()
                messages.success(
                    request,
                    f"CA component {name!r} deleted, with its recorded "
                    "scores. Manual CA applies again where no "
                    "components remain.",
                )
        return redirect("eduassess:school_settings")
    if request.method == "POST":
        form = SchoolSettingsForm(request.POST)
        if form.is_valid():
            services.save_school_settings(
                form.settings_values(), actor=request.user
            )
            messages.success(
                request,
                "School settings saved. They now apply to grading, "
                "the score grid, domain traits, promotion rules, "
                "branding and report layout.",
            )
            return redirect("eduassess:school_settings")
    else:
        effective = services.effective_school_settings()
        branding_dict = services.branding_to_dict(branding) if branding else {}
        layout_dict = services.layout_to_dict(layout) if layout else {}
        form = SchoolSettingsForm(initial={
            "ca_weight": effective["ca_weight"],
            "exam_weight": effective["exam_weight"],
            "ca_max": effective["ca_max"],
            "exam_max": effective["exam_max"],
            "grade_bands": json.dumps(effective["grade_bands"], indent=2),
            "domain_traits": json.dumps(
                effective["domain_traits"], indent=2
            ),
            "promotion_rules": json.dumps(
                effective["promotion_rules"], indent=2
            ),
            "gpa_scale": json.dumps(
                effective.get("gpa_scale") or [], indent=2
            ),
            "intervention_rules": json.dumps(
                effective.get("intervention_rules") or {}, indent=2
            ),
            "school_name": branding_dict.get("name", ""),
            "motto": branding_dict.get("motto", ""),
            "address": branding_dict.get("address", ""),
            "primary_colour": branding_dict.get(
                "primary_colour", "#1a5276"
            ),
            "logo_url": branding_dict.get("logo_url", ""),
            "report_layout": layout_dict.get("layout", "classic"),
            "show_domains": layout_dict.get("show_domains", True),
            "show_attendance": layout_dict.get("show_attendance", True),
            "show_remarks": layout_dict.get("show_remarks", True),
            "show_promotion": layout_dict.get("show_promotion", True),
            "show_position": layout_dict.get("show_position", True),
            "report_footer_text": layout_dict.get("footer_text", ""),
        })
    row = services.school_settings_row()
    try:
        source = services.effective_school_settings()["source"]
    except ValueError:
        source = "invalid (check stored settings)"
    # Contrast warning for the colour staff are looking at: the
    # submitted value on POST, else the effective colour.
    colour = None
    if request.method == "POST":
        colour = (request.POST.get("primary_colour") or "").strip() or None
    elif branding is not None:
        colour = branding.primary_colour
    contrast_warning = (
        services.branding_contrast_warning(colour) if colour else None
    )
    from .models import AssessmentComponent

    return render(
        request,
        "eduassess_django/school_settings.html",
        {
            "components": list(AssessmentComponent.objects.all()),
            "form": form,
            "source": source,
            "stored": row is not None,
            "updated_at": row.updated_at if row else None,
            "branding": branding,
            "layout": layout,
            "branding_error": branding_error,
            "contrast_warning": contrast_warning,
            "header_text_colour": services.branding_text_colour(colour),
        },
    )


# ---------------------------------------------------------------------------
# v1.1: bulk comment generation + report verification
# ---------------------------------------------------------------------------

def _api_bool(value):
    """JSON/form boolean: True only for true/1/yes/on spellings."""
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _lookup_student_for_verify(raw_student_id):
    """Student by school student_id (or pk), or None.

    Used only by the verify surfaces, whose answer is match/no-match:
    an unknown ID is a generic no-match, never an enumeration aid.
    """
    raw = str(raw_student_id or "").strip()
    if not raw:
        return None
    student = Student.objects.filter(student_id=raw).first()
    if student is None and raw.isdigit():
        student = Student.objects.filter(pk=int(raw)).first()
    return student


@staff_required
def bulk_generate(request):
    """Bulk-generate pending comment suggestions for one class.

    Eligible students only (scores in period, no pending/approved/
    edited comment); re-running is idempotent, dry-run writes
    nothing, and nothing is auto-approved. Rate-limited like single
    generation; teacher-scope checked when enforcement is on.
    """
    report = None
    scope_user = _scope_user(request)
    if request.method == "POST":
        raw_class_id = (request.POST.get("school_class") or "").strip()
        if raw_class_id.isdigit() and not services.can_access_class(
            scope_user, int(raw_class_id)
        ):
            return _forbidden_html()
        form = BulkGenerateForm(request.POST)
        form.fields["school_class"].queryset = services.scoped_classes_qs(
            scope_user
        )
        if form.is_valid():
            limit_result = ratelimit.check_setting_rate_limit(
                request, "EDUASSESS_RATE_LIMIT_GENERATE",
                _generate_bucket(request),
            )
            if not limit_result.allowed:
                messages.error(
                    request,
                    "Too many comment generation requests. Please wait "
                    f"{limit_result.retry_after} seconds and try again.",
                )
            else:
                data = form.cleaned_data
                try:
                    report = services.bulk_generate_comments(
                        data["school_class"].pk, data["term"],
                        session=data["session"], actor=request.user,
                        source=data["source"], dry_run=data["dry_run"],
                    )
                except PermissionError:
                    return _forbidden_html()
                except (AIError, ValueError) as exc:
                    messages.error(
                        request, f"Bulk generation failed: {exc}"
                    )
                else:
                    counts = report["counts"]
                    if report["dry_run"]:
                        messages.success(
                            request,
                            "Dry run: "
                            f"{counts['would_generate']} student(s) would "
                            f"be generated for, {counts['skipped']} "
                            "skipped. Nothing was written.",
                        )
                    else:
                        messages.success(
                            request,
                            f"Generated {counts['generated']} pending "
                            f"suggestion(s), {counts['skipped']} skipped, "
                            f"{counts['failed']} failed. Nothing is "
                            "approved until a teacher reviews it.",
                        )
    else:
        form = BulkGenerateForm(initial={
            "term": _term_from(request), "session": _session_from(request),
        })
        form.fields["school_class"].queryset = services.scoped_classes_qs(
            scope_user
        )
    return render(
        request, "eduassess_django/bulk_generate.html",
        {"form": form, "report": report},
    )


@api_staff_required
@api_auth_required("generate")
@require_POST
def api_bulk_generate_comments(request):
    """POST api/bulk-generate-comments/ -- bulk generation report JSON.

    Body (JSON or form): ``class_id``, ``term``, ``session``,
    ``source`` (``ai`` default / ``template``), ``dry_run``.
    Generate-scoped (staff session or generate API key; keys are
    unaffected by teacher scope, staff sessions are scope-checked),
    rate-limited like single generation.
    """
    limit_result = ratelimit.check_setting_rate_limit(
        request, "EDUASSESS_RATE_LIMIT_GENERATE", _generate_bucket(request)
    )
    if not limit_result.allowed:
        return _rate_limited_json(limit_result)
    params = _api_params(request)
    raw_class_id = (
        params.get("class_id") or params.get("school_class_id")
        or params.get("school_class") or ""
    )
    if not str(raw_class_id).strip().isdigit():
        return JsonResponse(
            {"error": "class_id is required", "code": "invalid_request"},
            status=400,
        )
    class_id = int(str(raw_class_id).strip())
    if not services.can_access_class(_scope_user(request), class_id):
        return _forbidden_json()
    source = str(params.get("source") or "ai").strip().lower()
    if source not in ("ai", "template"):
        return JsonResponse(
            {"error": "source must be 'ai' or 'template'",
             "code": "invalid_request"},
            status=400,
        )
    try:
        report = services.bulk_generate_comments(
            class_id,
            services.normalise_term(params.get("term")),
            session=services.normalise_session(params.get("session")),
            actor=_api_actor(request),
            source=source,
            dry_run=_api_bool(params.get("dry_run")),
            style=str(params.get("style") or "").strip() or None,
            language=str(params.get("language") or "").strip() or None,
        )
    except PermissionError:
        return _forbidden_json()
    except ValueError as exc:
        return JsonResponse(
            {"error": str(exc), "code": "invalid_request"}, status=400
        )
    return JsonResponse(report)


@staff_required
def verify_report(request):
    """Staff page: check a printed report verification code.

    Match/no-match only. An unknown student ID is a generic
    no-match; a known student in an unassigned class is a clear 403
    when teacher-scope enforcement is on. Rate-limited
    (``EDUASSESS_RATE_LIMIT_VERIFY``); attempts are audited without
    the code value.
    """
    form = VerifyReportForm(initial={
        "term": _term_from(request), "session": _session_from(request),
    })
    match = None
    searched = None
    if request.method == "POST":
        form = VerifyReportForm(request.POST)
        if form.is_valid():
            limit_result = ratelimit.check_setting_rate_limit(
                request, "EDUASSESS_RATE_LIMIT_VERIFY",
                _verify_bucket(request),
            )
            if not limit_result.allowed:
                return _rate_limited_text(limit_result)
            data = form.cleaned_data
            searched = {
                "student_id": data["student_id"],
                "term": data["term"],
                "session": data["session"],
            }
            student = _lookup_student_for_verify(data["student_id"])
            if student is not None and _student_scope_denied(request, student):
                return _forbidden_html()
            if student is None:
                services.audit_verification_attempt(
                    request.user, None, data["term"], data["session"], False
                )
                match = False
            else:
                match = services.verify_report_code_for_student(
                    student, data["code"], term=data["term"],
                    session=data["session"], actor=request.user,
                )
    return render(
        request, "eduassess_django/verify_report.html",
        {"form": form, "match": match, "searched": searched},
    )


@api_staff_required
@api_auth_required("read")
@require_POST
def api_verify_report(request):
    """POST api/verify-report/ -- ``{"match": bool}`` only.

    Body (JSON or form): ``student_id``, ``term``, ``session``,
    ``code``. Read-scoped; staff sessions are teacher-scope checked
    (unassigned student = 403), API keys are unaffected by scope.
    Unknown student IDs return a generic ``{"match": false}``.
    Rate-limited (``EDUASSESS_RATE_LIMIT_VERIFY``).
    """
    limit_result = ratelimit.check_setting_rate_limit(
        request, "EDUASSESS_RATE_LIMIT_VERIFY", _verify_bucket(request)
    )
    if not limit_result.allowed:
        return _rate_limited_json(limit_result)
    params = _api_params(request)
    term = services.normalise_term(params.get("term"))
    session = services.normalise_session(params.get("session"))
    code = params.get("code") or params.get("verification_code") or ""
    student = _lookup_student_for_verify(params.get("student_id"))
    if student is not None and _student_scope_denied(request, student):
        return _forbidden_json()
    if student is None:
        services.audit_verification_attempt(
            _api_actor(request), None, term, session, False
        )
        match = False
    else:
        match = services.verify_report_code_for_student(
            student, str(code), term=term, session=session,
            actor=_api_actor(request),
        )
    return JsonResponse({"match": match, "term": term, "session": session})
