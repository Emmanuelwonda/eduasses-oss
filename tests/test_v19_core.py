"""v1.9 core: fees, library, behaviour, clinic (synthetic only)."""
import datetime
import unittest
from decimal import Decimal

from eduassess import behaviour, clinic, fees, library
from eduassess.behaviour import (
    BEHAVIOUR_CATEGORIES,
    BehaviourRecordInfo,
    PointsSummary,
    points_by_group,
    points_by_student,
    summarise_points,
    validate_behaviour_points,
)
from eduassess.clinic import (
    ClinicVisitInfo,
    clinic_visit_counts,
    guardian_clinic_summary,
)
from eduassess.fees import (
    FEE_STATUSES,
    DefaulterSummary,
    FeeLineInfo,
    FeePaymentInfo,
    InvoiceSummary,
    defaulter_summary,
    format_money,
    invoice_summary,
    render_invoice_html,
    render_invoice_pdf,
    render_receipt_html,
    render_receipt_pdf,
    to_decimal,
    validate_fee_amount,
)
from eduassess.library import (
    LOAN_STATUSES,
    RESERVATION_STATUSES,
    LoanInfo,
    ReservationInfo,
    is_overdue,
    loan_status,
    next_reservation,
    overdue_days,
    reservation_queue,
    validate_loan_dates,
)

D = Decimal
TODAY = datetime.date(2027, 1, 20)


class ToDecimalTests(unittest.TestCase):
    def test_accepts_decimal_int_str_float(self):
        self.assertEqual(to_decimal(D("12.3")), D("12.30"))
        self.assertEqual(to_decimal(7), D("7.00"))
        self.assertEqual(to_decimal(" 1234.5 "), D("1234.50"))
        # Float goes via str(): 0.1 is exactly ten kobo, not binary noise.
        self.assertEqual(to_decimal(0.1), D("0.10"))
        self.assertEqual(to_decimal(2.675), D("2.68"))

    def test_quantises_half_up(self):
        self.assertEqual(to_decimal("1.005"), D("1.01"))
        self.assertEqual(to_decimal("1.004"), D("1.00"))
        self.assertEqual(to_decimal("-1.005"), D("-1.01"))
        self.assertEqual(to_decimal("-0.001"), D("0.00"))

    def test_rejects_bool_none_blank_non_numeric_non_finite(self):
        for bad in (True, False, None, "", "   ", "abc", "1,234.50",
                    float("nan"), float("inf"), float("-inf"),
                    D("NaN"), D("Infinity"), object(), [1]):
            with self.assertRaises(ValueError, msg=repr(bad)):
                to_decimal(bad)


class ValidateFeeAmountTests(unittest.TestCase):
    def test_ok_amounts(self):
        self.assertEqual(validate_fee_amount("100.00"), [])
        self.assertEqual(validate_fee_amount(0, allow_zero=True), [])
        self.assertEqual(validate_fee_amount("0.00", allow_zero=True), [])

    def test_negative_always_error(self):
        self.assertTrue(validate_fee_amount("-0.01"))
        self.assertTrue(validate_fee_amount(-5, allow_zero=True))

    def test_zero_error_unless_allowed(self):
        self.assertTrue(validate_fee_amount(0))
        self.assertTrue(validate_fee_amount("0"))

    def test_non_numeric_is_error_not_exception(self):
        for bad in (None, True, "", "abc", float("nan")):
            self.assertTrue(validate_fee_amount(bad), repr(bad))


