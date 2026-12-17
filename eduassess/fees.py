"""School fees: invoice maths and printable invoice/receipt (v1.9).

Money is :class:`decimal.Decimal` throughout, quantised to two
decimal places with ``ROUND_HALF_UP`` -- never binary floats for
stored amounts (a float input is converted through ``str()`` so
``0.1`` means ``Decimal("0.10")``, not its binary expansion).

Honesty rules, matching the rest of the core:

* The currency label is school-configured text printed verbatim
  (e.g. ``"NGN"``). Nothing here converts between currencies or
  invents an exchange rate; a blank label prints the bare amount.
* Payments are records the school made of money received elsewhere
  (cash, bank transfer, ...). There is no online payment, payment
  gateway or checkout in this module, and the rendered invoice and
  receipt say so plainly.
* Totals, balance and overpayment are computed only from the fee
  lines and payments passed in. Negative amounts raise
  ``ValueError`` rather than being dropped or netted silently.

HTML output escapes every interpolated value and carries print CSS.
The PDFs reuse the deterministic, latin-1-safe text writer behind
the report card (:func:`eduassess.pdf_report.render_text_pdf`);
characters outside latin-1 print as ``?`` rather than failing, and
the branding logo URL is never fetched.
"""
from __future__ import annotations

import datetime
import html
import math
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .branding import SchoolBranding, coerce_branding, school_header_html
from .pdf_report import render_text_pdf

FEE_STATUSES = ("no_charge", "unpaid", "part_paid", "paid", "overpaid")

_STATUS_LABELS = {
    "no_charge": "No charge",
    "unpaid": "Unpaid",
    "part_paid": "Part paid",
    "paid": "Paid",
    "overpaid": "Overpaid",
}

_CENT = Decimal("0.01")
_ZERO = Decimal("0.00")

_RECORDED_NOTE = (
    "Payments shown here are recorded by the school. This document "
    "does not provide online payment or a payment gateway; please "
    "pay through the school's usual channels and keep your receipt."
)

_CSS = (
    "body{font-family:sans-serif;margin:2rem;color:#111}"
    ".school-header img.school-logo{max-height:72px}"
    ".school-motto{margin:.2rem 0}.school-address{margin:.2rem 0}"
    "h2{margin:.6rem 0}.meta{margin:.25rem 0}"
    "table{border-collapse:collapse;margin:1rem 0;min-width:60%}"
    "th,td{border:1px solid #999;padding:.35rem .6rem;text-align:left}"
    "td.amount,th.amount{text-align:right}"
    ".totals td{font-weight:bold}.note{max-width:42rem;color:#333}"
    "@media print{body{margin:0}}"
    "@page{size:A4;margin:12mm}"
)


def to_decimal(value) -> Decimal:
    """Coerce ``value`` to a ``Decimal`` quantised to 2dp, HALF_UP.

    Accepts ``Decimal``, ``int``, a numeric ``str`` and ``float``
    (converted via ``str()``). Raises ``ValueError`` for booleans,
    ``None``, blank or non-numeric strings, non-finite values
    (NaN/infinity) and any other type.
    """
    if isinstance(value, bool) or value is None:
        raise ValueError("amount must be a number")
    if isinstance(value, Decimal):
        amount = value
    elif isinstance(value, int):
        amount = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("amount must be a finite number")
        amount = Decimal(str(value))
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("amount must be a number")
        try:
            amount = Decimal(text)
        except InvalidOperation:
            raise ValueError("amount must be a number") from None
    else:
        raise ValueError("amount must be a number")
    if not amount.is_finite():
        raise ValueError("amount must be a finite number")
    try:
        quantised = amount.quantize(_CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation:
        raise ValueError("amount is too large") from None
    # Normalise "-0.00" (e.g. from "-0.001") to "0.00".
    return _ZERO if quantised == 0 else quantised


def validate_fee_amount(value, *, allow_zero: bool = False) -> list[str]:
    """Return validation errors for a fee/payment amount ([] = ok).

    A negative amount is always an error; zero is an error unless
    ``allow_zero`` is set (e.g. a waived fee line).
    """
    try:
        amount = to_decimal(value)
    except ValueError:
        return ["amount must be a number"]
    errors: list[str] = []
    if amount < 0:
        errors.append("amount must not be negative")
    elif amount == 0 and not allow_zero:
        errors.append("amount must be greater than zero")
    return errors


@dataclass(frozen=True)
class FeeLineInfo:
    """One charge on an invoice: a description and its amount."""

    description: str
    amount: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "description", _clean_text(self.description))
        object.__setattr__(self, "amount", to_decimal(self.amount))


