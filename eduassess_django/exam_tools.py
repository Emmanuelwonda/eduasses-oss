"""v1.6 staff/guardian surfaces: exam timetable, ID cards, data quality.

* ``exam-timetable/`` -- staff list per class, add/delete slots.
  Adding runs the core clash detector
  (``eduassess.timetable.detect_clashes``) against every slot already
  scheduled that date (class, venue and invigilator clashes can cross
  classes). A clashing slot is **not** saved silently: the page
  re-renders with the clash warnings and only an explicit
  confirmation checkbox saves it anyway. Blocked attempts, confirmed
  clashes, plain creations and deletions are all audited.
  ``exam-timetable/print/`` + ``.pdf`` render one class's timetable
  through the core renderers, branding applied.
* ``portal/students/<pk>/timetable/`` -- a guardian sees the exam
  timetable of their own child's class only; any other student is a
  plain 404, exactly like the other portal routes.
* ``id-cards/`` (+ ``id-cards/print/`` HTML sheet and
  ``id-cards/print.pdf``) -- bulk student ID cards for one class,
  active students only, rendered by ``eduassess.id_cards`` with the
  core ``id_card_code`` printed on each card.
* ``data-quality/`` (+ ``data-quality.csv``) -- staff checks with
  denominators: missing scores per subject, pending-comment ageing,
  duplicate names/IDs, attendance gaps, orphan subject
  registrations and stale guardian links. Every row carries a count,
  a denominator, a percentage and a link to the surface that fixes it.

Teacher scope (v1.1, opt-in) is respected throughout: scoped staff
only see/act on assigned classes, and asking for an unassigned class
is forbidden rather than silently emptied. The one deliberate
exception is clash detection, which must consider other classes'
slots on the same date to catch venue/invigilator clashes; warnings
about slots outside the teacher's classes are genericised so no other
class's details leak. Data-quality checks are likewise limited to
assigned classes when scope applies (classless students/registrations
are then out of view, as on every scoped surface).
"""
from __future__ import annotations

import csv
import datetime
import io
from collections import Counter, defaultdict

from django.contrib import messages
from django.db.models import Count
from django.http import Http404, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from eduassess.security import escape_csv_cell

from . import services
from .models import (
    Attendance, AttendanceRecord, CommentApproval, ExamSlot,
    GuardianAccessLink, Score, SchoolClass, Student,
    StudentSubjectRegistration, Subject,
)
from .portal import _child_or_404, guardian_required
from .views import (
    _branding, _branding_context, _filters, _forbidden_html,
    _scope_user, staff_required,
)

__all__ = [
    "exam_timetable_page", "exam_timetable_print",
    "exam_timetable_pdf", "portal_timetable",
    "id_cards_page", "id_cards_print", "id_cards_pdf",
    "data_quality_page", "data_quality_csv", "data_quality_rows",
    "data_quality_csv_text",
]


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _class_id_or_none(raw):
    raw = (raw or "").strip()
    return int(raw) if raw.isdigit() else None


def _selected_class(request, class_id):
    """The requested class, 404 if unknown (None = no selection)."""
    if class_id is None:
        return None
    school_class = SchoolClass.objects.filter(pk=class_id).first()
    if school_class is None:
        raise Http404("class not found")
    return school_class


def _scope_denied(request, class_id):
    return class_id is not None and not services.can_access_class(
        _scope_user(request), class_id
    )


def _period_query(term, session, class_id=None):
    from urllib.parse import urlencode

    params = {"term": term}
    if session:
        params["session"] = session
    if class_id:
        params["class_id"] = class_id
    return urlencode(params)


def _slot_info(row):
    """Core ``ExamSlotInfo`` for a stored (or unsaved) ExamSlot row."""
    from eduassess.timetable import ExamSlotInfo

    return ExamSlotInfo(
        id=row.pk,
        class_name=str(row.school_class),
        subject=row.subject.name,
        exam_date=row.exam_date,
        start_time=row.start_time.strftime("%H:%M"),
        duration_minutes=row.duration_minutes,
        venue=row.venue or "",
        invigilator=row.invigilator or "",
    )