class InvoiceSummaryTests(unittest.TestCase):
    def test_statuses_constant(self):
        self.assertEqual(
            FEE_STATUSES,
            ("no_charge", "unpaid", "part_paid", "paid", "overpaid"),
        )

    def test_no_charge(self):
        summary = invoice_summary([], [])
        self.assertEqual(
            summary,
            InvoiceSummary(D("0.00"), D("0.00"), D("0.00"), D("0.00"),
                           "no_charge"),
        )
        # A zero (waived) line with no payment is still no_charge.
        summary = invoice_summary([FeeLineInfo("Waived", D("0"))], [])
        self.assertEqual(summary.status, "no_charge")

    def test_unpaid(self):
        summary = invoice_summary(
            [FeeLineInfo("Tuition", D("50000")),
             {"description": "Books", "amount": "2500.50"}],
            [],
        )
        self.assertEqual(summary.total, D("52500.50"))
        self.assertEqual(summary.paid, D("0.00"))
        self.assertEqual(summary.balance, D("52500.50"))
        self.assertEqual(summary.overpaid_amount, D("0.00"))
        self.assertEqual(summary.status, "unpaid")

    def test_part_paid_decimal_maths(self):
        summary = invoice_summary(
            ["100.10", "200.20"],
            [FeePaymentInfo(D("150.15")), {"amount": "50.05"}],
        )
        self.assertEqual(summary.total, D("300.30"))
        self.assertEqual(summary.paid, D("200.20"))
        self.assertEqual(summary.balance, D("100.10"))
        self.assertEqual(summary.overpaid_amount, D("0.00"))
        self.assertEqual(summary.status, "part_paid")

    def test_paid_exactly(self):
        summary = invoice_summary([D("1000")], [D("400"), "600.00"])
        self.assertEqual(summary.balance, D("0.00"))
        self.assertEqual(summary.overpaid_amount, D("0.00"))
        self.assertEqual(summary.status, "paid")

    def test_overpaid(self):
        summary = invoice_summary(
            [FeeLineInfo("Tuition", D("1000"))],
            [FeePaymentInfo(D("1250.75"))],
        )
        self.assertEqual(summary.balance, D("0.00"))
        self.assertEqual(summary.overpaid_amount, D("250.75"))
        self.assertEqual(summary.status, "overpaid")

    def test_payment_against_zero_total_is_overpaid(self):
        summary = invoice_summary([], [D("500")])
        self.assertEqual(summary.status, "overpaid")
        self.assertEqual(summary.overpaid_amount, D("500.00"))

    def test_bare_amounts_and_dicts_mix(self):
        summary = invoice_summary(
            [100, {"amount": 50}, FeeLineInfo("PTA", D("25"))],
            [{"amount": "75", "method_label": "Cash"}, 100],
        )
        self.assertEqual(summary.total, D("175.00"))
        self.assertEqual(summary.paid, D("175.00"))
        self.assertEqual(summary.status, "paid")

    def test_negative_amounts_raise(self):
        with self.assertRaises(ValueError):
            invoice_summary([FeeLineInfo("Refund?", D("-1"))], [])
        with self.assertRaises(ValueError):
            invoice_summary([D("100")], [{"amount": "-50"}])
        with self.assertRaises(ValueError):
            invoice_summary([{"description": "No amount"}], [])

    def test_dataclasses_are_frozen_and_coerce(self):
        line = FeeLineInfo(" Tuition ", "1000")
        self.assertEqual(line.description, "Tuition")
        self.assertEqual(line.amount, D("1000.00"))
        with self.assertRaises(Exception):
            line.amount = D("1")
        payment = FeePaymentInfo("250.5", paid_on="2027-01-10")
        self.assertEqual(payment.amount, D("250.50"))
        self.assertEqual(payment.paid_on, datetime.date(2027, 1, 10))
        self.assertEqual(payment.method_label, "")
        self.assertEqual(payment.reference, "")


class FormatMoneyTests(unittest.TestCase):
    def test_with_and_without_label(self):
        self.assertEqual(format_money("1234.5", "NGN"), "NGN 1,234.50")
        self.assertEqual(format_money("1234.5"), "1,234.50")
        self.assertEqual(format_money(0, "NGN"), "NGN 0.00")
        self.assertEqual(format_money("1000000", "NGN"), "NGN 1,000,000.00")

    def test_negative_puts_minus_first(self):
        self.assertEqual(format_money("-5", "NGN"), "-NGN 5.00")
        self.assertEqual(format_money("-5"), "-5.00")

    def test_label_is_verbatim_text(self):
        self.assertEqual(format_money("10", "  school   units "),
                         "school units 10.00")
        with self.assertRaises(ValueError):
            format_money("abc", "NGN")


