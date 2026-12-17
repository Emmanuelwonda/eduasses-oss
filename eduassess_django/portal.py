"""v1.4: guardian portal, report releases and announcements.

Guardian portal (``portal/``): a logged-in user linked by staff to
one or more students (``GuardianProfile``) sees only those children.
The host project provides login -- EduAssess creates no user accounts
and offers no self-signup; anonymous visitors are redirected to
``settings.LOGIN_URL`` by ``login_required``. A child who is not
theirs is a plain 404 on every portal route, indistinguishable from
a student who does not exist, so the portal leaks neither existence
nor other families' data. A profile grants no staff access:
non-staff guardians get 403 from ``views.staff_required`` like any
non-staff user, and staff who also have a profile keep staff access
and may use the portal for their own children.

Report releases (``report-releases/``, staff): ``is_released`` gates
guardian report access per class/term/session. No ``ReportRelease``
row means released (pre-v1.4 behaviour); a future ``release_at``
means not yet; ``release_at=None`` means explicitly unreleased
(deleting the row would revert to released-by-default, so
unreleasing never deletes). The gate applies to the portal report,
transcript terms and attendance periods, and to signed guardian
links (``views.guardian_report``/PDF, which keep their generic 404
so an unreleased report is indistinguishable from any other link
failure). Staff surfaces are never gated. A portal report also
still requires a teacher-approved comment, as before; unapproved
and unreleased both show the same generic not-available page with
no scores.

Announcements (``announcements/``, staff CRUD): audience ``all`` /
``guardians`` / ``class``, current from ``publish_at`` (inclusive)
to ``expires_at`` (exclusive). Guardians see current ``all`` +
``guardians`` + their children's class announcements; staff see
every current announcement on the dashboard. Publishing records one
recorded-only ``NotificationOutbox`` row (channel/status
``announcement``/``recorded``) per publication -- EduAssess sends
nothing, ever. There is no scheduler: a scheduled announcement
starts displaying automatically when its window opens, and its
outbox record is written when staff create/edit it into the window
or, failing that, lazily by ``record_due_announcements`` on the
next portal/dashboard/announcements page view.

Staff pages here are whole-school admin surfaces: when teacher-scope
enforcement is on (``EDUASSESS_ENFORCE_TEACHER_SCOPE``), scope-limited
teachers are refused, matching backup/audit/API-keys.
"""
from __future__ import annotations

from datetime import datetime
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import get_user_model, logout
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import services
from .models import (
    Announcement, Attendance, AttendanceRecord, GuardianProfile,
    NotificationOutbox, ReportRelease, SchoolClass, Student,
)
from .views import (
    _admin_scope_denied, _branding_context, _forbidden_html, _layout,
    _verification_code, staff_required,
)

__all__ = [
    "guardian_profile_for", "is_released", "release_row_for",
    "set_report_release", "link_guardian", "assign_guardian_student",
    "unassign_guardian_student", "current_announcements",
    "announcements_for_guardian", "announcements_for_staff",
    "record_announcement_publication", "record_due_announcements",
    "save_announcement", "delete_announcement",
    "portal_home", "portal_student", "portal_report",
    "portal_transcript", "portal_attendance", "portal_logout",
    "guardian_admin", "report_releases", "announcements_page",
]


# ---------------------------------------------------------------------------
# Guardian profiles
# ---------------------------------------------------------------------------

def guardian_profile_for(user):
    """The user's ``GuardianProfile`` or ``None`` (anonymous included)."""
    if user is None or not getattr(user, "is_authenticated", False):
        return None
    return (
        GuardianProfile.objects.filter(user=user)
        .prefetch_related("students__school_class")
        .first()
    )


def _students_for_pks(student_pks):
    """Student rows for pks, raising ``ValueError`` for unknown pks."""
    pks = []
    for raw in student_pks or ():
        text = str(raw).strip()
        if not text:
            continue
        if not text.isdigit():
            raise ValueError(f"unknown student: {raw!r}")
        pks.append(int(text))
    students = list(Student.objects.filter(pk__in=pks))
    if len(students) != len(set(pks)):
        raise ValueError("one of the chosen students does not exist")
    return students


