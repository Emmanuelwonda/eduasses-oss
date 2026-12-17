"""Promotion batch workflow + term rollover (v1.2).

Two whole-class / whole-school operations built on the existing
promotion engine (``services.compute_promotion`` /
``services.finalize_promotion``) and the v1.2 models
(``PromotionRecord``, ``StudentSubjectRegistration``):

* :func:`promotion_preview` / :func:`apply_promotion_batch` -- review
  the engine decision for every active student in a class, optionally
  override individual decisions (a recorded reason is mandatory), then
  confirm: decisions are finalized through the existing approver gate,
  promoted students move to the target class, not-promoted students
  stay, and one ``PromotionRecord`` per applied student makes the batch
  idempotent (a re-run skips recorded students, never moves them
  twice). ``review`` decisions without an override are skipped and
  reported, never guessed.
* :func:`term_rollover` -- copy subject registrations from one
  term/session to the next (idempotent, electives preserved) and,
  only when explicitly chosen, revoke the old period's guardian links.
  Class structure is *reused*: existing ``SchoolClass`` rows stay as
  they are and students keep their class unless a promotion batch
  moved them. Rollover never creates duplicate classes and never
  moves students by itself.

Dry-run honesty: ``promotion_preview`` and both ``dry_run=True``
paths write **nothing** -- no draft ``PromotionDecision`` rows, no
finalization, no class moves, no ``PromotionRecord`` rows, no copied
registrations, no revoked links and no audit rows. That is why the
preview computes the engine decision purely (the same
``result_for_student`` + ``evaluate_promotion`` + ``promotion_rules``
inputs ``services.compute_promotion`` uses) instead of calling
``compute_promotion``, which persists a draft and an audit row. A
finalized decision is fetched as-is and never recomputed. The real
apply path does call ``compute_promotion`` + ``finalize_promotion``
so finalization keeps its existing gating and audit trail.

Teacher scope (opt-in, v1.1): when enforcement is on, a non-exempt
actor may only preview/apply a batch for a class assigned to them
(the target class need not be assigned -- it is normally next year's
class). Term rollover is a whole-school admin surface, like
backup/settings: scope-limited staff are refused outright. ``actor``
of ``None`` is the system/CLI path and is never scope-limited, but a
real promotion apply still needs an actor who may finalize (see
``services.can_finalize_promotion``; ``None`` is refused there), so
the management command requires ``--username`` for ``--apply``.
"""
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.shortcuts import render

from . import services
from .views import _forbidden_html, _scope_user, staff_required

OVERRIDE_DECISIONS = ("promoted", "not_promoted")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _resolve_class(value, label="school class"):
    """SchoolClass row from an instance or pk, else ``ValueError``."""
    from .models import SchoolClass

    if value is None:
        raise ValueError(f"a {label} is required")
    if isinstance(value, SchoolClass):
        return value
    try:
        pk = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"unknown {label}: {value!r}") from None
    row = SchoolClass.objects.filter(pk=pk).first()
    if row is None:
        raise ValueError(f"unknown {label} id: {pk}")
    return row


def _check_class_scope(actor, school_class):
    """Refuse a scope-limited actor acting on an unassigned class."""
    if services.teacher_scope_applies(actor) and (
        school_class.pk not in services.assigned_class_ids(actor)
    ):
        raise PermissionError(
            "Teacher scope: this class is not assigned to you. "
            "Ask an approver to assign it if you need access."
        )


def _check_admin_scope(actor):
    """Refuse scope-limited staff on whole-school surfaces."""
    if services.teacher_scope_applies(actor):
        raise PermissionError(
            "Teacher scope: this is a whole-school admin surface and "
            "is limited to approvers/superusers while teacher-scope "
            "enforcement is on."
        )


def _actor_pk(actor):
    return actor.pk if getattr(actor, "pk", None) else None


# ---------------------------------------------------------------------------
# promotion batch
# ---------------------------------------------------------------------------

