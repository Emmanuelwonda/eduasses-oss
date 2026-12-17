"""v1.9 surfaces: fees, library, behaviour points, clinic visits.

* ``fees/`` -- staff fee invoices (Decimal amounts, core-computed
  totals, printable invoice/receipt HTML+PDF, defaulter list with
  denominators). Payments are *recorded* by staff (free method
  label + reference); there is no payment gateway and overpayment
  is shown as overpaid/credit, never capped. Fees are a
  whole-school sensitive surface: when teacher-scope enforcement
  is on, scope-limited teachers are refused (the
  ``_admin_scope_denied`` pattern used by backup/audit).
* ``library/`` -- books/copies, loans (issue/return, overdue list,
  reservation promotion on return) and reservations. Teacher scope
  filters students/loans to assigned classes when enforced.
* ``behaviour/`` -- behaviour-points records and house-or-class
  totals (positive totals highlighted). There is deliberately no
  negative leaderboard or per-student ranking table.
* ``clinic/`` -- health-role staff only (``services.is_health_staff``;
  staff status alone is not enough). Every staff clinic page view
  and visit creation is audited, and audit details never contain
  staff-notes text. There is no diagnosis field anywhere.
* Guardian portal: own child's fees, library loans/reservations,
  behaviour summary/records (detail notes only when explicitly not
  staff-only) and clinic guardian summaries only. Another child is
  a plain 404 on every route.
"""
from __future__ import annotations

import datetime

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404, HttpResponse, HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from eduassess.behaviour import (
    points_by_group, summarise_points, validate_behaviour_points,
)
from eduassess.clinic import clinic_visit_counts, guardian_clinic_summary
from eduassess.fees import (
    defaulter_summary, format_money, render_invoice_html,
    render_invoice_pdf, render_receipt_html, render_receipt_pdf,
    to_decimal, validate_fee_amount,
)
from eduassess.library import (
    ReservationInfo, is_overdue, loan_status, next_reservation,
    overdue_days, validate_loan_dates,
)

from . import services
from .models import (
    BehaviourRecord, BookCopy, ClinicVisit, FeeInvoice, FeeLineItem,
    FeePayment, LibraryBook, LibraryLoan, LibraryReservation,
    Student, Subject,
)
from .portal import _child_or_404, guardian_required
from .views import (
    _admin_scope_denied, _branding_context, _forbidden_html,
    _scope_user, staff_required,
)

__all__ = [
    "fees_page", "fee_detail", "fee_invoice_html", "fee_invoice_pdf",
    "fee_receipt_html", "fee_receipt_pdf", "fee_defaulters",
    "library_page", "library_loans", "library_loan_return",
    "library_reservations", "behaviour_page", "clinic_page",
    "clinic_detail", "portal_fees", "portal_library",
    "portal_behaviour", "portal_clinic",
]

CLINIC_FORBIDDEN_MESSAGE = (
    "Clinic records are for health-role staff only. Ask an "
    "administrator to add you to the health group if you need access."
)


def _int_or_none(raw):
    raw = (str(raw) if raw is not None else "").strip()
    return int(raw) if raw.isdigit() else None


def _parse_date(raw):
    text = (raw or "").strip()
    if not text:
        return None
    try:
        return datetime.date.fromisoformat(text)
    except ValueError:
        return None


def _today():
    return timezone.localdate()


def _scoped_students(request):
    return services.scoped_students_qs(
        _scope_user(request),
        Student.objects.select_related("school_class")
        .filter(is_active=True),
    )


def _student_scope_denied(request, student):
    return not services.can_access_student(_scope_user(request), student)


def _money(value, label):
    return format_money(value, label)


# ---------------------------------------------------------------------------
# Fees (staff, whole-school sensitive)
# ---------------------------------------------------------------------------

def _invoice_rows(invoices):
    rows = []
    for invoice in invoices:
        summary = invoice.summary
        label = invoice.currency_label
        rows.append({
            "invoice": invoice,
            "summary": summary,
            "total_text": _money(summary.total, label),
            "paid_text": _money(summary.paid, label),
            "balance_text": _money(summary.balance, label),
            "overpaid_text": _money(summary.overpaid_amount, label),
        })
    return rows


def _fees_context(request):
    term = (request.GET.get("term") or "").strip()
    session = (request.GET.get("session") or "").strip()
    invoices = FeeInvoice.objects.select_related(
        "student", "student__school_class"
    ).prefetch_related("line_items", "payments")
    if term:
        invoices = invoices.filter(term=term)
    if session:
        invoices = invoices.filter(session=session)
    return {
        "rows": _invoice_rows(list(invoices)),
        "students": Student.objects.select_related(
            "school_class"
        ).filter(is_active=True),
        "term": term,
        "session": session,
        "default_currency_label": services.currency_label(),
        "today": _today(),
    }


