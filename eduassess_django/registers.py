"""v1.2: daily attendance register + subject registration.

Service functions plus the staff/API views for them. The coordinator
wires these views in ``urls.py`` (``attendance_register``,
``attendance_csv``, ``subject_registration``,
``api_subject_registrations``); this module imports the shared view
decorators/helpers from ``.views`` -- ``views`` does not import this
module, so there is no cycle as long as it stays that way (wire the
URLs from here, not by re-exporting through ``views``).

Rules that matter:

* Daily register: one ``AttendanceRecord`` per student per date.
  Saving a register writes every *active* student in the class;
  students missing from the submitted statuses default to present.
  Re-saving a date updates the same rows (and moves them to the
  submitted term/session). Report-card precedence lives in
  ``services.report_extras``: an explicit ``Attendance`` summary
  wins, otherwise the summary is derived from these daily records
  (present + late = present, absent = absent, excused counts toward
  the total only -- see ``services.derived_attendance_summary``,
  re-exported here).
* Subject registration: when any registrations exist for a student
  in a term/session, only registered subjects count toward results
  (enforced in ``services.student_to_core``); with none, behaviour
  is exactly pre-v1.2. Registration writes are idempotent
  (``get_or_create`` on the unique student/subject/term/session);
  removing a registration is always an explicit call, never a side
  effect of re-assigning.
* Teacher scope (v1.1, opt-in): write services raise
  ``PermissionError`` when enforcement is on and the actor is a
  non-exempt staff user not assigned to the class/student. ``None``
  and string actors (system jobs, API-key labels) are unaffected,
  matching ``services.can_access_class``. Views turn that into the
  usual 403. The API POST is staff-session only -- the existing
  API-key scopes are read/generate, and neither is a general write
  scope, so a key cannot change registrations.
"""
from __future__ import annotations

import csv
import datetime
import io

from django.contrib import messages
from django.db import transaction
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from . import services
from .models import (
    AttendanceRecord, SchoolClass, Student, StudentSubjectRegistration,
    Subject,
)
# Re-exported: the derivation/lookup live in services (which must stay
# view-free for report_extras/student_to_core); this is their public
# v1.2 home alongside the register write services.
from .services import derived_attendance_summary, registered_subject_ids
from .views import (
    _api_params, _forbidden_html, _forbidden_json, _scope_user,
    _session_staff_or_403, _session_from, _term_from,
    api_auth_required, api_staff_required, staff_required,
)

__all__ = [
    "save_attendance_register", "register_rows",
    "derived_attendance_summary", "attendance_csv_text",
    "register_class_subjects", "set_student_electives",
    "remove_student_registration", "registered_subject_ids",
    "attendance_register", "attendance_csv", "subject_registration",
    "api_subject_registrations",
]

ATTENDANCE_STATUSES = tuple(
    value for value, _label in AttendanceRecord.Status.choices
)

_SCOPE_MESSAGE = (
    "Teacher scope: this class/student is not assigned to you. "
    "Ask an approver to assign it if you need access."
)


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

def _resolve_class(school_class):
    """SchoolClass row from a row or pk; ValueError when unknown."""
    if isinstance(school_class, SchoolClass):
        return school_class
    row = SchoolClass.objects.filter(pk=school_class).first() \
        if str(school_class).isdigit() else None
    if row is None:
        raise ValueError(f"unknown school class: {school_class!r}")
    return row


def _resolve_student(student):
    """Student row from a row or pk; ValueError when unknown."""
    if isinstance(student, Student):
        return student
    row = Student.objects.filter(pk=student).first() \
        if str(student).isdigit() else None
    if row is None:
        raise ValueError(f"unknown student: {student!r}")
    return row


def _resolve_subjects(subject_ids):
    """Subject rows for ids, validating every id before any write."""
    ids = []
    for raw in subject_ids or []:
        if isinstance(raw, Subject):
            ids.append(raw.pk)
        elif str(raw).strip().isdigit():
            ids.append(int(str(raw).strip()))
        else:
            raise ValueError(f"unknown subject id: {raw!r}")
    ids = list(dict.fromkeys(ids))  # de-dupe, keep order
    if not ids:
        raise ValueError("choose at least one subject")
    subjects = list(Subject.objects.filter(pk__in=ids))
    found = {subject.pk for subject in subjects}
    missing = [subject_id for subject_id in ids if subject_id not in found]
    if missing:
        raise ValueError(f"unknown subject id(s): {missing}")
    by_pk = {subject.pk: subject for subject in subjects}
    return [by_pk[subject_id] for subject_id in ids]