def link_guardian(username, student_pks=(), actor=None):
    """Link an *existing* user account as a guardian of students.

    EduAssess never creates user accounts: an unknown username is an
    error telling staff to create the account in the host project
    first. A user who already has a profile is an error too (assign
    more students to the existing profile instead).
    """
    username = (username or "").strip()
    if not username:
        raise ValueError("choose an existing user account to link")
    user = get_user_model().objects.filter(username=username).first()
    if user is None:
        raise ValueError(
            f"no existing user account named {username!r}; create the "
            "account in the host project first -- EduAssess does not "
            "create user accounts"
        )
    if GuardianProfile.objects.filter(user=user).exists():
        raise ValueError(
            f"{username!r} already has a guardian profile; assign "
            "students to that profile instead"
        )
    students = _students_for_pks(student_pks)
    with transaction.atomic():
        profile = GuardianProfile.objects.create(user=user)
        if students:
            profile.students.set(students)
        services._write_audit(
            "guardian_profile_linked",
            actor=actor,
            detail=(
                f"Guardian profile linked for user {username!r} with "
                f"students {[s.student_id for s in students]}."
            ),
        )
    return profile


def assign_guardian_student(profile, student, actor=None):
    """Assign a student to a guardian profile. True when newly added."""
    if profile.students.filter(pk=student.pk).exists():
        return False
    profile.students.add(student)
    services._write_audit(
        "guardian_student_assigned",
        actor=actor,
        student=student,
        detail=(
            f"Student {student.student_id} assigned to guardian "
            f"{profile.user.get_username()!r}."
        ),
    )
    return True


def unassign_guardian_student(profile, student, actor=None):
    """Remove a student from a guardian profile. True when removed."""
    if not profile.students.filter(pk=student.pk).exists():
        return False
    profile.students.remove(student)
    services._write_audit(
        "guardian_student_unassigned",
        actor=actor,
        student=student,
        detail=(
            f"Student {student.student_id} unassigned from guardian "
            f"{profile.user.get_username()!r}."
        ),
    )
    return True


# ---------------------------------------------------------------------------
# Report releases
# ---------------------------------------------------------------------------

def _class_id_for(student_or_class):
    """SchoolClass pk for a Student/SchoolClass/pk, or ``None``."""
    if student_or_class is None:
        return None
    if isinstance(student_or_class, SchoolClass):
        return student_or_class.pk
    if isinstance(student_or_class, Student):
        return student_or_class.school_class_id
    if isinstance(student_or_class, int):
        return student_or_class
    class_id = getattr(student_or_class, "school_class_id", None)
    if class_id is not None:
        return class_id
    return getattr(student_or_class, "pk", None)


def release_row_for(student_or_class, term=None, session=""):
    """The ``ReportRelease`` row applying here, or ``None``."""
    class_id = _class_id_for(student_or_class)
    if not class_id:
        return None
    return ReportRelease.objects.filter(
        school_class_id=class_id,
        term=services.normalise_term(term),
        session=services.normalise_session(session),
    ).first()


def is_released(student_or_class, term=None, session="", now=None):
    """May guardians see this class/term/session report at ``now``?

    ``student_or_class`` is a ``Student`` (their class applies; a
    student with no class has no release row and is released), a
    ``SchoolClass``, or a class pk. No row means released -- the
    pre-v1.4 behaviour. A row releases at ``release_at`` (inclusive);
    ``release_at=None`` is explicitly unreleased.
    """
    row = release_row_for(student_or_class, term, session)
    if row is None:
        return True
    return row.is_released_at(now)