def _parse_line_items(raw):
    """Textarea "Description | amount" lines -> [(description, Decimal)]."""
    lines = []
    for number, text in enumerate((raw or "").splitlines(), start=1):
        text = text.strip()
        if not text:
            continue
        if "|" not in text:
            raise ValueError(
                f"Line {number}: use 'Description | amount'."
            )
        description, _sep, amount_text = text.rpartition("|")
        description = description.strip()
        if not description:
            raise ValueError(f"Line {number}: description is required.")
        try:
            amount = to_decimal(amount_text.strip())
        except ValueError:
            raise ValueError(
                f"Line {number}: amount must be a number."
            ) from None
        errors = validate_fee_amount(amount)
        if errors:
            raise ValueError(f"Line {number}: {'; '.join(errors)}.")
        lines.append((description, amount))
    if not lines:
        raise ValueError("Add at least one fee line.")
    return lines


@staff_required
def fees_page(request):
    """GET/POST fees/ -- invoice list + create (scope-limited refused)."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    if request.method == "POST":
        def fail(message):
            messages.error(request, message)
            return render(
                request, "eduassess_django/fees.html",
                _fees_context(request), status=400,
            )

        student = Student.objects.filter(
            pk=_int_or_none(request.POST.get("student_id"))
        ).first()
        if student is None:
            return fail("Choose a student.")
        term = services.normalise_term(request.POST.get("term"))
        session = services.normalise_session(request.POST.get("session"))
        due_raw = (request.POST.get("due_date") or "").strip()
        due_date = _parse_date(due_raw)
        if due_raw and due_date is None:
            return fail("Give a valid due date.")
        currency_label = (
            request.POST.get("currency_label") or ""
        ).strip()[:20] or services.currency_label()
        try:
            lines = _parse_line_items(request.POST.get("line_items"))
        except ValueError as exc:
            return fail(str(exc))
        if FeeInvoice.objects.filter(
            student=student, term=term, session=session
        ).exists():
            return fail(
                "An invoice already exists for this student, term "
                "and session; open it and add lines/payments there."
            )
        try:
            with transaction.atomic():
                invoice = FeeInvoice.objects.create(
                    student=student, term=term, session=session,
                    currency_label=currency_label, due_date=due_date,
                    notes=(request.POST.get("notes") or "").strip(),
                    created_by=request.user,
                )
                FeeLineItem.objects.bulk_create([
                    FeeLineItem(
                        invoice=invoice, description=description,
                        amount=amount,
                    )
                    for description, amount in lines
                ])
        except IntegrityError:
            return fail(
                "An invoice already exists for this student, term "
                "and session."
            )
        summary = invoice.summary
        services._write_audit(
            "invoice_created", actor=request.user, student=student,
            detail=(
                f"Fee invoice {invoice.invoice_ref} created for "
                f"student {student.student_id} ({term} {session}), "
                f"total {_money(summary.total, currency_label)}."
            ),
        )
        messages.success(
            request, f"Invoice {invoice.invoice_ref} created."
        )
        return redirect("eduassess:fee_detail", pk=invoice.pk)
    return render(
        request, "eduassess_django/fees.html", _fees_context(request)
    )


def _invoice_or_404(pk):
    return get_object_or_404(
        FeeInvoice.objects.select_related(
            "student", "student__school_class"
        ).prefetch_related("line_items", "payments"),
        pk=pk,
    )


def _fee_detail_context(invoice):
    summary = invoice.summary
    label = invoice.currency_label
    return {
        "invoice": invoice,
        "summary": summary,
        "total_text": _money(summary.total, label),
        "paid_text": _money(summary.paid, label),
        "balance_text": _money(summary.balance, label),
        "overpaid_text": _money(summary.overpaid_amount, label),
        "line_items": list(invoice.line_items.all()),
        "payments": [
            {
                "payment": payment,
                "amount_text": _money(payment.amount, label),
            }
            for payment in invoice.payments.all()
        ],
        "today": _today(),
    }


@staff_required
def fee_detail(request, pk):
    """GET/POST fees/<pk>/ -- summary, add line, record payment."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    invoice = _invoice_or_404(pk)
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        def fail(message):
            messages.error(request, message)
            return render(
                request, "eduassess_django/fee_detail.html",
                _fee_detail_context(invoice), status=400,
            )

        if action == "add_line":
            description = (
                request.POST.get("description") or ""
            ).strip()
            try:
                amount = to_decimal(
                    (request.POST.get("amount") or "").strip()
                )
            except ValueError:
                return fail("Line amount must be a number.")
            errors = validate_fee_amount(amount)
            if not description:
                return fail("Give the line a description.")
            if errors:
                return fail("; ".join(errors) + ".")
            FeeLineItem.objects.create(
                invoice=invoice, description=description, amount=amount
            )
            messages.success(request, "Fee line added.")
            return redirect("eduassess:fee_detail", pk=invoice.pk)
        if action == "record_payment":
            try:
                amount = to_decimal(
                    (request.POST.get("amount") or "").strip()
                )
            except ValueError:
                return fail("Payment amount must be a number.")
            errors = validate_fee_amount(amount)
            if errors:
                return fail("; ".join(errors) + ".")
            paid_raw = (request.POST.get("paid_on") or "").strip()
            paid_on = _parse_date(paid_raw) or (
                _today() if not paid_raw else None
            )
            if paid_on is None:
                return fail("Give a valid payment date.")
            method_label = (
                request.POST.get("method_label") or ""
            ).strip()[:100]
            reference = (
                request.POST.get("reference") or ""
            ).strip()[:100]
            payment = FeePayment.objects.create(
                invoice=invoice, amount=amount,
                method_label=method_label, reference=reference,
                paid_on=paid_on,
                notes=(request.POST.get("notes") or "").strip(),
                recorded_by=request.user,
            )
            services._write_audit(
                "payment_recorded", actor=request.user,
                student=invoice.student,
                detail=(
                    f"Fee payment recorded on {invoice.invoice_ref}: "
                    f"amount "
                    f"{_money(amount, invoice.currency_label)}, "
                    f"reference {reference or '(none)'}."
                ),
            )
            messages.success(
                request,
                "Payment recorded. Overpayment, if any, is shown "
                "as overpaid/credit -- it is never capped.",
            )
            return redirect("eduassess:fee_detail", pk=invoice.pk)
        return fail("Unknown action.")
    return render(
        request, "eduassess_django/fee_detail.html",
        _fee_detail_context(invoice),
    )