@dataclass(frozen=True)
class FeePaymentInfo:
    """One payment the school recorded against an invoice.

    ``method_label``/``reference`` are the school's own words (e.g.
    "Bank transfer" and a teller/reference number); ``paid_on`` may
    be a ``date`` or an ISO date string, or ``None`` if not recorded.
    """

    amount: Decimal
    method_label: str = ""
    reference: str = ""
    paid_on: datetime.date | str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "amount", to_decimal(self.amount))
        object.__setattr__(
            self, "method_label", _clean_text(self.method_label)
        )
        object.__setattr__(self, "reference", _clean_text(self.reference))
        object.__setattr__(self, "paid_on", _coerce_paid_on(self.paid_on))


@dataclass(frozen=True)
class InvoiceSummary:
    """Computed invoice totals; all money fields are ``Decimal``."""

    total: Decimal
    paid: Decimal
    balance: Decimal          # max(total - paid, 0)
    overpaid_amount: Decimal  # max(paid - total, 0)
    status: str               # one of FEE_STATUSES

    def __post_init__(self) -> None:
        for field in ("total", "paid", "balance", "overpaid_amount"):
            object.__setattr__(self, field, to_decimal(getattr(self, field)))
        if self.status not in FEE_STATUSES:
            raise ValueError(f"status must be one of {FEE_STATUSES}")


@dataclass(frozen=True)
class DefaulterSummary:
    """Aggregate over many invoices, with its denominators."""

    invoice_count: int
    defaulter_count: int  # invoices with balance > 0
    total_balance: Decimal
    total_overpaid: Decimal

    def __post_init__(self) -> None:
        object.__setattr__(self, "total_balance", to_decimal(self.total_balance))
        object.__setattr__(
            self, "total_overpaid", to_decimal(self.total_overpaid)
        )


def _clean_text(value: object) -> str:
    """Single-line display text; ``None`` becomes ``""``."""
    if value is None:
        return ""
    return " ".join(str(value).split())


def _coerce_paid_on(value) -> datetime.date | str | None:
    """Normalise a payment date: date/datetime/ISO string to ``date``.

    A non-ISO string is kept as supplied display text (the school's
    own wording); ``None``/blank means not recorded.
    """
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str):
        try:
            return datetime.date.fromisoformat(value.strip())
        except ValueError:
            return _clean_text(value)
    raise ValueError("paid_on must be a date, a string or None")


def _date_text(value) -> str:
    """ISO text for a date/datetime/ISO string; other strings verbatim."""
    coerced = _coerce_paid_on(value)
    if coerced is None:
        return ""
    if isinstance(coerced, datetime.date):
        return coerced.isoformat()
    return coerced


def _coerce_line(item) -> FeeLineInfo:
    """FeeLineInfo, a dict with amount (+description), or a bare amount."""
    if isinstance(item, FeeLineInfo):
        return item
    if isinstance(item, Mapping):
        if "amount" not in item:
            raise ValueError("fee line dicts need an amount")
        return FeeLineInfo(
            description=item.get("description", ""), amount=item["amount"]
        )
    return FeeLineInfo(description="", amount=item)


def _coerce_payment(item) -> FeePaymentInfo:
    """FeePaymentInfo, a dict with amount, or a bare amount."""
    if isinstance(item, FeePaymentInfo):
        return item
    if isinstance(item, Mapping):
        if "amount" not in item:
            raise ValueError("payment dicts need an amount")
        return FeePaymentInfo(
            amount=item["amount"],
            method_label=item.get("method_label", item.get("method", "")),
            reference=item.get("reference", ""),
            paid_on=item.get("paid_on", item.get("date")),
        )
    return FeePaymentInfo(amount=item)


def _coerce_summary(summary) -> InvoiceSummary | None:
    if summary is None or isinstance(summary, InvoiceSummary):
        return summary
    if isinstance(summary, Mapping):
        try:
            return InvoiceSummary(
                total=summary["total"],
                paid=summary["paid"],
                balance=summary["balance"],
                overpaid_amount=summary["overpaid_amount"],
                status=summary["status"],
            )
        except KeyError as exc:
            raise ValueError(
                "summary dicts need total, paid, balance, "
                "overpaid_amount and status"
            ) from exc
    raise TypeError("summary must be an InvoiceSummary, a dict or None")