def set_report_release(school_class, term=None, session="",
                       release_at=None, actor=None, now=None):
    """Create/update a release row and audit the transition.

    ``release_at=None`` explicitly unreleases; a past/present time
    releases now; a future time schedules the release. Returns the
    row. Staff access is unaffected either way.
    """
    if school_class is None or not getattr(school_class, "pk", None):
        raise ValueError("choose a class for the report release")
    if release_at is not None and not isinstance(release_at, datetime):
        raise ValueError("release time must be a date and time")
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    moment = now or timezone.now()
    with transaction.atomic():
        row, _created = ReportRelease.objects.get_or_create(
            school_class=school_class, term=term, session=session,
        )
        row.release_at = release_at
        if release_at is not None and getattr(actor, "pk", None):
            row.released_by = actor
        row.save()
        if release_at is None:
            action = "report_unreleased"
            detail = (
                f"Reports for {school_class} ({session} {term}) "
                "explicitly unreleased for guardians."
            )
        elif row.is_released_at(moment):
            action = "report_released"
            detail = (
                f"Reports for {school_class} ({session} {term}) "
                f"released to guardians at {release_at.isoformat()}."
            )
        else:
            action = "report_release_scheduled"
            detail = (
                f"Reports for {school_class} ({session} {term}) "
                f"scheduled for guardian release at "
                f"{release_at.isoformat()}."
            )
        services._write_audit(action, actor=actor, detail=detail)
    return row


# ---------------------------------------------------------------------------
# Announcements
# ---------------------------------------------------------------------------

def current_announcements(now=None):
    """Queryset of announcements inside their publish window."""
    moment = now or timezone.now()
    return (
        Announcement.objects.filter(publish_at__lte=moment)
        .filter(Q(expires_at__isnull=True) | Q(expires_at__gt=moment))
        .select_related("school_class", "created_by")
        .order_by("-publish_at", "-id")
    )


def announcements_for_guardian(profile, now=None):
    """Current announcements a guardian sees: all + guardians + class.

    Class announcements match the classes of the guardian's own
    children only.
    """
    class_ids = {
        student.school_class_id
        for student in profile.students.all()
        if student.school_class_id
    }
    return list(
        current_announcements(now).filter(
            Q(audience=Announcement.Audience.ALL)
            | Q(audience=Announcement.Audience.GUARDIANS)
            | Q(
                audience=Announcement.Audience.CLASS,
                school_class_id__in=class_ids,
            )
        )
    )


def announcements_for_staff(now=None):
    """Every current announcement, whatever its audience (dashboard)."""
    return list(current_announcements(now))


def record_announcement_publication(announcement, actor=None, now=None):
    """Record one publication in the outbox; ``None`` if not due.

    Due means: inside the publish window and this publication has not
    been recorded yet (``outbox_recorded_at`` is blank). The row is
    recorded-only -- channel/status ``announcement``/``recorded``,
    recipient naming the audience -- and nothing is sent; EduAssess
    has no sender. The re-fetch under ``select_for_update`` keeps
    concurrent page views from recording duplicates.
    """
    moment = now or timezone.now()
    with transaction.atomic():
        row = (
            Announcement.objects.select_for_update()
            .select_related("school_class")
            .filter(pk=announcement.pk)
            .first()
        )
        if row is None or row.outbox_recorded_at is not None:
            return None
        if not row.is_current_at(moment):
            return None
        outbox = NotificationOutbox.objects.create(
            student=None,
            channel="announcement",
            recipient=row.audience_label[:254],
            subject=row.title[:200],
            body=(
                f"{row.title}\n\n{row.body}\n\n"
                "(Recorded only: this announcement is shown in "
                "EduAssess; nothing was sent.)"
            ),
            status="recorded",
            term="",
            session="",
            detail=(
                f"Announcement #{row.pk} published to "
                f"{row.audience_label}; recorded in the outbox only "
                "-- EduAssess does not send notifications."
            ),
            created_by=actor if getattr(actor, "pk", None) else None,
        )
        row.outbox_recorded_at = moment
        row.save(update_fields=["outbox_recorded_at", "updated_at"])
        services._write_audit(
            "announcement_published",
            actor=actor,
            detail=(
                f"Announcement #{row.pk} {row.title!r} published to "
                f"{row.audience_label}; outbox record #{outbox.pk} "
                "recorded only, nothing sent."
            ),
        )
        announcement.outbox_recorded_at = moment
        return outbox