def _invoice_render_kwargs(invoice):
    context = _branding_context()
    student = invoice.student
    return {
        "student_name": student.full_name,
        "student_id": student.student_id,
        "class_name": (
            student.school_class.name if student.school_class_id else ""
        ),
        "term": invoice.term,
        "session": invoice.session,
        "currency_label": (
            invoice.currency_label or services.currency_label()
        ),
        "invoice_ref": invoice.invoice_ref,
        "branding": context.get("branding"),
        "school_name": context.get("school_name") or "",
    }


@staff_required
def fee_invoice_html(request, pk):
    """GET fees/<pk>/invoice/ -- printable invoice (core renderer)."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    invoice = _invoice_or_404(pk)
    html = render_invoice_html(
        lines=invoice.core_lines(),
        payments=invoice.core_payments(),
        due_date=invoice.due_date,
        **_invoice_render_kwargs(invoice),
    )
    return HttpResponse(html, content_type="text/html; charset=utf-8")


@staff_required
def fee_invoice_pdf(request, pk):
    """GET fees/<pk>/invoice.pdf -- invoice PDF (core renderer)."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    invoice = _invoice_or_404(pk)
    pdf = render_invoice_pdf(
        lines=invoice.core_lines(),
        payments=invoice.core_payments(),
        due_date=invoice.due_date,
        **_invoice_render_kwargs(invoice),
    )
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="{invoice.invoice_ref}.pdf"'
    )
    return response


def _payment_or_404(invoice, payment_id):
    payment = invoice.payments.filter(pk=payment_id).first()
    if payment is None:
        raise Http404("Payment not found.")
    return payment


@staff_required
def fee_receipt_html(request, pk, payment_id):
    """GET fees/<pk>/payments/<id>/receipt/ -- printable receipt."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    invoice = _invoice_or_404(pk)
    payment = _payment_or_404(invoice, payment_id)
    html = render_receipt_html(
        payment=payment.to_core(), summary=invoice.summary,
        **_invoice_render_kwargs(invoice),
    )
    return HttpResponse(html, content_type="text/html; charset=utf-8")


@staff_required
def fee_receipt_pdf(request, pk, payment_id):
    """GET fees/<pk>/payments/<id>/receipt.pdf -- receipt PDF."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    invoice = _invoice_or_404(pk)
    payment = _payment_or_404(invoice, payment_id)
    pdf = render_receipt_pdf(
        payment=payment.to_core(), summary=invoice.summary,
        **_invoice_render_kwargs(invoice),
    )
    response = HttpResponse(pdf, content_type="application/pdf")
    response["Content-Disposition"] = (
        f'attachment; filename="{invoice.invoice_ref}-receipt-'
        f'{payment.pk}.pdf"'
    )
    return response