def invoice_summary(lines, payments) -> InvoiceSummary:
    """Total/paid/balance/overpaid/status for one invoice.

    ``lines``/``payments`` items may be :class:`FeeLineInfo` /
    :class:`FeePaymentInfo`, dicts with an ``amount`` (lines may add
    ``description``), or bare amounts. A negative line or payment
    amount raises ``ValueError``. Status: nothing charged and
    nothing paid is ``no_charge``; then ``unpaid`` / ``part_paid`` /
    ``paid`` / ``overpaid`` by comparing paid with total (a payment
    against a zero total is ``overpaid``).
    """
    total = _ZERO
    for item in lines or ():
        line = _coerce_line(item)
        if line.amount < 0:
            raise ValueError("fee line amounts must not be negative")
        total += line.amount
    paid = _ZERO
    for item in payments or ():
        payment = _coerce_payment(item)
        if payment.amount < 0:
            raise ValueError("payment amounts must not be negative")
        paid += payment.amount
    total = to_decimal(total)
    paid = to_decimal(paid)
    balance = max(total - paid, _ZERO)
    overpaid_amount = max(paid - total, _ZERO)
    if total == 0 and paid == 0:
        status = "no_charge"
    elif paid == 0:
        status = "unpaid"
    elif paid < total:
        status = "part_paid"
    elif paid == total:
        status = "paid"
    else:
        status = "overpaid"
    return InvoiceSummary(
        total=total,
        paid=paid,
        balance=balance,
        overpaid_amount=overpaid_amount,
        status=status,
    )


def format_money(amount, currency_label: str = "") -> str:
    """Format an amount with thousands separators and 2dp.

    ``format_money("1234.5", "NGN")`` is ``"NGN 1,234.50"``; a blank
    label gives ``"1,234.50"`` and a negative amount puts the minus
    first: ``"-NGN 5.00"``. The label is printed verbatim -- it is
    school-configured text, never a converted currency.
    """
    value = to_decimal(amount)
    label = _clean_text(currency_label)
    digits = f"{abs(value):,.2f}"
    sign = "-" if value < 0 else ""
    if label:
        return f"{sign}{label} {digits}"
    return f"{sign}{digits}"


def defaulter_summary(summaries) -> DefaulterSummary:
    """Aggregate invoice summaries; a defaulter has balance > 0."""
    invoice_count = 0
    defaulter_count = 0
    total_balance = _ZERO
    total_overpaid = _ZERO
    for item in summaries or ():
        summary = _coerce_summary(item)
        if summary is None:
            raise ValueError("summaries must be InvoiceSummary items")
        invoice_count += 1
        if summary.balance > 0:
            defaulter_count += 1
        total_balance += summary.balance
        total_overpaid += summary.overpaid_amount
    return DefaulterSummary(
        invoice_count=invoice_count,
        defaulter_count=defaulter_count,
        total_balance=total_balance,
        total_overpaid=total_overpaid,
    )


def _prepare_header(student_name, student_id, class_name, term, session,
                    currency_label, invoice_ref, branding, school_name):
    name = _clean_text(student_name)
    if not name:
        raise ValueError("student_name must be a non-empty string")
    branding_obj = coerce_branding(branding)
    fallback = _clean_text(school_name) or "School"
    school = (branding_obj.name if branding_obj is not None else "") or fallback
    period = " · ".join(
        part for part in (_clean_text(term), _clean_text(session)) if part
    )
    return {
        "student_name": name,
        "student_id": _clean_text(student_id),
        "class_name": _clean_text(class_name),
        "period": period,
        "currency_label": _clean_text(currency_label),
        "invoice_ref": _clean_text(invoice_ref),
        "branding": branding_obj,
        "school_name": school,
    }


def _prepare_invoice(student_name, student_id, class_name, term, session,
                     currency_label, lines, payments, due_date,
                     invoice_ref, branding, school_name):
    ctx = _prepare_header(
        student_name, student_id, class_name, term, session,
        currency_label, invoice_ref, branding, school_name,
    )
    line_items = [_coerce_line(item) for item in lines or ()]
    payment_items = [_coerce_payment(item) for item in payments or ()]
    # Reuses the negative-amount and status rules.
    ctx["summary"] = invoice_summary(line_items, payment_items)
    ctx["lines"] = line_items
    ctx["payments"] = payment_items
    ctx["due_date"] = _date_text(due_date) if due_date is not None else ""
    return ctx