class DefaulterSummaryTests(unittest.TestCase):
    def test_counts_and_totals(self):
        summaries = [
            invoice_summary([D("1000")], []),              # unpaid
            invoice_summary([D("1000")], [D("400")]),      # part paid
            invoice_summary([D("1000")], [D("1000")]),     # paid
            invoice_summary([D("1000")], [D("1100")]),     # overpaid
            invoice_summary([], []),                       # no charge
        ]
        result = defaulter_summary(summaries)
        self.assertEqual(
            result,
            DefaulterSummary(
                invoice_count=5,
                defaulter_count=2,
                total_balance=D("1600.00"),
                total_overpaid=D("100.00"),
            ),
        )

    def test_empty(self):
        result = defaulter_summary([])
        self.assertEqual(result.invoice_count, 0)
        self.assertEqual(result.defaulter_count, 0)
        self.assertEqual(result.total_balance, D("0.00"))
        self.assertEqual(result.total_overpaid, D("0.00"))


class InvoiceRenderTests(unittest.TestCase):
    def _invoice_kwargs(self, **overrides):
        kwargs = dict(
            student_name="Synthetic Student",
            student_id="SYN-001",
            class_name="JSS 1A",
            term="First Term",
            session="2026/2027",
            currency_label="NGN",
            lines=[
                FeeLineInfo("Tuition", D("50000")),
                {"description": "Books & materials", "amount": "2500"},
            ],
            payments=[
                FeePaymentInfo(
                    D("20000"), method_label="Bank transfer",
                    reference="REF-123", paid_on=datetime.date(2027, 1, 10),
                ),
            ],
            due_date=datetime.date(2027, 1, 31),
            invoice_ref="INV-001",
            school_name="Example School",
        )
        kwargs.update(overrides)
        return kwargs

    def test_invoice_html_contents(self):
        page = render_invoice_html(**self._invoice_kwargs())
        self.assertIn("Example School", page)
        self.assertIn("Synthetic Student", page)
        self.assertIn("SYN-001", page)
        self.assertIn("JSS 1A", page)
        self.assertIn("Tuition", page)
        self.assertIn("NGN 52,500.00", page)   # total
        self.assertIn("NGN 20,000.00", page)   # paid
        self.assertIn("NGN 32,500.00", page)   # balance
        self.assertIn("NGN 0.00", page)        # overpaid
        self.assertIn("part_paid", page)
        self.assertIn("Bank transfer", page)
        self.assertIn("REF-123", page)
        self.assertIn("2027-01-10", page)
        self.assertIn("2027-01-31", page)      # due date
        self.assertIn("INV-001", page)

    def test_invoice_html_escapes_everything(self):
        page = render_invoice_html(**self._invoice_kwargs(
            student_name='<script>alert("x")</script>',
            lines=[FeeLineInfo("<b>Tuition</b>", D("100"))],
            payments=[FeePaymentInfo(
                D("50"), method_label="<i>Cash</i>",
                reference='"><img src=x>',
            )],
            currency_label="<NGN>",
            school_name="A & B <School>",
        ))
        self.assertNotIn("<script>", page)
        self.assertNotIn("<b>Tuition</b>", page)
        self.assertNotIn("<i>Cash</i>", page)
        self.assertNotIn('"><img', page)
        self.assertIn("&lt;script&gt;", page)
        self.assertIn("&lt;b&gt;Tuition&lt;/b&gt;", page)
        self.assertIn("A &amp; B &lt;School&gt;", page)

    def test_invoice_html_recorded_only_note(self):
        page = render_invoice_html(**self._invoice_kwargs())
        self.assertIn("recorded by the school", page)
        self.assertIn("does not provide online payment", page)
        self.assertIn("payment gateway", page)

    def test_invoice_html_empty_and_branding(self):
        page = render_invoice_html(
            student_name="Synthetic Student",
            branding={"name": "Branded Example School",
                      "motto": "Learn & grow"},
        )
        self.assertIn("Branded Example School", page)
        self.assertIn("Learn &amp; grow", page)
        self.assertIn("(No fee lines recorded)", page)
        self.assertIn("(No payments recorded)", page)
        self.assertIn("no_charge", page)

    def test_invoice_html_due_date_string_and_blank_name(self):
        page = render_invoice_html(**self._invoice_kwargs(
            due_date="31 January 2027"))
        self.assertIn("31 January 2027", page)
        with self.assertRaises(ValueError):
            render_invoice_html(student_name="  ")

    def test_invoice_pdf_magic_bytes(self):
        pdf = render_invoice_pdf(**self._invoice_kwargs())
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertIn(b"Fee Invoice", pdf)
        self.assertIn(b"NGN 32,500.00", pdf)
        self.assertIn(b"recorded by the school", pdf)