def promotion_preview(school_class, term, session, actor=None):
    """Engine decisions for active students in a class. Writes nothing.

    Returns a list of dicts (ordered by student name): ``student``
    (row), ``student_pk``, ``student_id`` (the school's identifier),
    ``name``, ``decision``/``engine_decision`` (``promoted`` /
    ``not_promoted`` / ``review``), ``reasons``, ``average``,
    ``failed_subjects``, ``finalized`` and ``already_applied`` (a
    ``PromotionRecord`` exists for the period). Finalized decisions
    are fetched unchanged; others are computed purely from current
    scores under the school's promotion rules, so a preview or dry
    run leaves no draft or audit rows behind.
    """
    from eduassess.domains import evaluate_promotion

    from .models import PromotionDecision, PromotionRecord, Student

    school_class = _resolve_class(school_class)
    _check_class_scope(actor, school_class)
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    students = list(
        Student.objects.filter(
            school_class=school_class, is_active=True
        ).order_by("full_name", "student_id")
    )
    decisions = {
        row.student_id: row
        for row in PromotionDecision.objects.filter(
            student__in=students, term=term, session=session
        )
    }
    applied = {
        row.student_id: row
        for row in PromotionRecord.objects.filter(
            student__in=students, term=term, session=session
        )
    }
    rules = services.promotion_rules()
    rows = []
    for student in students:
        stored = decisions.get(student.pk)
        if stored is not None and stored.finalized:
            decision = stored.decision
            reasons = list(stored.reasons or [])
            average = stored.average
            failed = list(stored.failed_subjects or [])
            finalized = True
        else:
            result = services.result_for_student(
                student, term, session=session
            )
            engine = evaluate_promotion(result, rules)
            decision = engine.decision
            reasons = list(engine.reasons)
            average = engine.average
            failed = list(engine.failed_subjects)
            finalized = False
        rows.append({
            "student": student,
            "student_pk": student.pk,
            "student_id": student.student_id,
            "name": student.full_name,
            "decision": decision,
            "engine_decision": decision,
            "reasons": reasons,
            "average": average,
            "failed_subjects": failed,
            "finalized": finalized,
            "already_applied": student.pk in applied,
            "promotion_record": applied.get(student.pk),
        })
    return rows


def _normalise_overrides(overrides, preview_rows):
    """Validate overrides; return ``{student_pk: (decision, reason)}``.

    Keys may be student pks (int or digit string, as posted by the
    form) or the school's ``student_id`` string. An override that
    merely repeats the engine decision is not an override and is
    dropped (no reason needed). A real override -- including any
    decision supplied for a ``review`` -- without a reason raises
    ``ValueError`` naming every offending student, as does an
    override contradicting an already-finalized decision (finalized
    decisions cannot be re-finalized; resolve that first).
    """
    if not overrides:
        return {}
    by_pk = {row["student_pk"]: row for row in preview_rows}
    by_school_id = {row["student_id"]: row for row in preview_rows}
    cleaned = {}
    missing_reason = []
    finalized_clash = []
    unknown = []
    for key, value in dict(overrides).items():
        row = None
        try:
            row = by_pk.get(int(key))
        except (TypeError, ValueError):
            row = None
        if row is None:
            row = by_school_id.get(str(key))
        if row is None:
            unknown.append(str(key))
            continue
        if isinstance(value, dict):
            decision = (value.get("decision") or "").strip()
            reason = (value.get("reason") or "").strip()
        else:
            decision = str(value or "").strip()
            reason = ""
        if not decision:
            continue
        if decision not in OVERRIDE_DECISIONS:
            raise ValueError(
                f"override for {row['name']} ({row['student_id']}) "
                f"must be 'promoted' or 'not_promoted', got {decision!r}"
            )
        if decision == row["engine_decision"]:
            continue  # agrees with the engine: not an override
        if row["finalized"]:
            finalized_clash.append(
                f"{row['name']} ({row['student_id']})"
            )
            continue
        if not reason:
            missing_reason.append(f"{row['name']} ({row['student_id']})")
            continue
        cleaned[row["student_pk"]] = (decision, reason)
    if unknown:
        raise ValueError(
            "override(s) for student(s) not in this class batch: "
            + ", ".join(sorted(unknown))
        )
    if finalized_clash:
        raise ValueError(
            "cannot override an already-finalized promotion decision "
            "for: " + ", ".join(finalized_clash)
        )
    if missing_reason:
        raise ValueError(
            "an override needs a recorded reason for: "
            + ", ".join(missing_reason)
        )
    return cleaned