def _prepare_receipt(student_name, payment, summary, student_id,
                     class_name, term, session, currency_label,
                     invoice_ref, branding, school_name):
    ctx = _prepare_header(
        student_name, student_id, class_name, term, session,
        currency_label, invoice_ref, branding, school_name,
    )
    payment_item = _coerce_payment(payment)
    if payment_item.amount < 0:
        raise ValueError("payment amounts must not be negative")
    ctx["payment"] = payment_item
    ctx["summary"] = _coerce_summary(summary)
    return ctx


def _meta_html(ctx) -> str:
    parts = [f'<p class="meta">Student: {html.escape(ctx["student_name"])}']
    if ctx["student_id"]:
        parts[-1] += f' ({html.escape(ctx["student_id"])})'
    parts[-1] += "</p>"
    if ctx["class_name"]:
        parts.append(
            f'<p class="meta">Class: {html.escape(ctx["class_name"])}</p>'
        )
    if ctx["period"]:
        parts.append(f'<p class="meta">{html.escape(ctx["period"])}</p>')
    if ctx["invoice_ref"]:
        parts.append(
            f'<p class="meta">Invoice reference: '
            f'{html.escape(ctx["invoice_ref"])}</p>'
        )
    return "\n".join(parts)


def _meta_lines(ctx) -> list[str]:
    student = f'Student: {ctx["student_name"]}'
    if ctx["student_id"]:
        student += f' ({ctx["student_id"]})'
    lines = [student]
    if ctx["class_name"]:
        lines.append(f'Class: {ctx["class_name"]}')
    if ctx["period"]:
        lines.append(ctx["period"].replace("·", "-"))
    if ctx["invoice_ref"]:
        lines.append(f'Invoice reference: {ctx["invoice_ref"]}')
    return lines


def _school_lines(ctx) -> list[tuple[str, int, bool]]:
    lines: list[tuple[str, int, bool]] = [(ctx["school_name"], 18, True)]
    branding_obj = ctx["branding"]
    if branding_obj is not None and branding_obj.motto:
        lines.append((branding_obj.motto, 11, False))
    if branding_obj is not None and branding_obj.address:
        lines.append((branding_obj.address, 10, False))
    return lines