class ReceiptRenderTests(unittest.TestCase):
    def _payment(self):
        return FeePaymentInfo(
            D("20000"), method_label="Bank transfer",
            reference="REF-123", paid_on=datetime.date(2027, 1, 10),
        )

    def test_receipt_html_with_summary(self):
        summary = invoice_summary([D("52500")], [D("20000")])
        page = render_receipt_html(
            student_name="Synthetic Student",
            payment=self._payment(),
            summary=summary,
            student_id="SYN-001",
            class_name="JSS 1A",
            currency_label="NGN",
            invoice_ref="INV-001",
            school_name="Example School",
        )
        self.assertIn("Fee Receipt", page)
        self.assertIn("NGN 20,000.00", page)
        self.assertIn("Bank transfer", page)
        self.assertIn("REF-123", page)
        self.assertIn("2027-01-10", page)
        self.assertIn("Balance after this payment", page)
        self.assertIn("NGN 32,500.00", page)
        self.assertIn("part_paid", page)
        self.assertIn("recorded by the school", page)
        self.assertIn("does not provide online payment", page)

    def test_receipt_html_dict_payment_no_summary_escapes(self):
        page = render_receipt_html(
            student_name="<b>Synthetic</b>",
            payment={"amount": "500", "method_label": "<Cash>"},
        )
        self.assertNotIn("<b>Synthetic</b>", page)
        self.assertIn("&lt;b&gt;Synthetic&lt;/b&gt;", page)
        self.assertIn("&lt;Cash&gt;", page)
        self.assertIn("500.00", page)
        self.assertNotIn("Balance after this payment", page)
        self.assertIn("(not recorded)", page)

    def test_receipt_pdf_magic_bytes(self):
        summary = invoice_summary([D("1000")], [D("1000")])
        pdf = render_receipt_pdf(
            student_name="Synthetic Student",
            payment=self._payment(),
            summary=summary,
            currency_label="NGN",
        )
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertIn(b"Fee Receipt", pdf)
        self.assertIn(b"Balance after this payment", pdf)
        self.assertIn(b"recorded by the school", pdf)

    def test_receipt_negative_payment_raises(self):
        with self.assertRaises(ValueError):
            render_receipt_html(
                student_name="Synthetic Student",
                payment=FeePaymentInfo(D("-1")),
            )