def _check_class_scope(actor, school_class):
    if not services.can_access_class(actor, school_class.pk):
        raise PermissionError(_SCOPE_MESSAGE)


def _check_student_scope(actor, student):
    if not services.can_access_student(actor, student):
        raise PermissionError(_SCOPE_MESSAGE)


def _parse_date(value):
    """A ``datetime.date`` from a date/datetime/ISO string."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    try:
        return datetime.date.fromisoformat(str(value).strip())
    except (TypeError, ValueError):
        raise ValueError(
            f"invalid date: {value!r} (expected YYYY-MM-DD)"
        ) from None


def _active_students(school_class):
    return list(
        Student.objects.filter(school_class=school_class, is_active=True)
        .order_by("full_name", "student_id")
    )


def _actor_fk(actor):
    return actor if getattr(actor, "pk", None) else None


# ---------------------------------------------------------------------------
# Daily attendance register
# ---------------------------------------------------------------------------

def save_attendance_register(school_class, date, term, session, statuses,
                             actor=None) -> dict:
    """Bulk-save one class register for one date. Returns counts.

    ``statuses`` maps student pk (int or digit string; an exact
    ``Student.student_id`` string is also accepted, with pk winning
    if a digit student_id collides with another student's pk) to a
    status in ``present``/``absent``/``late``/``excused``. Every
    active student in the class is written; students missing from
    ``statuses`` default to present, and ids that are not active
    students of this class save nothing. An invalid status value
    raises ``ValueError`` before anything is written. Existing rows
    for the date are updated in place, including their term/session,
    so re-marking a date under a corrected period moves the rows.
    One audit entry records the batch and per-status counts.
    """
    school_class = _resolve_class(school_class)
    _check_class_scope(actor, school_class)
    day = _parse_date(date)
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    statuses = dict(statuses or {})
    for value in statuses.values():
        if value not in ATTENDANCE_STATUSES:
            raise ValueError(
                f"invalid attendance status: {value!r} "
                f"(expected one of {list(ATTENDANCE_STATUSES)})"
            )
    students = _active_students(school_class)
    by_pk = {student.pk: student for student in students}
    by_student_id = {student.student_id: student for student in students}
    chosen = {}
    for key, value in statuses.items():
        student = None
        if isinstance(key, int) or str(key).strip().isdigit():
            student = by_pk.get(int(str(key).strip()))
        if student is None:
            student = by_student_id.get(str(key))
        if student is not None:
            chosen[student.pk] = value
    counts = {status: 0 for status in ATTENDANCE_STATUSES}
    created = updated = 0
    with transaction.atomic():
        for student in students:
            status = chosen.get(
                student.pk, AttendanceRecord.Status.PRESENT
            )
            counts[status] += 1
            _row, was_created = AttendanceRecord.objects.update_or_create(
                student=student, date=day,
                defaults={
                    "term": term, "session": session, "status": status,
                    "marked_by": _actor_fk(actor),
                },
            )
            if was_created:
                created += 1
            else:
                updated += 1
        period = f"{session} {term}".strip()
        services._write_audit(
            "attendance_register_saved", actor=actor,
            detail=(
                f"{school_class} {day.isoformat()} ({period}): "
                f"{len(students)} student(s), "
                + ", ".join(
                    f"{status} {counts[status]}"
                    for status in ATTENDANCE_STATUSES
                )
                + f"; created {created}, updated {updated}"
            ),
        )
    return {
        "class_id": school_class.pk,
        "date": day.isoformat(),
        "term": term,
        "session": session,
        "saved": len(students),
        "created": created,
        "updated": updated,
        "counts": counts,
    }


def register_rows(school_class, date, term, session) -> list:
    """Register grid rows: active students with current/default status.

    ``marked`` is False when no record exists for that date yet (the
    shown status is then the present default, not a stored mark).
    ``term``/``session`` describe the period being viewed; the stored
    record for the date is shown whatever period it was saved under,
    so staff see the mark they would be overwriting.
    """
    school_class = _resolve_class(school_class)
    day = _parse_date(date)
    services.normalise_term(term)  # validate/normalise for callers
    services.normalise_session(session)
    students = _active_students(school_class)
    existing = {
        record.student_id: record
        for record in AttendanceRecord.objects.filter(
            student__in=students, date=day
        )
    }
    rows = []
    for student in students:
        record = existing.get(student.pk)
        rows.append({
            "student": student,
            "student_pk": student.pk,
            "student_id": student.student_id,
            "name": student.full_name,
            "is_active": student.is_active,
            "status": record.status if record else "present",
            "marked": record is not None,
        })
    return rows


def attendance_csv_text(school_class, term, session) -> str:
    """Daily-register CSV for a class/period (header first).

    Columns: ``date,student_id,name,status``. Includes records of
    students currently in the class whether active or not (history
    should not vanish when a student is deactivated), ordered by
    date then name. Every cell is formula-escaped like the audit
    export, so a name/student_id starting with ``=`` cannot execute
    as a spreadsheet formula.
    """
    school_class = _resolve_class(school_class)
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    records = (
        AttendanceRecord.objects.filter(
            student__school_class=school_class,
            term=term, session=session,
        )
        .select_related("student")
        .order_by("date", "student__full_name", "student__student_id")
    )
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(["date", "student_id", "name", "status"])
    for record in records:
        writer.writerow([
            services._escape_csv_cell(record.date.isoformat()),
            services._escape_csv_cell(record.student.student_id),
            services._escape_csv_cell(record.student.full_name),
            services._escape_csv_cell(record.status),
        ])
    return out.getvalue()


# ---------------------------------------------------------------------------
# Subject registration
# ---------------------------------------------------------------------------

def _register_students(students, subjects, term, session, elective):
    created = existing = 0
    for student in students:
        for subject in subjects:
            _row, was_created = \
                StudentSubjectRegistration.objects.get_or_create(
                    student=student, subject=subject,
                    term=term, session=session,
                    defaults={"is_elective": bool(elective)},
                )
            if was_created:
                created += 1
            else:
                existing += 1
    return created, existing


def register_class_subjects(school_class, subject_ids, term, session,
                            actor=None, elective=False) -> dict:
    """Register every active student in a class for subjects.

    Idempotent: re-running creates nothing new and reports the rows
    as ``existing``; an existing row's ``is_elective`` flag is left
    as first recorded. Unknown subject ids raise ``ValueError``
    before anything is written. Returns created/existing counts.
    """
    school_class = _resolve_class(school_class)
    _check_class_scope(actor, school_class)
    subjects = _resolve_subjects(subject_ids)
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    students = _active_students(school_class)
    with transaction.atomic():
        created, existing = _register_students(
            students, subjects, term, session, elective
        )
        period = f"{session} {term}".strip()
        services._write_audit(
            "subject_registration_class", actor=actor,
            detail=(
                f"{school_class} ({period}): "
                f"{len(students)} student(s) x "
                f"{len(subjects)} subject(s) "
                f"[{', '.join(s.name for s in subjects)}]; "
                f"created {created}, existing {existing}"
                + ("; elective" if elective else "")
            ),
        )
    return {
        "class_id": school_class.pk,
        "term": term,
        "session": session,
        "students": len(students),
        "subjects": len(subjects),
        "created": created,
        "existing": existing,
    }


def set_student_electives(student, subject_ids, term, session,
                          actor=None) -> dict:
    """Add elective registrations for one student (additive only).

    Despite the name this never removes: subjects already registered
    (elective or class-wide) count as ``existing`` and keep their
    flag. Use ``remove_student_registration`` for explicit removal.
    """
    student = _resolve_student(student)
    _check_student_scope(actor, student)
    subjects = _resolve_subjects(subject_ids)
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    with transaction.atomic():
        created, existing = _register_students(
            [student], subjects, term, session, elective=True
        )
        period = f"{session} {term}".strip()
        services._write_audit(
            "subject_registration_elective", actor=actor, student=student,
            detail=(
                f"{student.student_id} ({period}): electives "
                f"[{', '.join(s.name for s in subjects)}]; "
                f"created {created}, existing {existing}"
            ),
        )
    return {
        "student_pk": student.pk,
        "student_id": student.student_id,
        "term": term,
        "session": session,
        "subjects": len(subjects),
        "created": created,
        "existing": existing,
    }


def remove_student_registration(student, subject, term, session,
                                actor=None) -> dict:
    """Explicitly remove one registration; audited when a row goes.

    Returns ``{"removed": bool, ...}`` -- removing a registration
    that does not exist is a no-op (``removed`` False, no audit
    entry), so retries are safe. Scores in the subject are kept;
    they simply stop counting while other registrations remain, or
    count again under legacy behaviour if this was the last one.
    """
    student = _resolve_student(student)
    _check_student_scope(actor, student)
    subject = _resolve_subjects([subject])[0]
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    with transaction.atomic():
        deleted, _detail = StudentSubjectRegistration.objects.filter(
            student=student, subject=subject, term=term, session=session
        ).delete()
        if deleted:
            period = f"{session} {term}".strip()
            services._write_audit(
                "subject_registration_removed", actor=actor,
                student=student,
                detail=(
                    f"{student.student_id} ({period}): removed "
                    f"registration for {subject.name}"
                ),
            )
    return {
        "student_pk": student.pk,
        "student_id": student.student_id,
        "subject_id": subject.pk,
        "subject": subject.name,
        "term": term,
        "session": session,
        "removed": bool(deleted),
    }


# ---------------------------------------------------------------------------
# Staff views
# ---------------------------------------------------------------------------

def _selected_class(request, source="GET"):
    data = request.GET if source == "GET" else request.POST
    raw = (data.get("class_id") or "").strip()
    if raw.isdigit():
        return SchoolClass.objects.filter(pk=int(raw)).first()
    return None


@staff_required
def attendance_register(request):
    """Daily attendance register: pick class/date/period, mark, save.

    GET shows active students with their stored status for the date
    (present by default). POST bulk-saves the whole class; students
    left out of the submission default to present, matching the
    service. Teacher-scope enforced when the setting is on.
    """
    scope_user = _scope_user(request)
    report = None
    if request.method == "POST":
        term, session = _term_from(request, "POST"), \
            _session_from(request, "POST")
        school_class = _selected_class(request, "POST")
        raw_date = (request.POST.get("date") or "").strip()
        try:
            day = _parse_date(raw_date) if raw_date else timezone.localdate()
        except ValueError as exc:
            day = timezone.localdate()
            messages.error(request, str(exc))
        if school_class is None:
            messages.error(request, "Choose a class before saving.")
        else:
            statuses = {
                key[len("status_"):]: value
                for key, value in request.POST.items()
                if key.startswith("status_")
            }
            try:
                report = save_attendance_register(
                    school_class, day, term, session, statuses,
                    actor=request.user,
                )
            except PermissionError:
                return _forbidden_html()
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                counts = report["counts"]
                messages.success(
                    request,
                    f"Saved register for {school_class} on "
                    f"{report['date']}: {counts['present']} present, "
                    f"{counts['absent']} absent, {counts['late']} late, "
                    f"{counts['excused']} excused.",
                )
    else:
        term, session = _term_from(request), _session_from(request)
        school_class = _selected_class(request)
        raw_date = (request.GET.get("date") or "").strip()
        try:
            day = _parse_date(raw_date) if raw_date else timezone.localdate()
        except ValueError as exc:
            day = timezone.localdate()
            messages.error(request, str(exc))
    if school_class is not None and not services.can_access_class(
        scope_user, school_class.pk
    ):
        return _forbidden_html()
    rows = (
        register_rows(school_class, day, term, session)
        if school_class is not None else []
    )
    return render(
        request,
        "eduassess_django/attendance_register.html",
        {
            "term": term,
            "session": session,
            "date": day.isoformat(),
            "classes": services.scoped_classes_qs(scope_user),
            "selected_class": school_class,
            "rows": rows,
            "statuses": AttendanceRecord.Status.choices,
            "report": report,
        },
    )


@staff_required
def attendance_csv(request):
    """GET attendance-register.csv?class_id=&term=&session= download."""
    term, session = _term_from(request), _session_from(request)
    raw_class = (request.GET.get("class_id") or "").strip()
    if not raw_class.isdigit():
        return HttpResponse(
            "Choose a class (class_id) for the attendance CSV export.",
            status=400,
            content_type="text/plain; charset=utf-8",
        )
    school_class = get_object_or_404(SchoolClass, pk=int(raw_class))
    if not services.can_access_class(_scope_user(request), school_class.pk):
        return _forbidden_html()
    response = HttpResponse(
        attendance_csv_text(school_class, term, session),
        content_type="text/csv; charset=utf-8",
    )
    period = f"{session}-{term}" if session else term
    filename = (
        f"attendance-register-{school_class.name}-{period}.csv"
        .replace(" ", "-").replace("/", "-")
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@staff_required
def subject_registration(request):
    """Subject registration: class bulk assign + per-student electives.

    POST actions: ``class_bulk`` (class_id + subject_ids checkboxes,
    optional elective flag), ``student_electives`` (student_pk +
    subject_ids), ``remove`` (student_pk + subject_id). All writes
    are idempotent/additive except the explicit remove. With no
    registrations for a student/period, every scored subject counts
    (legacy); once any exist, only registered subjects count.
    """
    scope_user = _scope_user(request)
    report = None
    if request.method == "POST":
        term, session = _term_from(request, "POST"), \
            _session_from(request, "POST")
        school_class = _selected_class(request, "POST")
        action = (request.POST.get("action") or "").strip()
        subject_ids = request.POST.getlist("subject_ids")
        raw_student = (request.POST.get("student_pk") or "").strip()
        student = (
            Student.objects.filter(pk=int(raw_student)).first()
            if raw_student.isdigit() else None
        )
        try:
            if action == "class_bulk":
                if school_class is None:
                    raise ValueError("Choose a class before assigning.")
                report = register_class_subjects(
                    school_class, subject_ids, term, session,
                    actor=request.user,
                    elective=bool(request.POST.get("elective")),
                )
                messages.success(
                    request,
                    f"Registered {report['students']} student(s) for "
                    f"{report['subjects']} subject(s) in "
                    f"{school_class}: {report['created']} created, "
                    f"{report['existing']} already registered.",
                )
            elif action == "student_electives":
                if student is None:
                    raise ValueError("Choose a student before assigning.")
                report = set_student_electives(
                    student, subject_ids, term, session,
                    actor=request.user,
                )
                messages.success(
                    request,
                    f"Electives for {student.full_name}: "
                    f"{report['created']} created, "
                    f"{report['existing']} already registered.",
                )
            elif action == "remove":
                if student is None:
                    raise ValueError("Choose a student before removing.")
                report = remove_student_registration(
                    student, request.POST.get("subject_id", ""),
                    term, session, actor=request.user,
                )
                if report["removed"]:
                    messages.success(
                        request,
                        f"Removed {student.full_name}'s registration "
                        f"for {report['subject']}.",
                    )
                else:
                    messages.error(
                        request,
                        f"{student.full_name} was not registered for "
                        f"{report['subject']} in this period.",
                    )
            else:
                messages.error(request, "Unknown registration action.")
        except PermissionError:
            return _forbidden_html()
        except ValueError as exc:
            messages.error(request, str(exc))
        selected_student = student
    else:
        term, session = _term_from(request), _session_from(request)
        school_class = _selected_class(request)
        raw_student = (request.GET.get("student_pk") or "").strip()
        selected_student = (
            Student.objects.filter(pk=int(raw_student)).first()
            if raw_student.isdigit() else None
        )
    if school_class is not None and not services.can_access_class(
        scope_user, school_class.pk
    ):
        return _forbidden_html()
    if selected_student is not None and not services.can_access_student(
        scope_user, selected_student
    ):
        return _forbidden_html()
    students_qs = services.scoped_students_qs(scope_user).filter(
        is_active=True
    )
    if school_class is not None:
        students_qs = students_qs.filter(school_class=school_class)
    student_registrations = []
    if selected_student is not None:
        student_registrations = list(
            StudentSubjectRegistration.objects.filter(
                student=selected_student, term=term, session=session
            ).select_related("subject").order_by("subject__name")
        )
    class_registrations = []
    if school_class is not None:
        class_registrations = list(
            StudentSubjectRegistration.objects.filter(
                student__school_class=school_class,
                student__is_active=True, term=term, session=session,
            )
            .select_related("student", "subject")
            .order_by("student__full_name", "subject__name")
        )
    return render(
        request,
        "eduassess_django/subject_registration.html",
        {
            "term": term,
            "session": session,
            "classes": services.scoped_classes_qs(scope_user),
            "subjects": Subject.objects.all(),
            "selected_class": school_class,
            "students": students_qs.order_by("full_name", "student_id"),
            "selected_student": selected_student,
            "student_registrations": student_registrations,
            "class_registrations": class_registrations,
            "report": report,
        },
    )


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------

def _registration_dict(row):
    return {
        "id": row.pk,
        "student_pk": row.student_id,
        "student_id": row.student.student_id,
        "name": row.student.full_name,
        "class_id": row.student.school_class_id,
        "subject_id": row.subject_id,
        "subject": row.subject.name,
        "is_elective": row.is_elective,
        "term": row.term,
        "session": row.session,
    }


@api_staff_required
@api_auth_required("read")
def api_subject_registrations(request):
    """GET/POST api/subject-registrations/ -- list / bulk assign.

    GET (staff session or read/generate API key): registrations for
    ``term``/``session``, optionally filtered by ``class_id`` or
    ``student_id`` (the school's id). Teacher-scope applies to staff
    sessions when enforcement is on; API keys are unaffected, as
    elsewhere in this API.

    POST (staff session only -- no API-key scope is a general write
    scope): bulk assign with ``class_id`` + ``subject_ids`` (JSON
    list, comma-separated string, or repeated form field; optional
    ``elective``), or per-student electives with ``student_pk`` +
    ``subject_ids``. Idempotent; returns created/existing counts.
    """
    if request.method == "POST":
        failure = _session_staff_or_403(request)
        if failure is not None:
            return failure
        params = _api_params(request)
        term = services.normalise_term(params.get("term"))
        session = services.normalise_session(params.get("session"))
        subject_ids = params.get("subject_ids")
        if subject_ids is None:
            subject_ids = request.POST.getlist("subject_ids")
        if isinstance(subject_ids, str):
            subject_ids = [
                part.strip() for part in subject_ids.split(",")
                if part.strip()
            ]
        elective = params.get("elective") in (True, "true", "True", "1", "on")
        try:
            if params.get("student_pk") not in (None, ""):
                report = set_student_electives(
                    params["student_pk"], subject_ids, term, session,
                    actor=request.user,
                )
            elif params.get("class_id") not in (None, ""):
                report = register_class_subjects(
                    params["class_id"], subject_ids, term, session,
                    actor=request.user, elective=elective,
                )
            else:
                return JsonResponse(
                    {"error": "class_id or student_pk is required"},
                    status=400,
                )
        except PermissionError:
            return _forbidden_json()
        except ValueError as exc:
            return JsonResponse({"error": str(exc)}, status=400)
        return JsonResponse(report, status=201)

    term, session = _term_from(request), _session_from(request)
    scope_user = _scope_user(request)
    registrations = (
        StudentSubjectRegistration.objects.filter(term=term, session=session)
        .select_related("student", "subject")
        .order_by("student__full_name", "subject__name")
    )
    raw_class = (request.GET.get("class_id") or "").strip()
    if raw_class.isdigit():
        if not services.can_access_class(scope_user, int(raw_class)):
            return _forbidden_json()
        registrations = registrations.filter(
            student__school_class_id=int(raw_class)
        )
    elif services.teacher_scope_applies(scope_user):
        registrations = registrations.filter(
            student__school_class_id__in=services.assigned_class_ids(
                scope_user
            )
        )
    student_id = (request.GET.get("student_id") or "").strip()
    if student_id:
        registrations = registrations.filter(
            student__student_id=student_id
        )
    rows = [_registration_dict(row) for row in registrations]
    return JsonResponse({
        "term": term,
        "session": session,
        "count": len(rows),
        "registrations": rows,
    })