def render_invoice_html(*, student_name, student_id: str = "",
                        class_name: str = "", term: str = "",
                        session: str = "", currency_label: str = "",
                        lines=(), payments=(), due_date=None,
                        invoice_ref: str = "",
                        branding: SchoolBranding | dict | None = None,
                        school_name: str = "") -> str:
    """Render one student's fee invoice as printable HTML.

    Shows the fee lines, the payments the school recorded, and the
    computed total/paid/balance/overpaid amounts with the invoice
    status. ``due_date`` may be a ``date`` or a string and prints
    only when given. Every value is HTML-escaped. The invoice states
    that payments are recorded by the school -- there is no online
    payment or gateway behind it.
    """
    ctx = _prepare_invoice(
        student_name, student_id, class_name, term, session,
        currency_label, lines, payments, due_date, invoice_ref,
        branding, school_name,
    )
    summary = ctx["summary"]
    label = ctx["currency_label"]

    def money(amount) -> str:
        return html.escape(format_money(amount, label))

    if ctx["lines"]:
        line_rows = "\n".join(
            f'<tr><td>{html.escape(line.description) or "(no description)"}'
            f'</td><td class="amount">{money(line.amount)}</td></tr>'
            for line in ctx["lines"]
        )
    else:
        line_rows = '<tr><td colspan="2">(No fee lines recorded)</td></tr>'
    if ctx["payments"]:
        payment_rows = "\n".join(
            "<tr>"
            f"<td>{html.escape(_date_text(p.paid_on)) or '(not recorded)'}</td>"
            f"<td>{html.escape(p.method_label) or '(not recorded)'}</td>"
            f"<td>{html.escape(p.reference) or '(not recorded)'}</td>"
            f'<td class="amount">{money(p.amount)}</td></tr>'
            for p in ctx["payments"]
        )
    else:
        payment_rows = (
            '<tr><td colspan="4">(No payments recorded)</td></tr>'
        )
    due_html = (
        f'\n<p class="meta">Due date: {html.escape(ctx["due_date"])}</p>'
        if ctx["due_date"] else ""
    )
    status_label = _STATUS_LABELS[summary.status]
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Fee Invoice - {html.escape(ctx["student_name"])}</title>
<style>{_CSS}</style></head>
<body>
{school_header_html(ctx["branding"], ctx["school_name"])}
<h2>Fee Invoice</h2>
{_meta_html(ctx)}{due_html}
<h3>Fee lines</h3>
<table><thead><tr><th>Description</th><th class="amount">Amount</th></tr></thead>
<tbody>
{line_rows}
</tbody></table>
<h3>Payments recorded</h3>
<table><thead><tr><th>Date</th><th>Method</th><th>Reference</th><th class="amount">Amount</th></tr></thead>
<tbody>
{payment_rows}
</tbody></table>
<table class="totals"><tbody>
<tr><td>Total</td><td class="amount">{money(summary.total)}</td></tr>
<tr><td>Paid</td><td class="amount">{money(summary.paid)}</td></tr>
<tr><td>Balance</td><td class="amount">{money(summary.balance)}</td></tr>
<tr><td>Overpaid</td><td class="amount">{money(summary.overpaid_amount)}</td></tr>
</tbody></table>
<p class="meta">Status: {html.escape(summary.status)} ({html.escape(status_label)})</p>
<p class="note">{html.escape(_RECORDED_NOTE)}</p>
</body></html>"""


def render_receipt_html(*, student_name, payment, summary=None,
                        student_id: str = "", class_name: str = "",
                        term: str = "", session: str = "",
                        currency_label: str = "", invoice_ref: str = "",
                        branding: SchoolBranding | dict | None = None,
                        school_name: str = "") -> str:
    """Render a receipt for one recorded payment as printable HTML.

    ``payment`` is a :class:`FeePaymentInfo` (or a dict with its
    fields). When ``summary`` (the invoice summary after this
    payment) is given, the balance after this payment prints with
    the total/paid/overpaid amounts and status. Every value is
    HTML-escaped, and the receipt states the payment was recorded
    by the school -- no online payment or gateway is involved.
    """
    ctx = _prepare_receipt(
        student_name, payment, summary, student_id, class_name, term,
        session, currency_label, invoice_ref, branding, school_name,
    )
    payment_item = ctx["payment"]
    label = ctx["currency_label"]

    def money(amount) -> str:
        return html.escape(format_money(amount, label))

    balance_html = ""
    if ctx["summary"] is not None:
        s = ctx["summary"]
        balance_html = f"""
<table class="totals"><tbody>
<tr><td>Invoice total</td><td class="amount">{money(s.total)}</td></tr>
<tr><td>Paid</td><td class="amount">{money(s.paid)}</td></tr>
<tr><td>Balance after this payment</td><td class="amount">{money(s.balance)}</td></tr>
<tr><td>Overpaid</td><td class="amount">{money(s.overpaid_amount)}</td></tr>
</tbody></table>
<p class="meta">Status: {html.escape(s.status)} ({html.escape(_STATUS_LABELS[s.status])})</p>"""
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Fee Receipt - {html.escape(ctx["student_name"])}</title>
<style>{_CSS}</style></head>
<body>
{school_header_html(ctx["branding"], ctx["school_name"])}
<h2>Fee Receipt</h2>
{_meta_html(ctx)}
<table><tbody>
<tr><td>Amount received</td><td class="amount">{money(payment_item.amount)}</td></tr>
<tr><td>Method</td><td>{html.escape(payment_item.method_label) or "(not recorded)"}</td></tr>
<tr><td>Reference</td><td>{html.escape(payment_item.reference) or "(not recorded)"}</td></tr>
<tr><td>Date</td><td>{html.escape(_date_text(payment_item.paid_on)) or "(not recorded)"}</td></tr>
</tbody></table>{balance_html}
<p class="note">{html.escape(_RECORDED_NOTE)}</p>
</body></html>"""