@staff_required
def fee_defaulters(request):
    """GET fees/defaulters/ -- balance > 0, with denominators."""
    if _admin_scope_denied(request):
        return _forbidden_html()
    term = (request.GET.get("term") or "").strip()
    session = (request.GET.get("session") or "").strip()
    invoices = FeeInvoice.objects.select_related(
        "student", "student__school_class"
    ).prefetch_related("line_items", "payments")
    if term:
        invoices = invoices.filter(term=term)
    if session:
        invoices = invoices.filter(session=session)
    rows = _invoice_rows(list(invoices))
    summary = defaulter_summary([row["summary"] for row in rows])
    label = services.currency_label()
    context = {
        "rows": [
            row for row in rows if row["summary"].balance > 0
        ],
        "summary": summary,
        "total_balance_text": _money(summary.total_balance, label),
        "total_overpaid_text": _money(summary.total_overpaid, label),
        "term": term,
        "session": session,
    }
    return render(
        request, "eduassess_django/fee_defaulters.html", context
    )


# ---------------------------------------------------------------------------
# Library (staff; teacher scope filters students/loans)
# ---------------------------------------------------------------------------

def _library_context(request):
    books = list(
        LibraryBook.objects.select_related("subject")
        .prefetch_related("copies")
    )
    return {
        "books": [
            {
                "book": book,
                "copies": list(book.copies.all()),
                "available": sum(
                    1 for copy in book.copies.all()
                    if copy.status == "available"
                ),
            }
            for book in books
        ],
        "subjects": Subject.objects.all(),
    }


@staff_required
def library_page(request):
    """GET/POST library/ -- books + copies, add book/copy."""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        def fail(message):
            messages.error(request, message)
            return render(
                request, "eduassess_django/library.html",
                _library_context(request), status=400,
            )

        if action == "add_book":
            title = (request.POST.get("title") or "").strip()
            if not title:
                return fail("Give the book a title.")
            subject = Subject.objects.filter(
                pk=_int_or_none(request.POST.get("subject_id"))
            ).first()
            book = LibraryBook(
                title=title,
                author=(request.POST.get("author") or "").strip(),
                isbn=(request.POST.get("isbn") or "").strip(),
                subject=subject,
                is_active=True,
            )
            try:
                book.full_clean()
            except ValidationError as exc:
                return fail("; ".join(exc.messages))
            book.save()
            messages.success(request, f"Book '{title}' added.")
            return redirect("eduassess:library")
        if action == "add_copy":
            book = LibraryBook.objects.filter(
                pk=_int_or_none(request.POST.get("book_id"))
            ).first()
            copy_code = (request.POST.get("copy_code") or "").strip()
            if book is None:
                return fail("Choose a book.")
            if not copy_code:
                return fail("Give the copy a copy code.")
            if BookCopy.objects.filter(copy_code=copy_code).exists():
                return fail(
                    f"Copy code {copy_code!r} is already in use."
                )
            try:
                BookCopy.objects.create(
                    book=book, copy_code=copy_code,
                    notes=(request.POST.get("notes") or "").strip(),
                )
            except IntegrityError:
                return fail(
                    f"Copy code {copy_code!r} is already in use."
                )
            messages.success(request, f"Copy {copy_code} added.")
            return redirect("eduassess:library")
        return fail("Unknown action.")
    return render(
        request, "eduassess_django/library.html",
        _library_context(request),
    )


def _loan_rows(loans, today):
    rows = []
    for loan in loans:
        core = loan.to_core()
        rows.append({
            "loan": loan,
            "status": loan_status(core, today=today),
            "overdue": is_overdue(core, today=today),
            "overdue_days": overdue_days(core, today=today),
        })
    return rows


def _scoped_loans(request):
    loans = LibraryLoan.objects.select_related(
        "copy", "copy__book", "student", "student__school_class"
    )
    if services.teacher_scope_applies(_scope_user(request)):
        loans = loans.filter(
            student__school_class_id__in=services.assigned_class_ids(
                _scope_user(request)
            )
        )
    return loans


def _loans_context(request):
    today = _today()
    rows = _loan_rows(list(_scoped_loans(request)), today)
    return {
        "rows": rows,
        "overdue_rows": [row for row in rows if row["overdue"]],
        "students": _scoped_students(request),
        "available_copies": BookCopy.objects.select_related(
            "book"
        ).filter(status="available"),
        "today": today,
        "default_due": today + datetime.timedelta(days=14),
    }