def record_due_announcements(actor=None, now=None):
    """Record publications whose window has opened since last check.

    There is no scheduler, so page views call this: a scheduled
    announcement displays automatically when due, and this writes its
    one recorded-only outbox row at the first view after that.
    Returns the outbox rows written (usually empty).
    """
    moment = now or timezone.now()
    due_ids = list(
        current_announcements(moment)
        .filter(outbox_recorded_at__isnull=True)
        .values_list("pk", flat=True)
    )
    written = []
    for pk in due_ids:
        announcement = Announcement.objects.filter(pk=pk).first()
        if announcement is None:
            continue
        outbox = record_announcement_publication(
            announcement, actor=actor, now=moment
        )
        if outbox is not None:
            written.append(outbox)
    return written


def save_announcement(values, actor=None, announcement=None, now=None):
    """Create/update an announcement, recording publication if due.

    ``values`` carries title/body/audience/school_class/publish_at/
    expires_at. Raises ``ValueError`` with a staff-readable message
    on invalid input. Transition rules: entering the window (create
    current, or edit from scheduled/expired to current) records one
    outbox row; editing while current records nothing new; leaving
    the window clears the recorded marker so a later republication
    records afresh.
    """
    moment = now or timezone.now()
    creating = announcement is None
    row = announcement or Announcement()
    was_current = False if creating else row.is_current_at(moment)
    row.title = (values.get("title") or "").strip()
    row.body = (values.get("body") or "").strip()
    row.audience = (values.get("audience") or "").strip()
    row.school_class = values.get("school_class")
    row.publish_at = values.get("publish_at")
    row.expires_at = values.get("expires_at")
    if creating and getattr(actor, "pk", None):
        row.created_by = actor
    try:
        row.full_clean()
    except ValidationError as exc:
        messages_list = []
        for field, errors in exc.message_dict.items():
            messages_list.extend(
                f"{field}: {error}" for error in errors
            )
        raise ValueError("; ".join(messages_list)) from exc
    with transaction.atomic():
        row.save()
        services._write_audit(
            "announcement_created" if creating else "announcement_updated",
            actor=actor,
            detail=(
                f"Announcement #{row.pk} {row.title!r} "
                f"{'created' if creating else 'updated'} for "
                f"{row.audience_label}, publish_at "
                f"{row.publish_at.isoformat()}, expires_at "
                f"{row.expires_at.isoformat() if row.expires_at else 'never'}."
            ),
        )
        is_current = row.is_current_at(moment)
        if was_current != is_current and row.outbox_recorded_at is not None:
            # Unpublishing or republishing: the next entry into the
            # window is a new publication and records a fresh row.
            row.outbox_recorded_at = None
            row.save(update_fields=["outbox_recorded_at", "updated_at"])
        record_announcement_publication(row, actor=actor, now=moment)
    return row


def delete_announcement(announcement, actor=None):
    """Delete an announcement (its outbox history rows remain)."""
    detail = (
        f"Announcement #{announcement.pk} {announcement.title!r} "
        f"for {announcement.audience_label} deleted."
    )
    announcement.delete()
    services._write_audit(
        "announcement_deleted", actor=actor, detail=detail
    )


# ---------------------------------------------------------------------------
# Guardian portal views
# ---------------------------------------------------------------------------

def guardian_required(view_func):
    """Require a logged-in user with a guardian profile.

    Anonymous users redirect to the host login (``settings.LOGIN_URL``);
    logged-in users without a profile -- staff included -- get 403.
    The profile is attached as ``request.guardian_profile``.
    """

    @wraps(view_func)
    @login_required
    def _wrapped(request, *args, **kwargs):
        profile = guardian_profile_for(request.user)
        if profile is None:
            raise PermissionDenied(
                "This portal is for guardians linked by the school."
            )
        request.guardian_profile = profile
        return view_func(request, *args, **kwargs)

    return _wrapped


def _child_or_404(profile, pk):
    """The guardian's own child, else a plain 404 (no existence leak)."""
    student = (
        profile.students.select_related("school_class")
        .filter(pk=pk)
        .first()
    )
    if student is None:
        raise Http404("Student not found.")
    return student


def _not_available(request, student, what="report"):
    """Generic not-available page: no scores, no reason distinguished.

    Unreleased and not-yet-approved look exactly the same, so the
    page reveals nothing about the school's internal process.
    """
    context = _branding_context()
    context.update({"student": student, "what": what})
    return render(
        request, "eduassess_django/portal_not_available.html", context
    )