def _slot_end_label(row):
    from eduassess.timetable import slot_end_time

    try:
        return str(slot_end_time(_slot_info(row)))
    except Exception:
        end = (
            datetime.datetime.combine(row.exam_date, row.start_time)
            + datetime.timedelta(minutes=row.duration_minutes)
        )
        return end.strftime("%H:%M")


def _slots_qs(term=None, session=None, school_class=None):
    qs = ExamSlot.objects.select_related("school_class", "subject")
    if term is not None:
        qs = qs.filter(term=term, session=session or "")
    if school_class is not None:
        qs = qs.filter(school_class=school_class)
    return qs.order_by(
        "exam_date", "start_time", "school_class__name", "subject__name",
        "id",
    )


# ---------------------------------------------------------------------------
# Exam timetable (staff)
# ---------------------------------------------------------------------------

def _timetable_context(request, term, session, school_class,
                       form_values=None, clash_warnings=()):
    classes = list(services.scoped_classes_qs(_scope_user(request)))
    shown = [school_class] if school_class is not None else classes
    slots = list(
        _slots_qs(term, session).filter(
            school_class_id__in=[row.pk for row in shown]
        )
    )
    by_class = defaultdict(list)
    for slot in slots:
        slot.end_label = _slot_end_label(slot)
        by_class[slot.school_class_id].append(slot)
    return {
        "term": term,
        "session": session,
        "classes": classes,
        "subjects": Subject.objects.all(),
        "selected_class_id": school_class.pk if school_class else None,
        "groups": [
            {"school_class": row, "slots": by_class.get(row.pk, [])}
            for row in shown
        ],
        "form": form_values or {},
        "clash_warnings": list(clash_warnings),
        "print_query": _period_query(
            term, session, school_class.pk if school_class else None
        ),
    }


def _parse_slot_form(request):
    """Validated unsaved ExamSlot from POST, or raise ValueError."""
    class_id = _class_id_or_none(request.POST.get("class_id"))
    if class_id is None:
        raise ValueError("Choose a class for the exam slot.")
    if _scope_denied(request, class_id):
        raise PermissionError("class not assigned")
    school_class = SchoolClass.objects.filter(pk=class_id).first()
    if school_class is None:
        raise ValueError("That class does not exist.")
    subject_id = _class_id_or_none(request.POST.get("subject_id"))
    subject = (
        Subject.objects.filter(pk=subject_id).first()
        if subject_id is not None else None
    )
    if subject is None:
        raise ValueError("Choose a subject for the exam slot.")
    try:
        exam_date = datetime.date.fromisoformat(
            (request.POST.get("exam_date") or "").strip()
        )
    except ValueError:
        raise ValueError("Exam date must be a date (YYYY-MM-DD).")
    raw_time = (request.POST.get("start_time") or "").strip()
    try:
        start_time = datetime.datetime.strptime(
            raw_time, "%H:%M"
        ).time()
    except ValueError:
        raise ValueError("Start time must be HH:MM (24-hour).")
    raw_duration = (request.POST.get("duration_minutes") or "").strip()
    if not raw_duration.isdigit() or not (
        1 <= int(raw_duration) <= 720
    ):
        raise ValueError(
            "Duration must be a whole number of minutes, 1 to 720."
        )
    return ExamSlot(
        school_class=school_class,
        subject=subject,
        term=services.normalise_term(request.POST.get("term")),
        session=services.normalise_session(request.POST.get("session")),
        exam_date=exam_date,
        start_time=start_time,
        duration_minutes=int(raw_duration),
        venue=(request.POST.get("venue") or "").strip()[:100],
        invigilator=(request.POST.get("invigilator") or "").strip()[:200],
        created_by=request.user,
    )