def apply_promotion_batch(school_class, term, session, target_class,
                          actor, overrides=None, dry_run=True):
    """Apply (or dry-run) a class promotion batch. Returns a report.

    ``overrides`` maps student pk (or school ``student_id``) to
    ``{"decision": "promoted"/"not_promoted", "reason": str}``; a
    differing decision without a reason raises ``ValueError`` listing
    the students. ``review`` decisions without an override are
    skipped and reported. Students with an existing
    ``PromotionRecord`` for the period are skipped and never moved
    twice, so re-applying is idempotent.

    ``dry_run=True`` (the default) writes nothing at all and reports
    what would happen. A real apply finalizes each unfinalized
    decision via ``services.finalize_promotion`` -- if the actor may
    not finalize (``services.can_finalize_promotion``), it raises
    ``PermissionError`` before writing anything -- moves promoted
    students to ``target_class`` (not-promoted stay), writes one
    ``PromotionRecord`` per applied student preserving the engine
    decision and any override reason, and writes one batch audit
    entry (finalization writes its own per-student entries).
    """
    from django.db import transaction

    from .models import PromotionRecord

    school_class = _resolve_class(school_class)
    target_class = _resolve_class(target_class, label="target class")
    term = services.normalise_term(term)
    session = services.normalise_session(session)
    preview = promotion_preview(school_class, term, session, actor=actor)
    cleaned = _normalise_overrides(overrides, preview)

    outcomes = []
    for row in preview:
        override = cleaned.get(row["student_pk"])
        if row["already_applied"]:
            status = "skipped_already_applied"
            final = row["promotion_record"].decision
            overridden = row["promotion_record"].overridden
            reason = row["promotion_record"].override_reason
        elif row["engine_decision"] == "review" and override is None:
            status = "skipped_review"
            final = "review"
            overridden = False
            reason = ""
        else:
            status = "would_apply" if dry_run else "applied"
            final = override[0] if override else row["engine_decision"]
            overridden = override is not None
            reason = override[1] if override else ""
        to_class = (
            target_class if final == "promoted" else school_class
        )
        outcomes.append({
            "student_pk": row["student_pk"],
            "student_id": row["student_id"],
            "name": row["name"],
            "engine_decision": row["engine_decision"],
            "decision": final,
            "final_decision": final,
            "overridden": overridden,
            "override_reason": reason,
            "finalized": row["finalized"],
            "status": status,
            "from_class_id": school_class.pk,
            "from_class_name": str(school_class),
            "to_class_id": (
                to_class.pk if status in ("applied", "would_apply")
                else None
            ),
            "to_class_name": (
                str(to_class)
                if status in ("applied", "would_apply") else ""
            ),
            "_row": row,
        })

    to_apply = [
        o for o in outcomes if o["status"] in ("applied", "would_apply")
    ]
    finalize_refusal = None
    if any(not o["finalized"] for o in to_apply):
        finalize_refusal = services.can_finalize_promotion(actor)
    if not dry_run and finalize_refusal:
        raise PermissionError(finalize_refusal)

    if not dry_run and to_apply:
        with transaction.atomic():
            for outcome in to_apply:
                student = outcome["_row"]["student"]
                engine_decision = outcome["engine_decision"]
                if not outcome["finalized"]:
                    stored = services.compute_promotion(
                        student, term, session=session, actor=actor
                    )
                    # Scores could have changed since the preview;
                    # the stored draft is the engine truth we record.
                    engine_decision = stored.decision
                    overridden = (
                        outcome["final_decision"] != engine_decision
                    )
                    outcome["engine_decision"] = engine_decision
                    outcome["overridden"] = overridden
                    if not overridden:
                        outcome["override_reason"] = ""
                    services.finalize_promotion(
                        stored, actor,
                        override_decision=(
                            outcome["final_decision"]
                            if overridden else None
                        ),
                        note=outcome["override_reason"],
                    )
                from_class = student.school_class
                to_class = (
                    target_class
                    if outcome["final_decision"] == "promoted"
                    else from_class
                )
                if outcome["final_decision"] == "promoted":
                    student.school_class = target_class
                    student.save(
                        update_fields=["school_class", "updated_at"]
                    )
                record = PromotionRecord(
                    student=student, term=term, session=session,
                    decision=outcome["final_decision"],
                    engine_decision=engine_decision,
                    overridden=outcome["overridden"],
                    override_reason=outcome["override_reason"],
                    from_class=from_class, to_class=to_class,
                    applied_by_id=_actor_pk(actor),
                )
                record.full_clean()
                record.save()
                outcome["to_class_id"] = (
                    to_class.pk if to_class is not None else None
                )
                outcome["to_class_name"] = (
                    str(to_class) if to_class is not None else ""
                )
            counts_preview = _batch_counts(outcomes, dry_run)
            services._write_audit(
                "promotion_batch_applied", actor=actor,
                detail=(
                    f"{session} {term}: {school_class} -> "
                    f"{target_class}; applied "
                    f"{counts_preview['applied']} "
                    f"({counts_preview['promoted']} promoted, "
                    f"{counts_preview['not_promoted']} not promoted, "
                    f"{counts_preview['overridden']} overridden), "
                    f"skipped {counts_preview['skipped']}."
                ),
            )

    for outcome in outcomes:
        outcome.pop("_row", None)
    return {
        "dry_run": bool(dry_run),
        "term": term,
        "session": session,
        "class_id": school_class.pk,
        "class_name": str(school_class),
        "target_class_id": target_class.pk,
        "target_class_name": str(target_class),
        "finalize_refusal": finalize_refusal,
        "counts": _batch_counts(outcomes, dry_run),
        "outcomes": outcomes,
        "applied": [o for o in outcomes if o["status"] == "applied"],
        "would_apply": [
            o for o in outcomes if o["status"] == "would_apply"
        ],
        "skipped": [
            o for o in outcomes if o["status"].startswith("skipped")
        ],
    }