@guardian_required
def portal_home(request):
    """GET portal/ -- the guardian's children and announcements."""
    record_due_announcements()
    profile = request.guardian_profile
    children = list(
        profile.students.select_related("school_class")
        .order_by("full_name", "student_id")
    )
    context = _branding_context()
    context.update({
        "profile": profile,
        "children": children,
        "announcements": announcements_for_guardian(profile),
    })
    return render(request, "eduassess_django/portal_home.html", context)


@guardian_required
def portal_student(request, pk):
    """GET portal/students/<pk>/ -- one child's portal home."""
    student = _child_or_404(request.guardian_profile, pk)
    periods = [
        {
            "term": term,
            "session": session,
            "released": is_released(student, term, session),
        }
        for session, term in student.scores.values_list("session", "term")
        .distinct()
        .order_by("session", "term")
    ]
    context = _branding_context()
    context.update({"student": student, "periods": periods})
    return render(request, "eduassess_django/portal_student.html", context)


@guardian_required
def portal_report(request, pk):
    """GET portal/students/<pk>/report/?term=&session= -- report card.

    Shown only when the term is released *and* a teacher has approved
    a comment; otherwise the generic not-available page, with no
    scores leaked either way.
    """
    student = _child_or_404(request.guardian_profile, pk)
    term = services.normalise_term(request.GET.get("term"))
    session = services.normalise_session(request.GET.get("session"))
    if not is_released(student, term, session):
        return _not_available(request, student)
    result, workflow = services.report_workflow(
        student, term, session=session
    )
    approved_text = getattr(workflow, "approved_text", "") if workflow else ""
    if workflow is None or not (approved_text or "").strip():
        return _not_available(request, student)
    context = _branding_context()
    context.update({
        "layout": _layout(),
        "student": student,
        "term": term,
        "session": session,
        "result": result,
        "approved_text": approved_text,
        "verification_code": (
            _verification_code(result, term, session) or ""
        ),
        "extras": services.report_extras(student, term, session),
    })
    return render(request, "eduassess_django/portal_report.html", context)


@guardian_required
def portal_transcript(request, pk):
    """GET portal/students/<pk>/transcript/ -- released terms only.

    Unreleased terms are omitted entirely and the cumulative average
    is recomputed over the released terms shown, so nothing about an
    unreleased term (not even through the average) is revealed.
    """
    student = _child_or_404(request.guardian_profile, pk)
    transcript = services.transcript_for_student(student)
    entries = [
        entry for entry in transcript.entries
        if is_released(student, entry.term, entry.session)
    ]
    if not entries:
        return _not_available(request, student, what="transcript")
    total_marks = sum(
        subject.total for entry in entries for subject in entry.subjects
    )
    subject_count = sum(len(entry.subjects) for entry in entries)
    cumulative = (
        round(total_marks / subject_count, 2) if subject_count else None
    )
    context = _branding_context()
    context.update({
        "layout": _layout(),
        "student": student,
        "entries": entries,
        "cumulative_average": cumulative,
        "has_unreleased_terms": len(entries) < len(transcript.entries),
    })
    return render(
        request, "eduassess_django/portal_transcript.html", context
    )