def _clash_warnings(request, candidate):
    """Core clash messages for the candidate vs same-date slots.

    Detection considers every class's slots that date (venue and
    invigilator clashes cross classes); a warning naming a slot
    outside the teacher's assigned classes is genericised.
    """
    from eduassess.timetable import detect_clashes

    existing = list(
        _slots_qs().filter(exam_date=candidate.exam_date)
    )
    infos = [_slot_info(candidate)] + [_slot_info(row) for row in existing]
    by_id = {row.pk: row for row in existing}
    warnings = []
    for clash in detect_clashes(infos):
        other_id = (
            clash.second_id if clash.first_id is None else clash.first_id
        )
        other = by_id.get(other_id)
        if other is not None and _scope_denied(
            request, other.school_class_id
        ):
            warnings.append(
                "Clashes with another scheduled exam that day "
                "(details are outside your assigned classes)."
            )
        else:
            warnings.append(str(clash.message))
    return warnings


@staff_required
def exam_timetable_page(request):
    """GET/POST exam-timetable/ -- list per class, add, delete."""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        if action == "delete":
            return _delete_slot(request)
        if action == "add":
            return _add_slot(request)
        messages.error(request, "Unknown timetable action.")
        return redirect("eduassess:exam_timetable")
    term, session, class_id = _filters(request)
    if _scope_denied(request, class_id):
        return _forbidden_html()
    school_class = _selected_class(request, class_id)
    return render(
        request,
        "eduassess_django/exam_timetable.html",
        _timetable_context(request, term, session, school_class),
    )


def _add_slot(request):
    term = services.normalise_term(request.POST.get("term"))
    session = services.normalise_session(request.POST.get("session"))
    form_values = {
        key: (request.POST.get(key) or "")
        for key in (
            "class_id", "subject_id", "exam_date", "start_time",
            "duration_minutes", "venue", "invigilator",
        )
    }
    try:
        candidate = _parse_slot_form(request)
    except PermissionError:
        return _forbidden_html()
    except ValueError as exc:
        messages.error(request, str(exc))
        school_class = None
        class_id = _class_id_or_none(form_values["class_id"])
        if class_id is not None and not _scope_denied(request, class_id):
            school_class = SchoolClass.objects.filter(
                pk=class_id
            ).first()
        return render(
            request,
            "eduassess_django/exam_timetable.html",
            _timetable_context(
                request, term, session, school_class,
                form_values=form_values,
            ),
            status=400,
        )
    warnings = _clash_warnings(request, candidate)
    confirmed = (request.POST.get("confirm_clash") or "") == "1"
    detail = (
        f"{candidate.school_class} {candidate.subject} "
        f"{candidate.exam_date} {candidate.start_time:%H:%M} "
        f"({candidate.duration_minutes} min"
        + (f", venue {candidate.venue}" if candidate.venue else "")
        + (
            f", invigilator {candidate.invigilator}"
            if candidate.invigilator else ""
        )
        + f"; {session} {term})".replace("(; ", "(").replace("  ", " ")
    )
    if warnings and not confirmed:
        services._write_audit(
            "exam_slot_clash_blocked",
            actor=request.user,
            detail=(
                f"Exam slot NOT saved (clash not confirmed): {detail}. "
                f"Warnings: {'; '.join(warnings)}"
            ),
        )
        messages.error(
            request,
            "This exam slot clashes with an existing slot and was "
            "not saved. Review the warnings, then tick the "
            "confirmation box to save it anyway.",
        )
        return render(
            request,
            "eduassess_django/exam_timetable.html",
            _timetable_context(
                request, term, session, candidate.school_class,
                form_values=form_values, clash_warnings=warnings,
            ),
        )
    candidate.save()
    services._write_audit(
        "exam_slot_created",
        actor=request.user,
        detail=(
            f"Exam slot saved: {detail}."
            + (
                " Saved despite clash warnings after explicit "
                f"confirmation: {'; '.join(warnings)}"
                if warnings else ""
            )
        ),
    )
    messages.success(
        request,
        f"Exam slot saved for {candidate.school_class} "
        f"{candidate.subject} on {candidate.exam_date}."
        + (" (clash confirmed)" if warnings else ""),
    )
    url = reverse("eduassess:exam_timetable")
    return redirect(
        f"{url}?{_period_query(term, session, candidate.school_class_id)}"
    )


