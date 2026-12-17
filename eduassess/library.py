"""School library loans and reservations (v1.9).

Pure date logic over records the school keeps: a loan is overdue
only while the copy is still out and ``today`` is past the due date
(due today is not overdue), and a copy returned after its due date
is ``returned_late`` with the days late still countable. Nothing
here invents fines, fees or availability -- overdue days are a
count, and what a school does about them is school policy.

Reservations form a first-come queue: waiting reservations are
ordered by ``(reserved_on, sequence)`` so same-day reservations keep
the order the school recorded them in. ``ready`` reservations (a
copy is being held) stay in the queue view; fulfilled and cancelled
ones leave it.
"""
from __future__ import annotations

import datetime
from collections.abc import Mapping
from dataclasses import dataclass

LOAN_STATUSES = ("on_loan", "overdue", "returned", "returned_late")
RESERVATION_STATUSES = ("waiting", "ready", "fulfilled", "cancelled")


def _coerce_date(value, label: str) -> datetime.date:
    """Accept a date, datetime or ISO string; else raise ValueError."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError(f"{label} must be a date or an ISO date string (YYYY-MM-DD)")


def _optional_date(value, label: str) -> datetime.date | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    return _coerce_date(value, label)


def _clean_text(value: object) -> str:
    if value is None:
        return ""
    return " ".join(str(value).split())


@dataclass(frozen=True)
class LoanInfo:
    """One library copy lent to one student.

    ``returned_on`` is ``None`` while the copy is still out. Dates
    may be ``date`` objects or ISO date strings and are normalised
    to ``date``.
    """

    copy_code: str
    student_id: str
    borrowed_on: datetime.date
    due_on: datetime.date
    returned_on: datetime.date | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "copy_code", _clean_text(self.copy_code))
        object.__setattr__(self, "student_id", _clean_text(self.student_id))
        object.__setattr__(
            self, "borrowed_on", _coerce_date(self.borrowed_on, "borrowed_on")
        )
        object.__setattr__(
            self, "due_on", _coerce_date(self.due_on, "due_on")
        )
        object.__setattr__(
            self, "returned_on",
            _optional_date(self.returned_on, "returned_on"),
        )


@dataclass(frozen=True)
class ReservationInfo:
    """One student's place in the queue for a book title.

    ``sequence`` breaks same-day ties in the order reservations were
    recorded (lower first). ``status`` is one of
    :data:`RESERVATION_STATUSES`.
    """

    book_title: str
    student_id: str
    reserved_on: datetime.date
    status: str = "waiting"
    sequence: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "book_title", _clean_text(self.book_title))
        object.__setattr__(self, "student_id", _clean_text(self.student_id))
        object.__setattr__(
            self, "reserved_on",
            _coerce_date(self.reserved_on, "reserved_on"),
        )
        status = _clean_text(self.status).lower()
        if status not in RESERVATION_STATUSES:
            raise ValueError(
                f"status must be one of {RESERVATION_STATUSES}"
            )
        object.__setattr__(self, "status", status)
        if isinstance(self.sequence, bool) or not isinstance(
            self.sequence, int
        ):
            raise ValueError("sequence must be an integer")
        if self.sequence < 0:
            raise ValueError("sequence must not be negative")


def _coerce_loan(loan) -> LoanInfo:
    if isinstance(loan, LoanInfo):
        return loan
    if isinstance(loan, Mapping):
        try:
            return LoanInfo(
                copy_code=loan.get("copy_code", ""),
                student_id=loan.get("student_id", ""),
                borrowed_on=loan["borrowed_on"],
                due_on=loan["due_on"],
                returned_on=loan.get("returned_on"),
            )
        except KeyError as exc:
            raise ValueError(
                "loan dicts need borrowed_on and due_on"
            ) from exc
    raise TypeError("loan must be a LoanInfo or a dict of its fields")


def _coerce_reservation(item) -> ReservationInfo:
    if isinstance(item, ReservationInfo):
        return item
    if isinstance(item, Mapping):
        try:
            return ReservationInfo(
                book_title=item.get("book_title", ""),
                student_id=item.get("student_id", ""),
                reserved_on=item["reserved_on"],
                status=item.get("status", "waiting"),
                sequence=item.get("sequence", 0),
            )
        except KeyError as exc:
            raise ValueError(
                "reservation dicts need reserved_on"
            ) from exc
    raise TypeError(
        "reservations must be ReservationInfo items or dicts of their fields"
    )


def _today(today) -> datetime.date:
    if today is None:
        return datetime.date.today()
    return _coerce_date(today, "today")


def loan_status(loan, today=None) -> str:
    """One of :data:`LOAN_STATUSES` for ``loan`` as of ``today``.

    A returned copy is ``returned`` or ``returned_late`` (returned
    after the due date) regardless of ``today``. An unreturned copy
    is ``overdue`` only when ``today`` is past the due date; due
    today is still ``on_loan``.
    """
    loan = _coerce_loan(loan)
    if loan.returned_on is not None:
        if loan.returned_on > loan.due_on:
            return "returned_late"
        return "returned"
    if _today(today) > loan.due_on:
        return "overdue"
    return "on_loan"


def is_overdue(loan, today=None) -> bool:
    """True only while the copy is still out past its due date.

    A copy returned late is no longer overdue (see
    :func:`overdue_days` for how late it was).
    """
    return loan_status(loan, today=today) == "overdue"


def overdue_days(loan, today=None) -> int:
    """Days past the due date; 0 when not (or never) late.

    Unreturned: ``max(today - due_on, 0)``. Returned:
    ``max(returned_on - due_on, 0)``, so a late return keeps its
    days-late count after the copy comes back.
    """
    loan = _coerce_loan(loan)
    end = loan.returned_on if loan.returned_on is not None else _today(today)
    return max((end - loan.due_on).days, 0)


def validate_loan_dates(borrowed_on, due_on, returned_on=None) -> list[str]:
    """Return date-ordering errors for a loan ([] = ok).

    The due date must not be before the borrowed date, and a return
    date must not be before the borrowed date (returning early,
    before the due date, is fine). Unparseable dates are errors,
    not exceptions.
    """
    errors: list[str] = []
    parsed: dict[str, datetime.date | None] = {}
    for label, value in (
        ("borrowed_on", borrowed_on),
        ("due_on", due_on),
        ("returned_on", returned_on),
    ):
        if label == "returned_on" and (
            value is None or (isinstance(value, str) and not value.strip())
        ):
            parsed[label] = None
            continue
        try:
            parsed[label] = _coerce_date(value, label)
        except ValueError:
            errors.append(
                f"{label} must be a date or an ISO date string (YYYY-MM-DD)"
            )
            parsed[label] = None
    borrowed = parsed["borrowed_on"]
    due = parsed["due_on"]
    returned = parsed["returned_on"]
    if borrowed is not None and due is not None and due < borrowed:
        errors.append("due_on must not be before borrowed_on")
    if borrowed is not None and returned is not None and returned < borrowed:
        errors.append("returned_on must not be before borrowed_on")
    return errors


def _queue_order(reservations) -> list[ReservationInfo]:
    items = [_coerce_reservation(item) for item in reservations or ()]
    # Stable sort: full (reserved_on, sequence) ties keep input order.
    return sorted(items, key=lambda r: (r.reserved_on, r.sequence))


def next_reservation(reservations) -> ReservationInfo | None:
    """The first waiting reservation in FIFO order, or ``None``.

    Ordered by ``(reserved_on, sequence)``; ``ready``, ``fulfilled``
    and ``cancelled`` reservations are skipped (a ready reservation
    already has a copy held for it).
    """
    for reservation in _queue_order(reservations):
        if reservation.status == "waiting":
            return reservation
    return None


def reservation_queue(reservations) -> list[ReservationInfo]:
    """Waiting and ready reservations in FIFO order.

    Ordered by ``(reserved_on, sequence)``; fulfilled and cancelled
    reservations are excluded.
    """
    return [
        reservation
        for reservation in _queue_order(reservations)
        if reservation.status in ("waiting", "ready")
    ]