def _batch_counts(outcomes, dry_run):
    applied = [
        o for o in outcomes if o["status"] in ("applied", "would_apply")
    ]
    return {
        "total": len(outcomes),
        "applied": 0 if dry_run else len(applied),
        "would_apply": len(applied) if dry_run else 0,
        "promoted": sum(
            1 for o in applied if o["final_decision"] == "promoted"
        ),
        "not_promoted": sum(
            1 for o in applied if o["final_decision"] == "not_promoted"
        ),
        "overridden": sum(1 for o in applied if o["overridden"]),
        "skipped": sum(
            1 for o in outcomes if o["status"].startswith("skipped")
        ),
        "skipped_review": sum(
            1 for o in outcomes if o["status"] == "skipped_review"
        ),
        "skipped_already_applied": sum(
            1 for o in outcomes
            if o["status"] == "skipped_already_applied"
        ),
    }


# ---------------------------------------------------------------------------
# term rollover
# ---------------------------------------------------------------------------

def term_rollover(from_term, from_session, to_term, to_session,
                  actor=None, copy_registrations=True,
                  archive_guardian_links=False, dry_run=True):
    """Preview/apply a term rollover. Returns a report dict.

    Copies ``StudentSubjectRegistration`` rows from the old period to
    the new one idempotently (``get_or_create`` on the unique
    student/subject/term/session; ``is_elective`` preserved), so a
    re-run creates 0 new rows. With ``archive_guardian_links`` the
    old period's unrevoked guardian links are revoked via
    ``services.revoke_guardian_link``. Class structure is reused as
    it stands: no classes are created or duplicated and students
    keep their class unless a promotion batch moved them.

    ``dry_run=True`` (the default) writes nothing and reports the
    counts: classes, active students, registrations to copy / already
    present, and guardian links that would be revoked if archiving
    was chosen. A real apply writes one audit entry (each guardian
    revocation also writes its own). Scope-limited staff are refused
    (whole-school surface); ``actor=None`` is the system/CLI path.
    """
    from django.db import transaction

    from .models import (
        GuardianAccessLink, SchoolClass, Student,
        StudentSubjectRegistration,
    )

    _check_admin_scope(actor)
    from_term = services.normalise_term(from_term)
    from_session = services.normalise_session(from_session)
    to_term = services.normalise_term(to_term)
    to_session = services.normalise_session(to_session)
    if (from_term, from_session) == (to_term, to_session):
        raise ValueError(
            "rollover source and destination are the same period "
            f"({from_session} {from_term}); choose a different "
            "destination term/session"
        )

    source_regs = list(
        StudentSubjectRegistration.objects.filter(
            term=from_term, session=from_session
        ).order_by("student_id", "subject_id")
    )
    existing_keys = set(
        StudentSubjectRegistration.objects.filter(
            term=to_term, session=to_session
        ).values_list("student_id", "subject_id")
    )
    to_copy = [
        reg for reg in source_regs
        if (reg.student_id, reg.subject_id) not in existing_keys
    ]
    already_present = len(source_regs) - len(to_copy)
    guardian_links = list(
        GuardianAccessLink.objects.filter(
            term=from_term, session=from_session, revoked_at__isnull=True
        ).order_by("pk")
    )

    created = 0
    existing = already_present
    revoked = 0
    if not dry_run:
        with transaction.atomic():
            if copy_registrations:
                for reg in source_regs:
                    _row, was_created = (
                        StudentSubjectRegistration.objects.get_or_create(
                            student_id=reg.student_id,
                            subject_id=reg.subject_id,
                            term=to_term, session=to_session,
                            defaults={"is_elective": reg.is_elective},
                        )
                    )
                    if was_created:
                        created += 1
                existing = len(source_regs) - created
            if archive_guardian_links:
                for link in guardian_links:
                    services.revoke_guardian_link(link, actor=actor)
                    revoked += 1
            services._write_audit(
                "term_rollover_applied", actor=actor,
                detail=(
                    f"{from_session} {from_term} -> "
                    f"{to_session} {to_term}: "
                    f"{created} registration(s) copied, "
                    f"{existing} already present, "
                    f"{revoked} guardian link(s) revoked; "
                    "classes reused, no students moved."
                ),
            )

    return {
        "dry_run": bool(dry_run),
        "from_term": from_term,
        "from_session": from_session,
        "to_term": to_term,
        "to_session": to_session,
        "copy_registrations": bool(copy_registrations),
        "archive_guardian_links": bool(archive_guardian_links),
        "classes_reused": True,
        "note": (
            "Existing classes are reused and students keep their "
            "class unless a promotion batch moved them; rollover "
            "creates no duplicate classes and moves no students."
        ),
        "counts": {
            "classes": SchoolClass.objects.count(),
            "active_students": Student.objects.filter(
                is_active=True
            ).count(),
            "registrations_from": len(source_regs),
            "registrations_to_copy": (
                len(to_copy) if copy_registrations else 0
            ),
            "registrations_already_present": already_present,
            "registrations_created": created,
            "registrations_existing": existing,
            "guardian_links_from_active": len(guardian_links),
            "guardian_links_to_revoke": (
                len(guardian_links) if archive_guardian_links else 0
            ),
            "guardian_links_revoked": revoked,
        },
    }