@require_POST
def _delete_slot(request):
    slot_id = _class_id_or_none(request.POST.get("slot_id"))
    slot = get_object_or_404(
        ExamSlot.objects.select_related("school_class", "subject"),
        pk=slot_id,
    )
    if _scope_denied(request, slot.school_class_id):
        return _forbidden_html()
    detail = (
        f"{slot.school_class} {slot.subject} {slot.exam_date} "
        f"{slot.start_time:%H:%M} ({slot.duration_minutes} min; "
        f"{slot.session} {slot.term})"
    )
    term, session, class_id = slot.term, slot.session, slot.school_class_id
    slot.delete()
    services._write_audit(
        "exam_slot_deleted", actor=request.user,
        detail=f"Exam slot deleted: {detail}.",
    )
    messages.success(request, "Exam slot deleted.")
    url = reverse("eduassess:exam_timetable")
    return redirect(f"{url}?{_period_query(term, session, class_id)}")


def _render_timetable(request, as_pdf, school_class, term, session):
    from eduassess.timetable import (
        render_timetable_html, render_timetable_pdf,
    )

    slots = [
        _slot_info(row)
        for row in _slots_qs(term, session, school_class)
    ]
    kwargs = {
        "class_name": str(school_class),
        "branding": _branding(),
    }
    if as_pdf:
        response = HttpResponse(
            render_timetable_pdf(slots, **kwargs),
            content_type="application/pdf",
        )
        response["Content-Disposition"] = (
            f'attachment; filename="exam-timetable-'
            f'{school_class.pk}.pdf"'
        )
        return response
    return HttpResponse(
        render_timetable_html(slots, **kwargs),
        content_type="text/html; charset=utf-8",
    )


def _printable_timetable(request, as_pdf):
    term, session, class_id = _filters(request)
    if class_id is None:
        return HttpResponse(
            "Choose a class (class_id) for the printable timetable.",
            status=400, content_type="text/plain; charset=utf-8",
        )
    if _scope_denied(request, class_id):
        return _forbidden_html()
    school_class = _selected_class(request, class_id)
    return _render_timetable(request, as_pdf, school_class, term, session)


@staff_required
def exam_timetable_print(request):
    """GET exam-timetable/print/?class_id=&term=&session= -- HTML."""
    return _printable_timetable(request, as_pdf=False)


@staff_required
def exam_timetable_pdf(request):
    """GET exam-timetable/print.pdf?... -- same timetable as PDF."""
    return _printable_timetable(request, as_pdf=True)


@guardian_required
def portal_timetable(request, pk):
    """GET portal/students/<pk>/timetable/ -- own child's class only.

    Any student who is not the guardian's child is a plain 404.
    Shows every term by default; ``?term=&session=`` narrows it.
    """
    student = _child_or_404(request.guardian_profile, pk)
    term = (request.GET.get("term") or "").strip()
    session = (request.GET.get("session") or "").strip()
    slots = []
    if student.school_class_id:
        qs = _slots_qs(school_class=student.school_class)
        if term:
            qs = qs.filter(
                term=services.normalise_term(term),
                session=services.normalise_session(session),
            )
        slots = list(qs)
        for slot in slots:
            slot.end_label = _slot_end_label(slot)
    context = _branding_context()
    context.update({
        "student": student,
        "slots": slots,
        "term": term,
        "session": session,
    })
    return render(
        request, "eduassess_django/portal_timetable.html", context
    )


# ---------------------------------------------------------------------------
# Student ID cards (staff)
# ---------------------------------------------------------------------------