@staff_required
def library_loans(request):
    """GET/POST library/loans/ -- list, overdue, issue a loan."""
    if request.method == "POST":
        def fail(message):
            messages.error(request, message)
            return render(
                request, "eduassess_django/library_loans.html",
                _loans_context(request), status=400,
            )

        copy_code = (request.POST.get("copy_code") or "").strip()
        copy = None
        if copy_code:
            copy = BookCopy.objects.select_related("book").filter(
                copy_code=copy_code
            ).first()
        else:
            copy = BookCopy.objects.select_related("book").filter(
                pk=_int_or_none(request.POST.get("copy_id"))
            ).first()
        student = Student.objects.select_related(
            "school_class"
        ).filter(pk=_int_or_none(request.POST.get("student_id"))).first()
        if copy is None:
            return fail("Choose a copy (or type its copy code).")
        if student is None:
            return fail("Choose a student.")
        if _student_scope_denied(request, student):
            return _forbidden_html()
        borrowed_raw = (request.POST.get("borrowed_on") or "").strip()
        borrowed_on = _parse_date(borrowed_raw) or (
            _today() if not borrowed_raw else None
        )
        due_on = _parse_date(request.POST.get("due_on"))
        if borrowed_on is None or due_on is None:
            return fail("Give valid borrowed and due dates.")
        errors = validate_loan_dates(borrowed_on, due_on)
        if errors:
            return fail("; ".join(errors) + ".")
        if copy.status != "available":
            return fail(
                f"Copy {copy.copy_code} is not available "
                f"(status: {copy.get_status_display()})."
            )
        if copy.loans.filter(returned_on__isnull=True).exists():
            return fail(
                f"Copy {copy.copy_code} already has an active loan."
            )
        try:
            with transaction.atomic():
                loan = LibraryLoan.objects.create(
                    copy=copy, student=student,
                    borrowed_on=borrowed_on, due_on=due_on,
                    issued_by=request.user,
                    notes=(request.POST.get("notes") or "").strip(),
                )
                copy.status = "on_loan"
                copy.save(update_fields=["status", "updated_at"])
                # Fulfil this student's earliest ready/waiting
                # reservation for the same title, if any.
                reservation = (
                    LibraryReservation.objects.filter(
                        book=copy.book, student=student,
                        status__in=("ready", "waiting"),
                    ).order_by("status", "reserved_at", "id").first()
                )
                # "ready" sorts before "waiting" alphabetically, so
                # a held copy is fulfilled before a queued one.
                if reservation is not None:
                    reservation.status = "fulfilled"
                    reservation.save(
                        update_fields=["status", "updated_at"]
                    )
        except IntegrityError:
            return fail(
                f"Copy {copy.copy_code} already has an active loan."
            )
        services._write_audit(
            "library_loan_issued", actor=request.user, student=student,
            detail=(
                f"Library copy {copy.copy_code} issued to student "
                f"{student.student_id}, due {due_on.isoformat()}."
            ),
        )
        messages.success(
            request,
            f"Copy {copy.copy_code} issued to {student.full_name}.",
        )
        return redirect("eduassess:library_loans")
    return render(
        request, "eduassess_django/library_loans.html",
        _loans_context(request),
    )


@staff_required
@require_POST
def library_loan_return(request, pk):
    """POST library/loans/<pk>/return/ -- return + promote reservation."""
    loan = get_object_or_404(
        LibraryLoan.objects.select_related(
            "copy", "copy__book", "student"
        ),
        pk=pk,
    )
    if _student_scope_denied(request, loan.student):
        return _forbidden_html()

    def fail(message):
        messages.error(request, message)
        return render(
            request, "eduassess_django/library_loans.html",
            _loans_context(request), status=400,
        )

    if loan.returned_on is not None:
        return fail("This loan has already been returned.")
    returned_raw = (request.POST.get("returned_on") or "").strip()
    returned_on = _parse_date(returned_raw) or (
        _today() if not returned_raw else None
    )
    if returned_on is None:
        return fail("Give a valid return date.")
    errors = validate_loan_dates(
        loan.borrowed_on, loan.due_on, returned_on
    )
    if errors:
        return fail("; ".join(errors) + ".")
    with transaction.atomic():
        loan.returned_on = returned_on
        loan.save(update_fields=["returned_on", "updated_at"])
        copy = loan.copy
        if copy.status == "on_loan":
            copy.status = "available"
            copy.save(update_fields=["status", "updated_at"])
        # Promote the first waiting reservation (core FIFO order).
        waiting = list(
            LibraryReservation.objects.select_related("student").filter(
                book=copy.book, status="waiting"
            ).order_by("reserved_at", "id")
        )
        promoted = None
        if waiting:
            infos = [
                ReservationInfo(
                    book_title=copy.book.title,
                    student_id=row.student.student_id,
                    reserved_on=row.reserved_at.date(),
                    status=row.status,
                    sequence=row.pk,
                )
                for row in waiting
            ]
            nxt = next_reservation(infos)
            if nxt is not None:
                promoted = next(
                    (row for row in waiting if row.pk == nxt.sequence),
                    None,
                )
        if promoted is not None:
            promoted.status = "ready"
            promoted.ready_until = returned_on + datetime.timedelta(
                days=3
            )
            promoted.save(
                update_fields=["status", "ready_until", "updated_at"]
            )
    services._write_audit(
        "library_loan_returned", actor=request.user,
        student=loan.student,
        detail=(
            f"Library copy {loan.copy.copy_code} returned by "
            f"student {loan.student.student_id} on "
            f"{returned_on.isoformat()}."
        ),
    )
    messages.success(
        request, f"Copy {loan.copy.copy_code} returned."
    )
    return redirect("eduassess:library_loans")