# ---------------------------------------------------------------------------
# staff pages (wired in urls.py by the coordinator)
# ---------------------------------------------------------------------------

@staff_required
def promotion_batch_page(request):
    """GET preview + POST dry-run/apply for one class promotion batch.

    Query/form fields: ``school_class``, ``term``, ``session``,
    ``target_class``, per-student ``override_decision_<pk>`` /
    ``override_reason_<pk>``, and ``action`` = ``dry_run`` (default)
    or ``apply``. Scope-limited staff only see/act on assigned
    source classes; the target list is every class (normally next
    year's, often unassigned).
    """
    from .models import SchoolClass

    scope_user = _scope_user(request)
    data = request.POST if request.method == "POST" else request.GET
    term = services.normalise_term(data.get("term"))
    session = services.normalise_session(data.get("session"))
    raw_class = (data.get("school_class") or data.get("class_id") or "")
    raw_class = raw_class.strip()
    raw_target = (data.get("target_class") or "").strip()
    rows = []
    report = None
    school_class = None
    if raw_class.isdigit():
        school_class = SchoolClass.objects.filter(
            pk=int(raw_class)
        ).first()
        if school_class is not None and not services.can_access_class(
            scope_user, school_class.pk
        ):
            return _forbidden_html()
    if request.method == "POST":
        if school_class is None:
            messages.error(request, "Choose a class first.")
        elif not raw_target.isdigit():
            messages.error(
                request, "Choose the target class promoted students "
                "move to."
            )
        else:
            overrides = {}
            for key, value in request.POST.items():
                if key.startswith("override_decision_") and value:
                    pk = key[len("override_decision_"):]
                    overrides[pk] = {
                        "decision": value,
                        "reason": request.POST.get(
                            f"override_reason_{pk}", ""
                        ),
                    }
            dry_run = request.POST.get("action") != "apply"
            try:
                report = apply_promotion_batch(
                    school_class, term, session, int(raw_target),
                    actor=request.user, overrides=overrides,
                    dry_run=dry_run,
                )
            except PermissionError:
                return _forbidden_html()
            except ValueError as exc:
                messages.error(request, str(exc))
            else:
                counts = report["counts"]
                if dry_run:
                    messages.success(
                        request,
                        f"Dry run: {counts['would_apply']} student(s) "
                        f"would be applied ({counts['promoted']} "
                        f"promoted, {counts['not_promoted']} not "
                        f"promoted), {counts['skipped']} skipped. "
                        "Nothing was written.",
                    )
                    if report["finalize_refusal"]:
                        messages.error(
                            request,
                            "Applying would be refused: "
                            + report["finalize_refusal"],
                        )
                else:
                    messages.success(
                        request,
                        f"Applied: {counts['applied']} student(s) "
                        f"({counts['promoted']} promoted to "
                        f"{report['target_class_name']}, "
                        f"{counts['not_promoted']} not promoted), "
                        f"{counts['skipped']} skipped.",
                    )
    if school_class is not None:
        try:
            rows = promotion_preview(
                school_class, term, session, actor=scope_user
            )
        except PermissionError:
            return _forbidden_html()
    return render(
        request,
        "eduassess_django/promotion_batch.html",
        {
            "classes": services.scoped_classes_qs(scope_user),
            "target_classes": SchoolClass.objects.all(),
            "school_class": school_class,
            "selected_class_id": (
                school_class.pk if school_class else ""
            ),
            "selected_target_id": raw_target,
            "term": term,
            "session": session,
            "rows": rows,
            "report": report,
        },
    )