@staff_required
def id_cards_page(request):
    """GET id-cards/ -- chooser for bulk ID-card sheets."""
    return render(
        request,
        "eduassess_django/id_cards.html",
        {"classes": services.scoped_classes_qs(_scope_user(request))},
    )


def _render_id_cards(request, as_pdf):
    from eduassess.id_cards import (
        IdCard, id_card_code, render_id_card_sheet_html,
        render_id_cards_pdf,
    )

    class_id = _class_id_or_none(request.GET.get("class_id"))
    if class_id is None:
        return HttpResponse(
            "Choose a class (class_id) for the ID cards.",
            status=400, content_type="text/plain; charset=utf-8",
        )
    if _scope_denied(request, class_id):
        return _forbidden_html()
    school_class = _selected_class(request, class_id)
    class_name = str(school_class)
    cards = [
        IdCard(
            name=row.full_name,
            class_name=class_name,
            student_id=row.student_id,
            code=id_card_code(row.student_id, class_name),
        )
        for row in Student.objects.filter(
            school_class=school_class, is_active=True
        ).order_by("full_name", "student_id")
    ]
    if as_pdf:
        response = HttpResponse(
            render_id_cards_pdf(cards, branding=_branding()),
            content_type="application/pdf",
        )
        response["Content-Disposition"] = (
            f'attachment; filename="id-cards-{school_class.pk}.pdf"'
        )
        return response
    return HttpResponse(
        render_id_card_sheet_html(cards, branding=_branding()),
        content_type="text/html; charset=utf-8",
    )


@staff_required
def id_cards_print(request):
    """GET id-cards/print/?class_id= -- printable HTML sheet."""
    return _render_id_cards(request, as_pdf=False)


@staff_required
def id_cards_pdf(request):
    """GET id-cards/print.pdf?class_id= -- same cards as PDF."""
    return _render_id_cards(request, as_pdf=True)


# ---------------------------------------------------------------------------
# Data-quality dashboard (staff)
# ---------------------------------------------------------------------------

def _fix_url(name, term, session, class_id=None):
    try:
        url = reverse(f"eduassess:{name}")
    except Exception:
        return ""
    return f"{url}?{_period_query(term, session, class_id)}"


def _row(check, detail, count, denominator, fix_label, fix_url):
    return {
        "check": check,
        "detail": detail,
        "count": int(count),
        "denominator": int(denominator),
        "percent": (
            round(100.0 * count / denominator, 1) if denominator else None
        ),
        "fix_label": fix_label,
        "fix_url": fix_url,
    }