def _reservations_context(request):
    reservations = LibraryReservation.objects.select_related(
        "book", "student", "student__school_class"
    )
    if services.teacher_scope_applies(_scope_user(request)):
        reservations = reservations.filter(
            student__school_class_id__in=services.assigned_class_ids(
                _scope_user(request)
            )
        )
    return {
        "reservations": list(reservations),
        "books": LibraryBook.objects.filter(is_active=True),
        "students": _scoped_students(request),
    }


@staff_required
def library_reservations(request):
    """GET/POST library/reservations/ -- create/cancel reservations."""
    if request.method == "POST":
        action = (request.POST.get("action") or "").strip()

        def fail(message):
            messages.error(request, message)
            return render(
                request,
                "eduassess_django/library_reservations.html",
                _reservations_context(request), status=400,
            )

        if action == "create":
            book = LibraryBook.objects.filter(
                pk=_int_or_none(request.POST.get("book_id"))
            ).first()
            student = Student.objects.select_related(
                "school_class"
            ).filter(
                pk=_int_or_none(request.POST.get("student_id"))
            ).first()
            if book is None or student is None:
                return fail("Choose a book and a student.")
            if _student_scope_denied(request, student):
                return _forbidden_html()
            if LibraryReservation.objects.filter(
                book=book, student=student,
                status__in=("waiting", "ready"),
            ).exists():
                return fail(
                    "This student already has an active reservation "
                    "for this book."
                )
            LibraryReservation.objects.create(
                book=book, student=student, status="waiting"
            )
            messages.success(request, "Reservation created.")
            return redirect("eduassess:library_reservations")
        if action == "cancel":
            reservation = LibraryReservation.objects.select_related(
                "student"
            ).filter(
                pk=_int_or_none(request.POST.get("reservation_id"))
            ).first()
            if reservation is None:
                return fail("Reservation not found.")
            if _student_scope_denied(request, reservation.student):
                return _forbidden_html()
            if reservation.status not in ("waiting", "ready"):
                return fail(
                    "Only a waiting or ready reservation can be "
                    "cancelled."
                )
            reservation.status = "cancelled"
            reservation.save(update_fields=["status", "updated_at"])
            messages.success(request, "Reservation cancelled.")
            return redirect("eduassess:library_reservations")
        return fail("Unknown action.")
    return render(
        request, "eduassess_django/library_reservations.html",
        _reservations_context(request),
    )


# ---------------------------------------------------------------------------
# Behaviour points (staff; scope-filtered; no negative leaderboard)
# ---------------------------------------------------------------------------

def _behaviour_context(request):
    records = BehaviourRecord.objects.select_related(
        "student", "student__school_class"
    )
    if services.teacher_scope_applies(_scope_user(request)):
        records = records.filter(
            student__school_class_id__in=services.assigned_class_ids(
                _scope_user(request)
            )
        )
    records = list(records)
    core_records = [row.to_core() for row in records]
    use_house = _scoped_students(request).exclude(house="").exists()
    group_totals = points_by_group(core_records, use_house=use_house)
    return {
        "records": records[:100],
        "record_count": len(records),
        "overall": summarise_points(core_records),
        "group_label": "House" if use_house else "Class",
        "group_rows": [
            {"group": group, "summary": summary}
            for group, summary in group_totals.items()
        ],
        "students": _scoped_students(request),
        "categories": BehaviourRecord._meta.get_field(
            "category"
        ).choices,
        "today": _today(),
    }