@guardian_required
def portal_attendance(request, pk):
    """GET portal/students/<pk>/attendance/ -- summaries + register.

    Only released periods are shown (no release row = released, as
    everywhere): an explicit term summary wins over the daily-register
    derivation, matching report cards.
    """
    student = _child_or_404(request.guardian_profile, pk)
    explicit = {
        (row.session, row.term): row
        for row in Attendance.objects.filter(student=student)
    }
    register_periods = set(
        AttendanceRecord.objects.filter(student=student)
        .values_list("session", "term")
        .distinct()
    )
    periods = sorted(set(explicit) | register_periods)
    released_periods = {
        (session, term) for session, term in periods
        if is_released(student, term, session)
    }
    summaries = []
    for session, term in periods:
        if (session, term) not in released_periods:
            continue
        row = explicit.get((session, term))
        if row is not None:
            present, absent, total = (
                row.days_present, row.days_absent, row.total_days
            )
            source = "recorded summary"
        else:
            derived = services.derived_attendance_summary(
                student, term, session
            )
            if derived is None:
                continue
            present = derived.days_present
            absent = derived.days_absent
            total = derived.total_days
            source = "daily register"
        summaries.append({
            "term": term,
            "session": session,
            "days_present": present,
            "days_absent": absent,
            "total_days": total,
            "percentage": (
                round(present / total * 100.0, 2) if total else None
            ),
            "source": source,
        })
    records = []
    if released_periods:
        period_filter = Q()
        for session, term in released_periods:
            period_filter |= Q(session=session, term=term)
        records = list(
            AttendanceRecord.objects.filter(
                period_filter, student=student
            ).order_by("-date", "-id")[:201]
        )
    context = _branding_context()
    context.update({
        "student": student,
        "summaries": summaries,
        "records": records[:200],
        "records_truncated": len(records) > 200,
    })
    return render(
        request, "eduassess_django/portal_attendance.html", context
    )


@require_POST
def portal_logout(request):
    """POST portal/logout/ -- log out, back to the host login page."""
    logout(request)
    return redirect(settings.LOGIN_URL)


# ---------------------------------------------------------------------------
# Staff views: guardian admin, report releases, announcements
# ---------------------------------------------------------------------------

def _parse_form_datetime(value, label, required=False):
    """``datetime-local`` form value -> datetime (or ``None``).

    Naive values are read in the host's current timezone when
    ``USE_TZ`` is on; aware values are normalised to naive UTC when
    it is off, so comparisons never mix naive and aware.
    """
    text = (value or "").strip()
    if not text:
        if required:
            raise ValueError(f"{label} is required")
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} must be a date and time") from exc
    if settings.USE_TZ and timezone.is_naive(parsed):
        parsed = timezone.make_aware(
            parsed, timezone.get_current_timezone()
        )
    elif not settings.USE_TZ and timezone.is_aware(parsed):
        from datetime import timezone as dt_timezone

        parsed = parsed.astimezone(dt_timezone.utc).replace(tzinfo=None)
    return parsed


def _form_pk(value, label):
    text = (value or "").strip()
    if not text.isdigit():
        raise ValueError(f"choose a {label}")
    return int(text)


@staff_required
def guardian_admin(request):
    """GET/POST guardian-admin/ -- link guardians, assign children.

    Linking picks an existing host user account by username; no user
    account is ever created here and there is no self-signup.
    """
    if _admin_scope_denied(request):
        return _forbidden_html()
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "link":
                profile = link_guardian(
                    request.POST.get("username", ""),
                    request.POST.getlist("student_pks"),
                    actor=request.user,
                )
                messages.success(
                    request,
                    f"Guardian profile linked for "
                    f"{profile.user.get_username()!r}. They can sign "
                    "in with their existing account and open the "
                    "guardian portal.",
                )
            elif action in ("assign", "unassign"):
                profile = get_object_or_404(
                    GuardianProfile.objects.select_related("user"),
                    pk=_form_pk(request.POST.get("profile_id"), "guardian"),
                )
                student = get_object_or_404(
                    Student,
                    pk=_form_pk(request.POST.get("student_pk"), "student"),
                )
                if action == "assign":
                    changed = assign_guardian_student(
                        profile, student, actor=request.user
                    )
                    messages.success(
                        request,
                        f"{student.full_name} assigned to "
                        f"{profile.user.get_username()!r}."
                        if changed else
                        f"{student.full_name} is already assigned to "
                        f"{profile.user.get_username()!r}.",
                    )
                else:
                    changed = unassign_guardian_student(
                        profile, student, actor=request.user
                    )
                    messages.success(
                        request,
                        f"{student.full_name} unassigned from "
                        f"{profile.user.get_username()!r}."
                        if changed else
                        f"{student.full_name} was not assigned to "
                        f"{profile.user.get_username()!r}.",
                    )
            elif action == "delete_profile":
                profile = get_object_or_404(
                    GuardianProfile.objects.select_related("user"),
                    pk=_form_pk(request.POST.get("profile_id"), "guardian"),
                )
                username = profile.user.get_username()
                profile.delete()
                services._write_audit(
                    "guardian_profile_deleted",
                    actor=request.user,
                    detail=(
                        f"Guardian profile for user {username!r} "
                        "deleted (the user account itself is kept)."
                    ),
                )
                messages.success(
                    request,
                    f"Guardian profile for {username!r} deleted. The "
                    "user account itself was not deleted.",
                )
            else:
                messages.error(request, "Unknown guardian action.")
        except ValueError as exc:
            messages.error(request, str(exc))
    profiles = list(
        GuardianProfile.objects.select_related("user")
        .prefetch_related("students__school_class")
        .order_by("user__username")
    )
    linkable_users = list(
        get_user_model().objects.filter(
            eduassess_guardian_profile__isnull=True
        ).order_by("username")
    )
    return render(
        request,
        "eduassess_django/guardian_admin.html",
        {
            "profiles": profiles,
            "linkable_users": linkable_users,
            "students": Student.objects.select_related(
                "school_class"
            ).order_by("full_name", "student_id"),
        },
    )