class LibraryLoanTests(unittest.TestCase):
    def _loan(self, **overrides):
        kwargs = dict(
            copy_code="BK-001",
            student_id="SYN-001",
            borrowed_on=datetime.date(2027, 1, 1),
            due_on=datetime.date(2027, 1, 15),
        )
        kwargs.update(overrides)
        return LoanInfo(**kwargs)

    def test_status_constants(self):
        self.assertEqual(
            LOAN_STATUSES,
            ("on_loan", "overdue", "returned", "returned_late"),
        )
        self.assertEqual(
            RESERVATION_STATUSES,
            ("waiting", "ready", "fulfilled", "cancelled"),
        )

    def test_on_loan_and_due_today_not_overdue(self):
        loan = self._loan()
        self.assertEqual(loan_status(loan, today=datetime.date(2027, 1, 10)),
                         "on_loan")
        self.assertEqual(loan_status(loan, today=datetime.date(2027, 1, 15)),
                         "on_loan")
        self.assertFalse(is_overdue(loan, today=datetime.date(2027, 1, 15)))
        self.assertEqual(overdue_days(loan, today=datetime.date(2027, 1, 15)), 0)

    def test_overdue(self):
        loan = self._loan()
        self.assertEqual(loan_status(loan, today=TODAY), "overdue")
        self.assertTrue(is_overdue(loan, today=TODAY))
        self.assertEqual(overdue_days(loan, today=TODAY), 5)

    def test_returned_on_time_and_early(self):
        for returned in (datetime.date(2027, 1, 15),
                         datetime.date(2027, 1, 5)):
            loan = self._loan(returned_on=returned)
            self.assertEqual(loan_status(loan, today=TODAY), "returned")
            self.assertFalse(is_overdue(loan, today=TODAY))
            self.assertEqual(overdue_days(loan, today=TODAY), 0)

    def test_returned_late_keeps_days_late(self):
        loan = self._loan(returned_on=datetime.date(2027, 1, 18))
        self.assertEqual(loan_status(loan, today=TODAY), "returned_late")
        # No longer overdue (the copy is back), but 3 days late.
        self.assertFalse(is_overdue(loan, today=TODAY))
        self.assertEqual(overdue_days(loan, today=TODAY), 3)

    def test_iso_strings_and_dicts(self):
        loan = LoanInfo("BK-002", "SYN-002", "2027-01-01", "2027-01-15")
        self.assertEqual(loan.borrowed_on, datetime.date(2027, 1, 1))
        self.assertEqual(
            loan_status(
                {"borrowed_on": "2027-01-01", "due_on": "2027-01-15"},
                today="2027-01-20",
            ),
            "overdue",
        )

    def test_validate_loan_dates(self):
        self.assertEqual(
            validate_loan_dates("2027-01-01", "2027-01-15"), [])
        self.assertEqual(
            validate_loan_dates("2027-01-01", "2027-01-15", "2027-01-05"),
            [],
        )
        self.assertTrue(validate_loan_dates("2027-01-15", "2027-01-01"))
        self.assertTrue(
            validate_loan_dates("2027-01-10", "2027-01-15", "2027-01-01"))
        self.assertTrue(validate_loan_dates("not a date", "2027-01-15"))
        self.assertTrue(validate_loan_dates(None, "2027-01-15"))


class LibraryReservationTests(unittest.TestCase):
    def _reservations(self):
        return [
            ReservationInfo("Example Novel", "SYN-003",
                            datetime.date(2027, 1, 12), sequence=2),
            ReservationInfo("Example Novel", "SYN-001",
                            datetime.date(2027, 1, 10), sequence=5),
            ReservationInfo("Example Novel", "SYN-002",
                            datetime.date(2027, 1, 12), sequence=1),
            ReservationInfo("Example Novel", "SYN-004",
                            datetime.date(2027, 1, 9),
                            status="fulfilled"),
            ReservationInfo("Example Novel", "SYN-005",
                            datetime.date(2027, 1, 9),
                            status="cancelled"),
        ]

    def test_next_reservation_fifo(self):
        nxt = next_reservation(self._reservations())
        self.assertEqual(nxt.student_id, "SYN-001")  # earliest date first

    def test_same_day_sequence_breaks_tie(self):
        reservations = [
            r for r in self._reservations()
            if r.reserved_on == datetime.date(2027, 1, 12)
        ]
        self.assertEqual(next_reservation(reservations).student_id, "SYN-002")
        queue = reservation_queue(reservations)
        self.assertEqual([r.student_id for r in queue],
                         ["SYN-002", "SYN-003"])

    def test_queue_includes_ready_excludes_done(self):
        reservations = self._reservations() + [
            ReservationInfo("Example Novel", "SYN-006",
                            datetime.date(2027, 1, 8), status="ready"),
        ]
        queue = reservation_queue(reservations)
        self.assertEqual(
            [r.student_id for r in queue],
            ["SYN-006", "SYN-001", "SYN-002", "SYN-003"],
        )
        # Ready already has a copy held, so next waiting is SYN-001.
        self.assertEqual(next_reservation(reservations).student_id, "SYN-001")

    def test_no_waiting_reservation(self):
        self.assertIsNone(next_reservation([]))
        self.assertIsNone(next_reservation([
            ReservationInfo("Example Novel", "SYN-001",
                            datetime.date(2027, 1, 10), status="ready"),
        ]))
        self.assertEqual(reservation_queue([]), [])

    def test_invalid_status_rejected(self):
        with self.assertRaises(ValueError):
            ReservationInfo("Example Novel", "SYN-001",
                            datetime.date(2027, 1, 10), status="lost")