@staff_required
def behaviour_page(request):
    """GET/POST behaviour/ -- record incident, recent, group totals."""
    if request.method == "POST":
        def fail(message):
            messages.error(request, message)
            return render(
                request, "eduassess_django/behaviour.html",
                _behaviour_context(request), status=400,
            )

        student = Student.objects.select_related(
            "school_class"
        ).filter(pk=_int_or_none(request.POST.get("student_id"))).first()
        if student is None:
            return fail("Choose a student.")
        if _student_scope_denied(request, student):
            return _forbidden_html()
        category = (request.POST.get("category") or "other").strip()
        valid_categories = {
            value for value, _label in BehaviourRecord._meta.get_field(
                "category"
            ).choices
        }
        if category not in valid_categories:
            return fail("Choose a behaviour category.")
        points_text = (request.POST.get("points") or "").strip()
        try:
            points = int(points_text)
        except ValueError:
            return fail("Points must be a whole number.")
        errors = validate_behaviour_points(points)
        if errors:
            return fail("; ".join(errors) + ".")
        occurred_raw = (request.POST.get("occurred_on") or "").strip()
        occurred_on = _parse_date(occurred_raw) or (
            _today() if not occurred_raw else None
        )
        if occurred_on is None:
            return fail("Give a valid date.")
        summary = (request.POST.get("summary") or "").strip()
        if not summary:
            return fail(
                "Give a guardian-visible summary."
            )
        record = BehaviourRecord(
            student=student, category=category, points=points,
            occurred_on=occurred_on, summary=summary[:300],
            detail_notes=(
                request.POST.get("detail_notes") or ""
            ).strip(),
            detail_notes_staff_only=bool(
                request.POST.get("detail_notes_staff_only")
            ),
            recorded_by=request.user,
        )
        try:
            record.full_clean()
        except ValidationError as exc:
            return fail("; ".join(exc.messages))
        record.save()
        services._write_audit(
            "behaviour_recorded", actor=request.user, student=student,
            detail=(
                f"Behaviour record for student "
                f"{student.student_id}: {points:+d} points "
                f"({category}) on {occurred_on.isoformat()}."
            ),
        )
        messages.success(request, "Behaviour record saved.")
        return redirect("eduassess:behaviour")
    return render(
        request, "eduassess_django/behaviour.html",
        _behaviour_context(request),
    )


# ---------------------------------------------------------------------------
# Clinic (health-role staff only; every view/create audited)
# ---------------------------------------------------------------------------

def _clinic_denied(request):
    if services.is_health_staff(request.user):
        return None
    return HttpResponseForbidden(CLINIC_FORBIDDEN_MESSAGE)


def _clinic_context(request):
    visits = list(
        ClinicVisit.objects.select_related(
            "student", "student__school_class"
        )[:100]
    )
    counts = clinic_visit_counts([visit.to_core() for visit in visits])
    return {
        "visits": visits,
        "counts": counts,
        "count_rows": [
            {"reason": reason, "count": count}
            for reason, count in counts.get("by_reason", {}).items()
        ],
        "students": Student.objects.select_related(
            "school_class"
        ).filter(is_active=True),
        "today": _today(),
    }


@staff_required
def clinic_page(request):
    """GET/POST clinic/ -- health-role only; views/creates audited."""
    denied = _clinic_denied(request)
    if denied is not None:
        return denied
    if request.method == "POST":
        def fail(message):
            # The re-rendered list is a clinic page view: audit it
            # like any other (no note text in the detail).
            services._write_audit(
                "clinic_accessed", actor=request.user,
                detail=(
                    "Clinic visit list viewed by health-role staff "
                    "(record attempt rejected)."
                ),
            )
            messages.error(request, message)
            return render(
                request, "eduassess_django/clinic.html",
                _clinic_context(request), status=400,
            )

        student = Student.objects.filter(
            pk=_int_or_none(request.POST.get("student_id"))
        ).first()
        if student is None:
            return fail("Choose a student.")
        visited_raw = (request.POST.get("visited_on") or "").strip()
        visited_on = _parse_date(visited_raw) or (
            _today() if not visited_raw else None
        )
        if visited_on is None:
            return fail("Give a valid visit date.")
        follow_raw = (request.POST.get("follow_up_on") or "").strip()
        follow_up_on = _parse_date(follow_raw)
        if follow_raw and follow_up_on is None:
            return fail("Give a valid follow-up date.")
        visit = ClinicVisit(
            student=student, visited_on=visited_on,
            reason_category=(
                request.POST.get("reason_category") or ""
            ).strip()[:100],
            guardian_summary=(
                request.POST.get("guardian_summary") or ""
            ).strip(),
            staff_notes=(
                request.POST.get("staff_notes") or ""
            ).strip(),
            follow_up_on=follow_up_on,
            recorded_by=request.user,
        )
        try:
            visit.full_clean()
        except ValidationError as exc:
            return fail("; ".join(exc.messages))
        visit.save()
        # Audit detail deliberately contains no summary/notes text.
        services._write_audit(
            "clinic_visit_recorded", actor=request.user,
            student=student,
            detail=(
                f"Clinic visit recorded for student "
                f"{student.student_id} on {visited_on.isoformat()}."
            ),
        )
        messages.success(request, "Clinic visit recorded.")
        return redirect("eduassess:clinic_detail", pk=visit.pk)
    services._write_audit(
        "clinic_accessed", actor=request.user,
        detail="Clinic visit list viewed by health-role staff.",
    )
    return render(
        request, "eduassess_django/clinic.html",
        _clinic_context(request),
    )