@staff_required
def report_releases(request):
    """GET/POST report-releases/ -- schedule/release/unrelease reports.

    No row for a class/term/session means guardians can already see
    reports (pre-v1.4 behaviour); unreleasing writes an explicit row
    with no release time rather than deleting. Every change is
    audited. Staff access is never gated.
    """
    if _admin_scope_denied(request):
        return _forbidden_html()
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "save":
                school_class = get_object_or_404(
                    SchoolClass,
                    pk=_form_pk(request.POST.get("class_id"), "class"),
                )
                mode = (request.POST.get("mode") or "").strip()
                if mode == "release_now":
                    release_at = timezone.now()
                elif mode == "unrelease":
                    release_at = None
                elif mode == "schedule":
                    release_at = _parse_form_datetime(
                        request.POST.get("release_at"),
                        "release time", required=True,
                    )
                else:
                    raise ValueError("choose how to set the release")
                row = set_report_release(
                    school_class,
                    request.POST.get("term"),
                    request.POST.get("session"),
                    release_at=release_at,
                    actor=request.user,
                )
                messages.success(
                    request,
                    f"Reports for {row.school_class} "
                    f"({row.session} {row.term}): {row.state_at()}.",
                )
            elif action in ("release_now", "unrelease", "update"):
                row = get_object_or_404(
                    ReportRelease.objects.select_related("school_class"),
                    pk=_form_pk(request.POST.get("release_id"), "release"),
                )
                if action == "release_now":
                    release_at = timezone.now()
                elif action == "unrelease":
                    release_at = None
                else:
                    release_at = _parse_form_datetime(
                        request.POST.get("release_at"),
                        "release time", required=True,
                    )
                row = set_report_release(
                    row.school_class, row.term, row.session,
                    release_at=release_at, actor=request.user,
                )
                messages.success(
                    request,
                    f"Reports for {row.school_class} "
                    f"({row.session} {row.term}): {row.state_at()}.",
                )
            else:
                messages.error(request, "Unknown report-release action.")
        except ValueError as exc:
            messages.error(request, str(exc))
    now = timezone.now()
    releases = [
        {"row": row, "state": row.state_at(now)}
        for row in ReportRelease.objects.select_related(
            "school_class", "released_by"
        ).order_by("session", "term", "school_class__name")
    ]
    return render(
        request,
        "eduassess_django/report_releases.html",
        {
            "releases": releases,
            "classes": SchoolClass.objects.all(),
            "term": services.normalise_term(request.GET.get("term")),
            "session": services.normalise_session(
                request.GET.get("session")
            ),
        },
    )