class BehaviourTests(unittest.TestCase):
    def _records(self):
        return [
            BehaviourRecordInfo("SYN-001", 5, category="helpfulness",
                                class_name="JSS 1A", house="Blue"),
            BehaviourRecordInfo("SYN-001", -2, category="lateness",
                                class_name="JSS 1A", house="Blue"),
            BehaviourRecordInfo("SYN-002", 3, category="effort",
                                class_name="JSS 1A", house="Red"),
            BehaviourRecordInfo("SYN-003", -4, category="disruption"),
            {"student_id": "SYN-002", "points": -1,
             "category": "uniform", "class_name": "JSS 1B", "house": "Red"},
        ]

    def test_categories_are_examples(self):
        for expected in ("helpfulness", "effort", "leadership",
                         "disruption", "lateness", "uniform", "other"):
            self.assertIn(expected, BEHAVIOUR_CATEGORIES)
        # A school-configured category outside the examples is fine.
        record = BehaviourRecordInfo("SYN-001", 2, category="kindness")
        self.assertEqual(record.category, "kindness")
        self.assertEqual(BehaviourRecordInfo("SYN-001", 2).category, "other")

    def test_validate_points(self):
        self.assertEqual(validate_behaviour_points(5), [])
        self.assertEqual(validate_behaviour_points(-100), [])
        self.assertEqual(validate_behaviour_points(100), [])
        for bad in (0, 101, -101, True, False, 2.5, 5.0, "5", None):
            self.assertTrue(validate_behaviour_points(bad), repr(bad))

    def test_summarise_points(self):
        summary = summarise_points(self._records())
        self.assertEqual(
            summary,
            PointsSummary(positive=8, negative=-7, net=1, record_count=5),
        )
        self.assertEqual(
            summarise_points([]),
            PointsSummary(positive=0, negative=0, net=0, record_count=0),
        )

    def test_summarise_rejects_invalid_points(self):
        with self.assertRaises(ValueError):
            summarise_points([BehaviourRecordInfo("SYN-001", 0)])
        with self.assertRaises(ValueError):
            summarise_points([{"student_id": "SYN-001", "points": 500}])

    def test_points_by_student(self):
        by_student = points_by_student(self._records())
        self.assertEqual(list(by_student), ["SYN-001", "SYN-002", "SYN-003"])
        self.assertEqual(by_student["SYN-001"],
                         PointsSummary(5, -2, 3, 2))
        self.assertEqual(by_student["SYN-002"],
                         PointsSummary(3, -1, 2, 2))
        self.assertEqual(by_student["SYN-003"],
                         PointsSummary(0, -4, -4, 1))

    def test_points_by_group_class_and_house(self):
        by_class = points_by_group(self._records())
        self.assertEqual(by_class["JSS 1A"], PointsSummary(8, -2, 6, 3))
        self.assertEqual(by_class["JSS 1B"], PointsSummary(0, -1, -1, 1))
        self.assertEqual(by_class["(no class)"], PointsSummary(0, -4, -4, 1))

        by_house = points_by_group(self._records(), use_house=True)
        self.assertEqual(by_house["Blue"], PointsSummary(5, -2, 3, 2))
        self.assertEqual(by_house["Red"], PointsSummary(3, -1, 2, 2))
        self.assertEqual(by_house["(no house)"], PointsSummary(0, -4, -4, 1))

        # Group totals add back up to the overall totals.
        overall = summarise_points(self._records())
        for grouped in (by_class, by_house):
            self.assertEqual(
                sum(s.net for s in grouped.values()), overall.net)
            self.assertEqual(
                sum(s.record_count for s in grouped.values()),
                overall.record_count,
            )

    def test_no_negative_leaderboard_function(self):
        for name in ("negative_leaderboard", "leaderboard",
                     "rank_students", "ranking", "worst_students",
                     "bottom_students", "points_leaderboard"):
            self.assertFalse(hasattr(behaviour, name), name)