@staff_required
def term_rollover_page(request):
    """GET checklist/counts + POST dry-run/apply term rollover.

    Whole-school admin surface: while teacher-scope enforcement is
    on, non-exempt staff get 403 (mirroring backup/settings).
    Fields: ``from_term``, ``from_session``, ``to_term``,
    ``to_session``, ``copy_registrations`` and
    ``archive_guardian_links`` checkboxes, ``action`` = ``dry_run``
    (default) or ``apply``.
    """
    from .models import SchoolClass, Student

    if services.teacher_scope_applies(_scope_user(request)):
        return HttpResponseForbidden(
            "Teacher scope: term rollover is a whole-school admin "
            "surface and is limited to approvers/superusers while "
            "teacher-scope enforcement is on."
        )
    data = request.POST if request.method == "POST" else request.GET
    fields = {
        "from_term": (data.get("from_term") or "").strip(),
        "from_session": (data.get("from_session") or "").strip(),
        "to_term": (data.get("to_term") or "").strip(),
        "to_session": (data.get("to_session") or "").strip(),
    }
    if request.method == "POST":
        copy_registrations = bool(data.get("copy_registrations"))
        archive = bool(data.get("archive_guardian_links"))
    else:
        copy_registrations = data.get("copy_registrations", "1") != ""
        archive = bool(data.get("archive_guardian_links"))
    report = None
    if fields["from_term"] and fields["to_term"]:
        dry_run = (
            request.method != "POST"
            or request.POST.get("action") != "apply"
        )
        try:
            report = term_rollover(
                fields["from_term"], fields["from_session"],
                fields["to_term"], fields["to_session"],
                actor=request.user,
                copy_registrations=copy_registrations,
                archive_guardian_links=archive,
                dry_run=dry_run,
            )
        except PermissionError:
            return _forbidden_html()
        except ValueError as exc:
            messages.error(request, str(exc))
        else:
            if request.method == "POST":
                counts = report["counts"]
                if dry_run:
                    messages.success(
                        request,
                        "Dry run: "
                        f"{counts['registrations_to_copy']} "
                        "registration(s) would be copied, "
                        f"{counts['guardian_links_to_revoke']} "
                        "guardian link(s) would be revoked. "
                        "Nothing was written.",
                    )
                else:
                    messages.success(
                        request,
                        "Rollover applied: "
                        f"{counts['registrations_created']} "
                        "registration(s) copied, "
                        f"{counts['registrations_existing']} already "
                        f"present, {counts['guardian_links_revoked']} "
                        "guardian link(s) revoked. Classes were "
                        "reused; no students were moved.",
                    )
    elif request.method == "POST":
        messages.error(
            request, "Enter both the source and destination terms."
        )
    return render(
        request,
        "eduassess_django/term_rollover.html",
        {
            **fields,
            "copy_registrations": copy_registrations,
            "archive_guardian_links": archive,
            "report": report,
            "class_count": SchoolClass.objects.count(),
            "active_student_count": Student.objects.filter(
                is_active=True
            ).count(),
        },
    )