def _announcement_form_values(announcement=None):
    """Form-field values for the announcement create/edit form."""
    if announcement is None:
        return {
            "title": "",
            "body": "",
            "audience": Announcement.Audience.ALL,
            "class_id": "",
            "publish_at": timezone.localtime(timezone.now()).strftime(
                "%Y-%m-%dT%H:%M"
            ) if settings.USE_TZ else timezone.now().strftime(
                "%Y-%m-%dT%H:%M"
            ),
            "expires_at": "",
        }

    def fmt(value):
        if value is None:
            return ""
        if settings.USE_TZ and timezone.is_aware(value):
            value = timezone.localtime(value)
        return value.strftime("%Y-%m-%dT%H:%M")

    return {
        "title": announcement.title,
        "body": announcement.body,
        "audience": announcement.audience,
        "class_id": announcement.school_class_id or "",
        "publish_at": fmt(announcement.publish_at),
        "expires_at": fmt(announcement.expires_at),
    }


@staff_required
def announcements_page(request):
    """GET/POST announcements/ -- staff announcement CRUD.

    Publishing records one recorded-only outbox row (nothing is
    sent); scheduled announcements display automatically when their
    window opens. ``?edit=<pk>`` prefills the form for editing.
    """
    if _admin_scope_denied(request):
        return _forbidden_html()
    record_due_announcements()
    editing = None
    form_values = _announcement_form_values()
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()
        try:
            if action == "delete":
                announcement = get_object_or_404(
                    Announcement,
                    pk=_form_pk(
                        request.POST.get("announcement_id"),
                        "announcement",
                    ),
                )
                title = announcement.title
                delete_announcement(announcement, actor=request.user)
                messages.success(
                    request, f"Announcement {title!r} deleted."
                )
            elif action in ("create", "update"):
                if action == "update":
                    editing = get_object_or_404(
                        Announcement,
                        pk=_form_pk(
                            request.POST.get("announcement_id"),
                            "announcement",
                        ),
                    )
                class_id = (request.POST.get("class_id") or "").strip()
                school_class = None
                if class_id:
                    if not class_id.isdigit():
                        raise ValueError("choose a class")
                    school_class = get_object_or_404(
                        SchoolClass, pk=int(class_id)
                    )
                form_values = {
                    "title": request.POST.get("title", ""),
                    "body": request.POST.get("body", ""),
                    "audience": request.POST.get("audience", ""),
                    "class_id": class_id,
                    "publish_at": request.POST.get("publish_at", ""),
                    "expires_at": request.POST.get("expires_at", ""),
                }
                row = save_announcement(
                    {
                        "title": form_values["title"],
                        "body": form_values["body"],
                        "audience": form_values["audience"],
                        "school_class": school_class,
                        "publish_at": _parse_form_datetime(
                            form_values["publish_at"],
                            "publish time", required=True,
                        ),
                        "expires_at": _parse_form_datetime(
                            form_values["expires_at"], "expiry time"
                        ),
                    },
                    actor=request.user,
                    announcement=editing,
                )
                messages.success(
                    request,
                    f"Announcement {row.title!r} saved "
                    f"({row.state_at()}) for {row.audience_label}. "
                    "Publishing is recorded in the outbox only; "
                    "nothing is sent.",
                )
                editing = None
                form_values = _announcement_form_values()
            else:
                messages.error(request, "Unknown announcement action.")
        except ValueError as exc:
            messages.error(request, str(exc))
            if editing is not None:
                form_values = {
                    "title": request.POST.get("title", ""),
                    "body": request.POST.get("body", ""),
                    "audience": request.POST.get("audience", ""),
                    "class_id": request.POST.get("class_id", ""),
                    "publish_at": request.POST.get("publish_at", ""),
                    "expires_at": request.POST.get("expires_at", ""),
                }
    elif (request.GET.get("edit") or "").strip().isdigit():
        editing = get_object_or_404(
            Announcement, pk=int(request.GET["edit"])
        )
        form_values = _announcement_form_values(editing)
    now = timezone.now()
    announcements = [
        {"row": row, "state": row.state_at(now)}
        for row in Announcement.objects.select_related(
            "school_class", "created_by"
        ).order_by("-publish_at", "-id")
    ]
    return render(
        request,
        "eduassess_django/announcements.html",
        {
            "announcements": announcements,
            "audiences": Announcement.Audience.choices,
            "classes": SchoolClass.objects.all(),
            "editing": editing,
            "form": form_values,
        },
    )