def data_quality_rows(term, session="", user=None, class_id=None):
    """Data-quality checks with denominators for one term/session.

    Scoped to ``user``'s assigned classes when teacher-scope
    enforcement applies (and to ``class_id`` when given). Missing
    scores honour subject registrations: a student with any
    registration for the period is expected only in registered
    subjects; a student with none is expected in every subject (the
    pre-registration semantics used everywhere else).
    """
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    classes = services.scoped_classes_qs(user)
    if class_id is not None:
        classes = classes.filter(pk=class_id)
    class_ids = list(classes.values_list("pk", flat=True))
    students = list(
        Student.objects.filter(
            is_active=True, school_class_id__in=class_ids
        ).select_related("school_class")
    )
    student_ids = [row.pk for row in students]
    rows = []

    # -- Missing scores, per subject -------------------------------------
    subjects = list(Subject.objects.all())
    registrations = defaultdict(set)
    for student_pk, subject_pk in (
        StudentSubjectRegistration.objects.filter(
            student_id__in=student_ids, term=term, session=session
        ).values_list("student_id", "subject_id")
    ):
        registrations[student_pk].add(subject_pk)
    scored = set(
        Score.objects.filter(
            student_id__in=student_ids, term=term, session=session
        ).values_list("student_id", "subject_id")
    )
    if not subjects:
        rows.append(_row(
            "Students missing scores",
            "No subjects exist yet, so no scores can be recorded.",
            0, 0, "Import / set up subjects",
            _fix_url("csv_import", term, session, class_id),
        ))
    for subject in subjects:
        expected = [
            row for row in students
            if not registrations.get(row.pk)
            or subject.pk in registrations[row.pk]
        ]
        missing = [
            row for row in expected
            if (row.pk, subject.pk) not in scored
        ]
        rows.append(_row(
            "Students missing scores",
            f"{subject.name}: active students expected in this "
            f"subject with no score for {session} {term}".replace(
                "  ", " "
            ).strip() + ".",
            len(missing), len(expected),
            "Score grid",
            _fix_url("score_grid", term, session, class_id),
        ))

    # -- Pending comment ageing -------------------------------------------
    pending = list(
        CommentApproval.objects.filter(
            student_id__in=student_ids, term=term, session=session,
            status=CommentApproval.Status.PENDING,
        ).values_list("created_at", flat=True)
    )
    now = timezone.now()
    if now.tzinfo is None:
        now = now.replace(tzinfo=datetime.timezone.utc)
    buckets = Counter()
    for created_at in pending:
        moment = created_at
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=datetime.timezone.utc)
        age_days = (now - moment).days
        if age_days <= 7:
            buckets["0-7 days"] += 1
        elif age_days <= 30:
            buckets["8-30 days"] += 1
        else:
            buckets[">30 days"] += 1
    for label in ("0-7 days", "8-30 days", ">30 days"):
        rows.append(_row(
            "Unapproved (pending) comments by age",
            f"Pending comments aged {label} (of all pending comments "
            f"for {session} {term})".replace("  ", " ").strip() + ".",
            buckets[label], len(pending),
            "Results (approve comments)",
            _fix_url("results", term, session, class_id),
        ))

    # -- Duplicates ---------------------------------------------------------
    name_groups = Counter(
        (row.school_class_id, row.full_name.strip().lower())
        for row in students
    )
    duplicate_name_students = sum(
        count for count in name_groups.values() if count > 1
    )
    duplicate_groups = sum(
        1 for count in name_groups.values() if count > 1
    )
    rows.append(_row(
        "Duplicate student names within a class",
        f"{duplicate_groups} name(s) shared by more than one active "
        "student in the same class; count is students involved. "
        "Same names can be legitimate -- check before merging.",
        duplicate_name_students, len(students),
        "Results",
        _fix_url("results", term, session, class_id),
    ))
    duplicate_ids = (
        Student.objects.filter(pk__in=student_ids)
        .values("student_id")
        .annotate(n=Count("id"))
        .filter(n__gt=1)
        .count()
    )
    rows.append(_row(
        "Duplicate student IDs",
        "student_id is unique in the database, so this should "
        "always be zero; the check guards imported/restored data.",
        duplicate_ids, len(students),
        "Results",
        _fix_url("results", term, session, class_id),
    ))

    # -- Attendance gaps ----------------------------------------------------
    register_student_ids = set(
        AttendanceRecord.objects.filter(
            student_id__in=student_ids, term=term, session=session
        ).values_list("student_id", flat=True)
    )
    classes_with_register = {
        row.school_class_id for row in students
        if row.pk in register_student_ids
    }
    register_expected = [
        row for row in students
        if row.school_class_id in classes_with_register
    ]
    register_gaps = [
        row for row in register_expected
        if row.pk not in register_student_ids
    ]
    rows.append(_row(
        "Attendance register gaps",
        "Active students with no daily register records this term "
        "while classmates have some (students in classes with no "
        "register at all are excluded from the denominator).",
        len(register_gaps), len(register_expected),
        "Attendance register",
        _fix_url("attendance_register", term, session, class_id),
    ))
    summary_student_ids = set(
        Attendance.objects.filter(
            student_id__in=student_ids, term=term, session=session
        ).values_list("student_id", flat=True)
    )
    rows.append(_row(
        "Attendance summary missing",
        "Active students with no recorded term attendance summary "
        "(a daily-register derivation may still cover the report).",
        len(students) - len(summary_student_ids), len(students),
        "Attendance register",
        _fix_url("attendance_register", term, session, class_id),
    ))

    # -- Orphan registrations ----------------------------------------------
    period_registrations = StudentSubjectRegistration.objects.filter(
        term=term, session=session
    ).select_related("student")
    if class_id is not None or services.teacher_scope_applies(user):
        period_registrations = period_registrations.filter(
            student__school_class_id__in=class_ids
        )
    registrations_list = list(period_registrations)
    orphans = [
        row for row in registrations_list
        if not row.student.is_active or not row.student.school_class_id
    ]
    rows.append(_row(
        "Orphan subject registrations",
        "Registrations whose student is inactive or has no class, "
        "so the registration cannot line up with a class timetable "
        "or broadsheet.",
        len(orphans), len(registrations_list),
        "Subject registration",
        _fix_url("subject_registration", term, session, class_id),
    ))

    # -- Stale guardian links ----------------------------------------------
    links = GuardianAccessLink.objects.filter(
        student_id__in=student_ids
    )
    total_links = links.count()
    revoked = links.filter(revoked_at__isnull=False).count()
    expired = links.filter(
        revoked_at__isnull=True, expires_at__lte=timezone.now()
    ).count()
    rows.append(_row(
        "Stale guardian links (expired)",
        "Guardian report links past their expiry and not revoked.",
        expired, total_links,
        "Guardian portal admin",
        _fix_url("guardian_admin", term, session),
    ))
    rows.append(_row(
        "Stale guardian links (revoked)",
        "Guardian report links that were revoked.",
        revoked, total_links,
        "Guardian portal admin",
        _fix_url("guardian_admin", term, session),
    ))
    return rows