def render_invoice_pdf(*, student_name, student_id: str = "",
                       class_name: str = "", term: str = "",
                       session: str = "", currency_label: str = "",
                       lines=(), payments=(), due_date=None,
                       invoice_ref: str = "",
                       branding: SchoolBranding | dict | None = None,
                       school_name: str = "") -> bytes:
    """Render one student's fee invoice as PDF bytes.

    Same arguments and honesty rules as :func:`render_invoice_html`.
    Uses the shared zero-dependency PDF text writer (Helvetica,
    latin-1 with ``?`` replacement, deterministic bytes); the
    branding motto/address print as text and the logo URL is
    ignored -- nothing is fetched.
    """
    ctx = _prepare_invoice(
        student_name, student_id, class_name, term, session,
        currency_label, lines, payments, due_date, invoice_ref,
        branding, school_name,
    )
    summary = ctx["summary"]
    label = ctx["currency_label"]
    pdf_lines = _school_lines(ctx)
    pdf_lines += [("", 11, False), ("Fee Invoice", 16, True)]
    pdf_lines += [(text, 11, False) for text in _meta_lines(ctx)]
    if ctx["due_date"]:
        pdf_lines.append((f'Due date: {ctx["due_date"]}', 11, False))
    pdf_lines += [("", 11, False), ("Fee lines", 13, True)]
    if ctx["lines"]:
        for line in ctx["lines"]:
            description = line.description or "(no description)"
            pdf_lines.append(
                (f"{description}: {format_money(line.amount, label)}",
                 11, False)
            )
    else:
        pdf_lines.append(("(No fee lines recorded)", 11, False))
    pdf_lines += [("", 11, False), ("Payments recorded", 13, True)]
    if ctx["payments"]:
        for p in ctx["payments"]:
            parts = [
                _date_text(p.paid_on) or "(date not recorded)",
                p.method_label or "(method not recorded)",
            ]
            if p.reference:
                parts.append(f"ref {p.reference}")
            pdf_lines.append(
                (f"{' - '.join(parts)}: {format_money(p.amount, label)}",
                 11, False)
            )
    else:
        pdf_lines.append(("(No payments recorded)", 11, False))
    pdf_lines += [
        ("", 11, False),
        (f"Total: {format_money(summary.total, label)}", 11, True),
        (f"Paid: {format_money(summary.paid, label)}", 11, True),
        (f"Balance: {format_money(summary.balance, label)}", 11, True),
        (f"Overpaid: {format_money(summary.overpaid_amount, label)}",
         11, True),
        (f"Status: {summary.status} ({_STATUS_LABELS[summary.status]})",
         11, False),
        ("", 11, False),
        (_RECORDED_NOTE, 10, False),
    ]
    return render_text_pdf(pdf_lines)


def render_receipt_pdf(*, student_name, payment, summary=None,
                       student_id: str = "", class_name: str = "",
                       term: str = "", session: str = "",
                       currency_label: str = "", invoice_ref: str = "",
                       branding: SchoolBranding | dict | None = None,
                       school_name: str = "") -> bytes:
    """Render a receipt for one recorded payment as PDF bytes.

    Same arguments and honesty rules as :func:`render_receipt_html`.
    Uses the shared zero-dependency PDF text writer; nothing is
    fetched and no online payment is implied.
    """
    ctx = _prepare_receipt(
        student_name, payment, summary, student_id, class_name, term,
        session, currency_label, invoice_ref, branding, school_name,
    )
    payment_item = ctx["payment"]
    label = ctx["currency_label"]
    pdf_lines = _school_lines(ctx)
    pdf_lines += [("", 11, False), ("Fee Receipt", 16, True)]
    pdf_lines += [(text, 11, False) for text in _meta_lines(ctx)]
    pdf_lines += [
        ("", 11, False),
        (f"Amount received: {format_money(payment_item.amount, label)}",
         12, True),
        (f"Method: {payment_item.method_label or '(not recorded)'}",
         11, False),
        (f"Reference: {payment_item.reference or '(not recorded)'}",
         11, False),
        (f"Date: {_date_text(payment_item.paid_on) or '(not recorded)'}",
         11, False),
    ]
    if ctx["summary"] is not None:
        s = ctx["summary"]
        pdf_lines += [
            ("", 11, False),
            (f"Invoice total: {format_money(s.total, label)}", 11, False),
            (f"Paid: {format_money(s.paid, label)}", 11, False),
            ("Balance after this payment: "
             f"{format_money(s.balance, label)}", 11, True),
            (f"Overpaid: {format_money(s.overpaid_amount, label)}",
             11, False),
            (f"Status: {s.status} ({_STATUS_LABELS[s.status]})", 11, False),
        ]
    pdf_lines += [("", 11, False), (_RECORDED_NOTE, 10, False)]
    return render_text_pdf(pdf_lines)