@staff_required
def clinic_detail(request, pk):
    """GET clinic/<pk>/ -- health-role only; view audited."""
    denied = _clinic_denied(request)
    if denied is not None:
        return denied
    visit = get_object_or_404(
        ClinicVisit.objects.select_related(
            "student", "student__school_class"
        ),
        pk=pk,
    )
    services._write_audit(
        "clinic_accessed", actor=request.user, student=visit.student,
        detail=(
            f"Clinic visit for student {visit.student.student_id} "
            f"on {visit.visited_on.isoformat()} viewed by "
            "health-role staff."
        ),
    )
    return render(
        request, "eduassess_django/clinic_detail.html",
        {"visit": visit},
    )


# ---------------------------------------------------------------------------
# Guardian portal (own child only; other child is a plain 404)
# ---------------------------------------------------------------------------

@guardian_required
def portal_fees(request, pk):
    """GET portal/students/<pk>/fees/ -- own invoices/payments."""
    student = _child_or_404(request.guardian_profile, pk)
    invoices = student.fee_invoices.prefetch_related(
        "line_items", "payments"
    )
    rows = []
    for row in _invoice_rows(list(invoices)):
        row = dict(row)
        label = row["invoice"].currency_label
        row["payments"] = [
            {
                "payment": payment,
                "amount_text": _money(payment.amount, label),
            }
            for payment in row["invoice"].payments.all()
        ]
        row["line_items"] = list(row["invoice"].line_items.all())
        rows.append(row)
    context = _branding_context()
    context.update({"student": student, "rows": rows})
    return render(
        request, "eduassess_django/portal_fees.html", context
    )


@guardian_required
def portal_library(request, pk):
    """GET portal/students/<pk>/library/ -- own loans/reservations."""
    student = _child_or_404(request.guardian_profile, pk)
    loans = student.library_loans.select_related(
        "copy", "copy__book"
    )
    context = _branding_context()
    context.update({
        "student": student,
        "loan_rows": _loan_rows(list(loans), _today()),
        "reservations": list(
            student.library_reservations.select_related("book")
        ),
    })
    return render(
        request, "eduassess_django/portal_library.html", context
    )


@guardian_required
def portal_behaviour(request, pk):
    """GET portal/students/<pk>/behaviour/ -- own totals + records.

    Detail notes are included only when the record explicitly says
    they are not staff-only; staff-only detail never reaches the
    template context.
    """
    student = _child_or_404(request.guardian_profile, pk)
    records = list(student.behaviour_records.all())
    rows = [
        {
            "record": record,
            "detail_notes": (
                "" if record.detail_notes_staff_only
                else record.detail_notes
            ),
        }
        for record in records
    ]
    context = _branding_context()
    context.update({
        "student": student,
        "rows": rows,
        "summary": summarise_points(
            [record.to_core() for record in records]
        ),
    })
    return render(
        request, "eduassess_django/portal_behaviour.html", context
    )


@guardian_required
def portal_clinic(request, pk):
    """GET portal/students/<pk>/clinic/ -- guardian summaries only."""
    student = _child_or_404(request.guardian_profile, pk)
    visits = list(student.clinic_visits.all())
    # Core summary copies only guardian-safe fields; staff_notes
    # are never passed in (ClinicVisitInfo has no such field).
    summary_rows = guardian_clinic_summary(
        [visit.to_core() for visit in visits]
    )
    services._write_audit(
        "clinic_guardian_viewed", actor=request.user, student=student,
        detail=(
            f"Guardian viewed clinic summaries for student "
            f"{student.student_id} ({len(summary_rows)} visit(s))."
        ),
    )
    context = _branding_context()
    context.update({"student": student, "rows": summary_rows})
    return render(
        request, "eduassess_django/portal_clinic.html", context
    )