def data_quality_csv_text(rows) -> str:
    """Data-quality rows as CSV, formula-injection escaped."""
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow([
        "check", "detail", "count", "denominator", "percent",
        "fix", "fix_url",
    ])
    for row in rows:
        writer.writerow([
            escape_csv_cell(row["check"]),
            escape_csv_cell(row["detail"]),
            row["count"],
            row["denominator"],
            "" if row["percent"] is None else row["percent"],
            escape_csv_cell(row["fix_label"]),
            escape_csv_cell(row["fix_url"]),
        ])
    return out.getvalue()


@staff_required
def data_quality_page(request):
    """GET data-quality/?term=&session=&class_id= -- checks dashboard."""
    term, session, class_id = _filters(request)
    if _scope_denied(request, class_id):
        return _forbidden_html()
    _selected_class(request, class_id)
    rows = data_quality_rows(
        term, session=session, user=_scope_user(request),
        class_id=class_id,
    )
    return render(
        request,
        "eduassess_django/data_quality.html",
        {
            "term": term,
            "session": session,
            "classes": services.scoped_classes_qs(_scope_user(request)),
            "selected_class_id": class_id,
            "rows": rows,
            "csv_query": _period_query(term, session, class_id),
            "scoped": services.teacher_scope_applies(
                _scope_user(request)
            ),
        },
    )


@staff_required
def data_quality_csv(request):
    """GET data-quality.csv?... -- same rows as the page, as CSV."""
    term, session, class_id = _filters(request)
    if _scope_denied(request, class_id):
        return _forbidden_html()
    _selected_class(request, class_id)
    rows = data_quality_rows(
        term, session=session, user=_scope_user(request),
        class_id=class_id,
    )
    response = HttpResponse(
        data_quality_csv_text(rows),
        content_type="text/csv; charset=utf-8",
    )
    period = f"{session}-{term}" if session else term
    filename = f"data-quality-{period}.csv".replace(" ", "-").replace(
        "/", "-"
    )
    response["Content-Disposition"] = (
        f'attachment; filename="{filename}"'
    )
    return response