class ClinicTests(unittest.TestCase):
    def _visits(self):
        return [
            ClinicVisitInfo(
                datetime.date(2027, 1, 10),
                reason_category="first aid",
                guardian_summary="Small cut cleaned and dressed.",
            ),
            {
                "visited_on": "2027-01-18",
                "reason_category": "feeling unwell",
                "guardian_summary": "Rested, then returned to class.",
                "follow_up_on": "2027-01-25",
                "staff_notes": "INTERNAL: do not show guardians",
                "diagnosis": "INTERNAL: suspected condition",
                "internal_flag": True,
            },
            ClinicVisitInfo(
                datetime.date(2027, 1, 5),
                reason_category="first aid",
                guardian_summary="Ice pack applied.",
                follow_up_on=datetime.date(2027, 1, 7),
            ),
        ]

    def test_visit_info_has_no_staff_fields(self):
        visit = ClinicVisitInfo(datetime.date(2027, 1, 10))
        self.assertFalse(hasattr(visit, "staff_notes"))
        self.assertFalse(hasattr(visit, "diagnosis"))
        with self.assertRaises(TypeError):
            ClinicVisitInfo(
                datetime.date(2027, 1, 10), staff_notes="internal")

    def test_guardian_summary_newest_first_exact_fields(self):
        summary = guardian_clinic_summary(self._visits())
        self.assertEqual(
            [entry["visited_on"] for entry in summary],
            ["2027-01-18", "2027-01-10", "2027-01-05"],
        )
        for entry in summary:
            self.assertEqual(
                set(entry),
                {"visited_on", "reason_category", "guardian_summary",
                 "follow_up_on"},
            )
        self.assertEqual(summary[0]["follow_up_on"], "2027-01-25")
        self.assertIsNone(summary[1]["follow_up_on"])
        self.assertEqual(summary[2]["follow_up_on"], "2027-01-07")

    def test_guardian_summary_drops_staff_notes_and_diagnosis(self):
        summary = guardian_clinic_summary(self._visits())
        rendered = repr(summary)
        self.assertNotIn("staff_notes", rendered)
        self.assertNotIn("diagnosis", rendered)
        self.assertNotIn("INTERNAL", rendered)
        self.assertNotIn("internal_flag", rendered)

    def test_guardian_summary_empty_and_missing_date(self):
        self.assertEqual(guardian_clinic_summary([]), [])
        with self.assertRaises(ValueError):
            guardian_clinic_summary([{"reason_category": "first aid"}])

    def test_visit_counts_with_denominators(self):
        counts = clinic_visit_counts(self._visits() + [
            ClinicVisitInfo(datetime.date(2027, 1, 19)),
        ])
        self.assertEqual(counts["total"], 4)
        self.assertEqual(
            counts["by_reason"],
            {"(not recorded)": 1, "feeling unwell": 1, "first aid": 2},
        )
        self.assertEqual(
            sum(counts["by_reason"].values()), counts["total"])
        self.assertEqual(
            clinic_visit_counts([]), {"total": 0, "by_reason": {}})


class ModuleSurfaceTests(unittest.TestCase):
    def test_modules_import_without_django(self):
        for module in (fees, library, behaviour, clinic):
            self.assertTrue(module.__name__.startswith("eduassess."))


if __name__ == "__main__":
    unittest.main()
