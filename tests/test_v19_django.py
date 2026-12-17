"""v1.9 Django layer: fees, library, behaviour, clinic.

Source-level assertions run everywhere. Live tests run when Django
is installed: throwaway in-memory settings, real
``eduassess_django.urls``, synthetic data only.
"""
import datetime
import pathlib
import unittest
from decimal import Decimal

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class SourceWiringTests(unittest.TestCase):
    def test_models_and_migration(self):
        models = read("models.py")
        for name in (
            "class FeeInvoice", "class FeeLineItem",
            "class FeePayment", "class LibraryBook",
            "class BookCopy", "class LibraryLoan",
            "class LibraryReservation", "class BehaviourRecord",
            "class ClinicVisit",
            "eduassess_one_active_loan_per_copy",
            "eduassess_behaviour_points_nonzero",
            "house = models.CharField",
            "currency_label = models.CharField",
        ):
            self.assertIn(name, models)
        # No diagnosis field anywhere on the clinic model.
        self.assertNotIn("diagnosis = models", models)
        migration = read(
            "migrations",
            "0017_v19_fees_library_behaviour_clinic.py",
        )
        for name in (
            "FeeInvoice", "FeeLineItem", "FeePayment",
            "LibraryBook", "BookCopy", "LibraryLoan",
            "LibraryReservation", "BehaviourRecord", "ClinicVisit",
            "0016_v18_assignments_rubrics_objectives_meetings",
        ):
            self.assertIn(name, migration)

    def test_urls_admin_templates(self):
        urls = read("urls.py")
        for name in (
            "fees", "fee_detail", "fee_invoice", "fee_invoice_pdf",
            "fee_receipt", "fee_receipt_pdf", "fee_defaulters",
            "library", "library_loans", "library_loan_return",
            "library_reservations", "behaviour", "clinic",
            "clinic_detail", "portal_fees", "portal_library",
            "portal_behaviour", "portal_clinic", "school_tools",
        ):
            self.assertIn(name, urls)
        admin = read("admin.py")
        for name in (
            "FeeInvoiceAdmin", "FeeLineItemAdmin", "FeePaymentAdmin",
            "LibraryBookAdmin", "BookCopyAdmin", "LibraryLoanAdmin",
            "LibraryReservationAdmin", "BehaviourRecordAdmin",
            "ClinicVisitAdmin", "is_health_staff",
        ):
            self.assertIn(name, admin)
        for template in (
            "fees.html", "fee_detail.html", "fee_defaulters.html",
            "library.html", "library_loans.html",
            "library_reservations.html", "behaviour.html",
            "clinic.html", "clinic_detail.html", "portal_fees.html",
            "portal_library.html", "portal_behaviour.html",
            "portal_clinic.html",
        ):
            source = read("templates", "eduassess_django", template)
            self.assertIn(
                '{% extends "eduassess_django/base.html" %}', source
            )
            self.assertNotIn("<script", source)
        portal_student = read(
            "templates", "eduassess_django", "portal_student.html"
        )
        for name in (
            "portal_fees", "portal_library", "portal_behaviour",
            "portal_clinic",
        ):
            self.assertIn(f"eduassess:{name}", portal_student)

    def test_backup_and_health_wiring(self):
        services = read("services.py")
        for section in (
            '"fee_invoices"', '"library_books"', '"book_copies"',
            '"library_loans"', '"library_reservations"',
            '"behaviour_records"', '"clinic_visits"',
        ):
            self.assertIn(section, services)
        self.assertIn("include_clinic", services)
        self.assertIn("EDUASSESS_BACKUP_INCLUDE_CLINIC", services)
        self.assertIn("def is_health_staff", services)
        self.assertIn("def health_group_name", services)
        self.assertIn("def currency_label", services)
        command = read(
            "management", "commands", "export_backup.py"
        )
        self.assertIn("--include-clinic", command)


_PREVIOUS_ROOT_URLCONF = None


def _bootstrap_django():
    """Configure throwaway Django settings; return False to skip."""
    global _PREVIOUS_ROOT_URLCONF
    try:
        import django
        from django.conf import settings
    except ImportError:
        return False
    import sys
    import types

    urlconf = sys.modules.setdefault(
        "eduassess_v19_test_urls",
        types.ModuleType("eduassess_v19_test_urls"))
    templates = [{
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [], "APP_DIRS": True,
        "OPTIONS": {"context_processors": [
            "django.template.context_processors.request",
            "django.contrib.auth.context_processors.auth",
            "django.contrib.messages.context_processors.messages",
        ]},
    }]
    middleware = [
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.common.CommonMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
    ]
    if not settings.configured:
        settings.configure(
            DEBUG=False,
            SECRET_KEY="v19-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v19_test_urls",
            LOGIN_URL="/accounts/login/",
            INSTALLED_APPS=[
                "django.contrib.contenttypes",
                "django.contrib.auth",
                "django.contrib.sessions",
                "django.contrib.messages",
                "django.contrib.staticfiles",
                "django.contrib.admin",
                "eduassess_django",
            ],
            MIDDLEWARE=middleware,
            TEMPLATES=templates,
            DATABASES={"default": {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": ":memory:",
            }},
            USE_TZ=True,
            STATIC_URL="/static/",
            PASSWORD_HASHERS=[
                "django.contrib.auth.hashers.MD5PasswordHasher"],
        )
    else:
        db_name = settings.DATABASES.get("default", {}).get("NAME")
        if db_name != ":memory:":
            return False
        from django.template import engines
        from django.urls import clear_url_caches

        _PREVIOUS_ROOT_URLCONF = getattr(settings, "ROOT_URLCONF", None)
        settings.ROOT_URLCONF = "eduassess_v19_test_urls"
        settings.LOGIN_URL = "/accounts/login/"
        settings.SESSION_ENGINE = (
            "django.contrib.sessions.backends.signed_cookies"
        )
        settings.MIDDLEWARE = middleware
        settings.TEMPLATES = templates
        if not getattr(settings, "STATIC_URL", None):
            settings.STATIC_URL = "/static/"
        settings.PASSWORD_HASHERS = [
            "django.contrib.auth.hashers.MD5PasswordHasher"]
        if "testserver" not in (settings.ALLOWED_HOSTS or []):
            settings.ALLOWED_HOSTS = list(
                settings.ALLOWED_HOSTS or []) + ["testserver"]
        engines._engines.clear()
        clear_url_caches()
    from django.apps import apps

    if not apps.ready:
        django.setup()
    if not hasattr(urlconf, "urlpatterns"):
        from django.urls import clear_url_caches, include, path

        urlconf.urlpatterns = [
            path("eduassess/", include("eduassess_django.urls"))
        ]
        clear_url_caches()
    from django.core.management import call_command

    call_command("migrate", run_syncdb=True, verbosity=0)
    return True


class LiveV19Tests(unittest.TestCase):
    """Live behaviour against an in-memory database (synthetic)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not _bootstrap_django():
            raise unittest.SkipTest(
                "Django unavailable or host settings configured")

    @classmethod
    def tearDownClass(cls):
        global _PREVIOUS_ROOT_URLCONF
        if _PREVIOUS_ROOT_URLCONF:
            from django.conf import settings
            from django.urls import clear_url_caches

            settings.ROOT_URLCONF = _PREVIOUS_ROOT_URLCONF
            _PREVIOUS_ROOT_URLCONF = None
            clear_url_caches()
        super().tearDownClass()

    def setUp(self):
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import Group
        from django.core.cache import cache
        from django.core.management import call_command
        from django.test import Client
        from django.utils import timezone

        from eduassess_django import services
        from eduassess_django.models import (
            AuditLog, BehaviourRecord, BookCopy, ClinicVisit,
            FeeInvoice, FeeLineItem, FeePayment, GuardianProfile,
            LibraryBook, LibraryLoan, LibraryReservation,
            SchoolClass, SchoolSettings, Student, Subject,
            TeacherAssignment,
        )

        self.services = services
        self.AuditLog = AuditLog
        self.BehaviourRecord = BehaviourRecord
        self.BookCopy = BookCopy
        self.ClinicVisit = ClinicVisit
        self.FeeInvoice = FeeInvoice
        self.FeeLineItem = FeeLineItem
        self.FeePayment = FeePayment
        self.LibraryBook = LibraryBook
        self.LibraryLoan = LibraryLoan
        self.LibraryReservation = LibraryReservation
        self.SchoolSettings = SchoolSettings
        self.Student = Student
        self.TeacherAssignment = TeacherAssignment
        call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        self.session = "2026/2027"
        self.term = "Term 1"
        self.today = timezone.localdate()
        self.class_a = SchoolClass.objects.create(
            name="JSS 2", academic_year=self.session)
        self.class_b = SchoolClass.objects.create(
            name="JSS 3", academic_year=self.session)
        self.maths = Subject.objects.create(name="Mathematics")
        self.ada = Student.objects.create(
            student_id="S1", full_name="Ada Synthetic",
            school_class=self.class_a)
        self.bola = Student.objects.create(
            student_id="S2", full_name="Bola Synthetic",
            school_class=self.class_a)
        self.other = Student.objects.create(
            student_id="S3", full_name="Other Synthetic",
            school_class=self.class_b)
        user_model = get_user_model()
        self.staff = user_model.objects.create_user(
            "staff", is_staff=True)
        self.health = user_model.objects.create_user(
            "health", is_staff=True)
        health_group = Group.objects.create(
            name=services.health_group_name())
        self.health.groups.add(health_group)
        self.guardian = user_model.objects.create_user("guardian")
        profile = GuardianProfile.objects.create(user=self.guardian)
        profile.students.set([self.ada])
        self.profile = profile
        self.client = Client()
        self.client.force_login(self.staff)
        self.health_client = Client()
        self.health_client.force_login(self.health)
        self.guardian_client = Client()
        self.guardian_client.force_login(self.guardian)

    # -- helpers -----------------------------------------------------

    def make_invoice(self, student=None, lines="Tuition | 1000.00\n"
                      "PTA levy | 200.50", **overrides):
        data = {
            "student_id": (student or self.ada).pk,
            "term": self.term,
            "session": self.session,
            "currency_label": "NGN",
            "line_items": lines,
        }
        data.update(overrides)
        response = self.client.post("/eduassess/fees/", data)
        self.assertEqual(response.status_code, 302, response.content)
        return self.FeeInvoice.objects.get(
            student=student or self.ada, term=self.term,
            session=self.session)

    def record_payment(self, invoice, amount, **overrides):
        data = {
            "action": "record_payment",
            "amount": amount,
            "method_label": "transfer",
            "reference": "REF-1",
            "paid_on": self.today.isoformat(),
        }
        data.update(overrides)
        response = self.client.post(
            f"/eduassess/fees/{invoice.pk}/", data)
        self.assertEqual(response.status_code, 302, response.content)
        return invoice.payments.order_by("id").last()

    def make_book_copy(self, code="BK-1"):
        book = self.LibraryBook.objects.create(
            title="Synthetic Tales", author="A. Writer",
            isbn="9780000000001", subject=self.maths)
        copy = self.BookCopy.objects.create(
            book=book, copy_code=code)
        return book, copy

    # -- fees --------------------------------------------------------

    def test_fee_lifecycle_partial_paid_overpaid(self):
        invoice = self.make_invoice()
        summary = invoice.summary
        self.assertEqual(summary.total, Decimal("1200.50"))
        self.assertEqual(summary.paid, Decimal("0.00"))
        self.assertEqual(summary.balance, Decimal("1200.50"))
        self.assertEqual(summary.status, "unpaid")
        self.assertIsInstance(summary.total, Decimal)

        self.record_payment(invoice, "500.25")
        summary = invoice.summary
        self.assertEqual(summary.paid, Decimal("500.25"))
        self.assertEqual(summary.balance, Decimal("700.25"))
        self.assertEqual(summary.status, "part_paid")

        self.record_payment(invoice, "700.25", reference="REF-2")
        summary = invoice.summary
        self.assertEqual(summary.balance, Decimal("0.00"))
        self.assertEqual(summary.status, "paid")

        # Overpayment is shown as credit, never capped.
        payment = self.record_payment(
            invoice, "100.00", reference="REF-3")
        summary = invoice.summary
        self.assertEqual(summary.paid, Decimal("1300.50"))
        self.assertEqual(summary.balance, Decimal("0.00"))
        self.assertEqual(summary.overpaid_amount, Decimal("100.00"))
        self.assertEqual(summary.status, "overpaid")
        page = self.client.get(f"/eduassess/fees/{invoice.pk}/")
        self.assertIn(b"overpaid", page.content)
        self.assertIn(b"NGN 100.00", page.content)

        # Printable invoice + receipt, HTML and PDF.
        html = self.client.get(
            f"/eduassess/fees/{invoice.pk}/invoice/")
        self.assertEqual(html.status_code, 200)
        self.assertIn(b"Ada Synthetic", html.content)
        self.assertIn(b"1,200.50", html.content)
        pdf = self.client.get(
            f"/eduassess/fees/{invoice.pk}/invoice.pdf")
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))
        receipt = self.client.get(
            f"/eduassess/fees/{invoice.pk}/payments/"
            f"{payment.pk}/receipt/")
        self.assertEqual(receipt.status_code, 200)
        self.assertIn(b"REF-3", receipt.content)
        receipt_pdf = self.client.get(
            f"/eduassess/fees/{invoice.pk}/payments/"
            f"{payment.pk}/receipt.pdf")
        self.assertTrue(receipt_pdf.content.startswith(b"%PDF"))
        # A payment from another invoice is a 404 here.
        other_invoice = self.make_invoice(student=self.bola)
        self.assertEqual(
            self.client.get(
                f"/eduassess/fees/{other_invoice.pk}/payments/"
                f"{payment.pk}/receipt/").status_code, 404)

        actions = set(self.AuditLog.objects.values_list(
            "action", flat=True))
        self.assertIn("invoice_created", actions)
        self.assertIn("payment_recorded", actions)

        # Bad line / duplicate invoice / bad payment are 400s.
        self.assertEqual(
            self.client.post("/eduassess/fees/", {
                "student_id": self.other.pk, "term": self.term,
                "session": self.session,
                "line_items": "No amount separator",
            }).status_code, 400)
        self.assertEqual(
            self.client.post("/eduassess/fees/", {
                "student_id": self.ada.pk, "term": self.term,
                "session": self.session,
                "line_items": "Tuition | 10",
            }).status_code, 400)
        self.assertEqual(
            self.client.post(
                f"/eduassess/fees/{invoice.pk}/", {
                    "action": "record_payment", "amount": "-5",
                    "paid_on": self.today.isoformat(),
                }).status_code, 400)

    def test_fee_defaulters_denominators_and_guardian(self):
        invoice = self.make_invoice()
        self.record_payment(invoice, "1200.50")
        self.make_invoice(student=self.bola, lines="Tuition | 900")
        page = self.client.get("/eduassess/fees/defaulters/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"1 of 2 invoices", page.content)
        self.assertIn(b"Bola Synthetic", page.content)
        self.assertNotIn(b"Ada Synthetic", page.content)
        filtered = self.client.get(
            "/eduassess/fees/defaulters/",
            {"term": "Term 2", "session": self.session})
        self.assertIn(b"0 of 0 invoices", filtered.content)

        # Guardian sees own child's fees only; other child 404.
        page = self.guardian_client.get(
            f"/eduassess/portal/students/{self.ada.pk}/fees/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"1,200.50", page.content)
        self.assertNotIn(b"Bola Synthetic", page.content)
        self.assertEqual(
            self.guardian_client.get(
                f"/eduassess/portal/students/{self.bola.pk}/fees/"
            ).status_code, 404)
        # Guardian cannot use the staff fees surface.
        self.assertIn(
            self.guardian_client.get(
                "/eduassess/fees/").status_code, (302, 403))

    def test_scope_limited_teacher_refused_fees(self):
        from django.contrib.auth import get_user_model
        from django.test import Client, override_settings

        invoice = self.make_invoice()
        teacher = get_user_model().objects.create_user(
            "teacher", is_staff=True)
        self.TeacherAssignment.objects.create(
            user=teacher, school_class=self.class_a)
        client = Client()
        client.force_login(teacher)
        with override_settings(
                EDUASSESS_ENFORCE_TEACHER_SCOPE=True):
            for url in (
                "/eduassess/fees/",
                f"/eduassess/fees/{invoice.pk}/",
                "/eduassess/fees/defaulters/",
                f"/eduassess/fees/{invoice.pk}/invoice/",
            ):
                self.assertEqual(
                    client.get(url).status_code, 403, url)
            # Library/behaviour stay usable, scope-filtered.
            self.assertEqual(
                client.get("/eduassess/library/loans/").status_code,
                200)
            self.assertEqual(
                client.get("/eduassess/behaviour/").status_code, 200)

    def test_currency_label_resolution(self):
        from django.test import override_settings

        self.assertEqual(self.services.currency_label(), "")
        with override_settings(EDUASSESS_CURRENCY_LABEL="USD"):
            self.assertEqual(self.services.currency_label(), "USD")
            self.SchoolSettings.objects.create(
                currency_label="NGN")
            self.assertEqual(self.services.currency_label(), "NGN")

    # -- library -----------------------------------------------------

    def test_library_issue_return_overdue_reservation(self):
        book, copy = self.make_book_copy()
        borrowed = self.today - datetime.timedelta(days=10)
        due = self.today - datetime.timedelta(days=1)
        response = self.client.post("/eduassess/library/loans/", {
            "copy_code": copy.copy_code,
            "student_id": self.ada.pk,
            "borrowed_on": borrowed.isoformat(),
            "due_on": due.isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        loan = self.LibraryLoan.objects.get(copy=copy)
        copy.refresh_from_db()
        self.assertEqual(copy.status, "on_loan")

        # Double issue of the same copy is refused.
        self.assertEqual(
            self.client.post("/eduassess/library/loans/", {
                "copy_code": copy.copy_code,
                "student_id": self.bola.pk,
                "borrowed_on": self.today.isoformat(),
                "due_on": (
                    self.today + datetime.timedelta(days=7)
                ).isoformat(),
            }).status_code, 400)
        self.assertEqual(self.LibraryLoan.objects.count(), 1)

        # Overdue is flagged for staff and guardian.
        page = self.client.get("/eduassess/library/loans/")
        self.assertIn(b"Overdue (1 of 1", page.content)
        page = self.guardian_client.get(
            f"/eduassess/portal/students/{self.ada.pk}/library/")
        self.assertIn(b"Overdue", page.content)
        self.assertEqual(
            self.guardian_client.get(
                f"/eduassess/portal/students/{self.bola.pk}/library/"
            ).status_code, 404)

        # Bola reserves; returning Ada's loan promotes Bola to ready.
        response = self.client.post(
            "/eduassess/library/reservations/", {
                "action": "create", "book_id": book.pk,
                "student_id": self.bola.pk,
            })
        self.assertEqual(response.status_code, 302)
        reservation = self.LibraryReservation.objects.get(
            book=book, student=self.bola)
        self.assertEqual(reservation.status, "waiting")
        response = self.client.post(
            f"/eduassess/library/loans/{loan.pk}/return/",
            {"returned_on": self.today.isoformat()})
        self.assertEqual(response.status_code, 302)
        loan.refresh_from_db()
        copy.refresh_from_db()
        reservation.refresh_from_db()
        self.assertEqual(loan.returned_on, self.today)
        self.assertEqual(copy.status, "available")
        self.assertEqual(reservation.status, "ready")
        self.assertEqual(
            reservation.ready_until,
            self.today + datetime.timedelta(days=3))
        # Returning again is a 400.
        self.assertEqual(
            self.client.post(
                f"/eduassess/library/loans/{loan.pk}/return/", {}
            ).status_code, 400)

        # Issuing to Bola fulfils the ready reservation.
        response = self.client.post("/eduassess/library/loans/", {
            "copy_id": copy.pk,
            "student_id": self.bola.pk,
            "borrowed_on": self.today.isoformat(),
            "due_on": (
                self.today + datetime.timedelta(days=14)
            ).isoformat(),
        })
        self.assertEqual(response.status_code, 302)
        reservation.refresh_from_db()
        self.assertEqual(reservation.status, "fulfilled")

        # Add book/copy + duplicate copy code + cancel reservation.
        self.assertEqual(
            self.client.post("/eduassess/library/", {
                "action": "add_book", "title": "Second Book",
                "author": "B. Writer",
            }).status_code, 302)
        self.assertEqual(
            self.client.post("/eduassess/library/", {
                "action": "add_copy", "book_id": book.pk,
                "copy_code": copy.copy_code,
            }).status_code, 400)
        self.client.post("/eduassess/library/reservations/", {
            "action": "create", "book_id": book.pk,
            "student_id": self.other.pk,
        })
        other_reservation = self.LibraryReservation.objects.get(
            book=book, student=self.other)
        self.client.post("/eduassess/library/reservations/", {
            "action": "cancel",
            "reservation_id": other_reservation.pk,
        })
        other_reservation.refresh_from_db()
        self.assertEqual(other_reservation.status, "cancelled")

    # -- behaviour ---------------------------------------------------

    def test_behaviour_house_and_class_totals_and_guardian(self):
        # No houses yet: class totals.
        response = self.client.post("/eduassess/behaviour/", {
            "student_id": self.ada.pk, "category": "helpfulness",
            "points": "5", "occurred_on": self.today.isoformat(),
            "summary": "Helped a classmate",
            "detail_notes": "Staff-only detail text",
            "detail_notes_staff_only": "on",
        })
        self.assertEqual(response.status_code, 302)
        self.BehaviourRecord.objects.create(
            student=self.ada, category="effort", points=3,
            occurred_on=self.today, summary="Great effort",
            detail_notes="Guardian-visible detail",
            detail_notes_staff_only=False)
        self.BehaviourRecord.objects.create(
            student=self.bola, category="lateness", points=-2,
            occurred_on=self.today, summary="Late to class")
        page = self.client.get("/eduassess/behaviour/")
        self.assertIn(b"JSS 2", page.content)
        self.assertIn(b"+8", page.content)
        self.assertIn(b"Class totals", page.content)

        # With houses set, house totals replace class totals.
        self.ada.house = "Red House"
        self.ada.save(update_fields=["house"])
        self.bola.house = "Blue House"
        self.bola.save(update_fields=["house"])
        page = self.client.get("/eduassess/behaviour/")
        self.assertIn(b"Red House", page.content)
        self.assertIn(b"Blue House", page.content)
        self.assertIn(b"House totals", page.content)

        # Zero points refused.
        self.assertEqual(
            self.client.post("/eduassess/behaviour/", {
                "student_id": self.ada.pk, "category": "effort",
                "points": "0", "summary": "Nothing",
            }).status_code, 400)

        # Guardian: own summary + non-staff-only detail only.
        page = self.guardian_client.get(
            f"/eduassess/portal/students/{self.ada.pk}/behaviour/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Helped a classmate", page.content)
        self.assertIn(b"Guardian-visible detail", page.content)
        self.assertNotIn(b"Staff-only detail text", page.content)
        self.assertNotIn(b"Bola Synthetic", page.content)
        self.assertEqual(
            self.guardian_client.get(
                f"/eduassess/portal/students/{self.bola.pk}/"
                "behaviour/").status_code, 404)

    # -- clinic ------------------------------------------------------

    def test_clinic_health_role_audit_and_guardian(self):
        # Plain staff (not health group) are refused everywhere.
        self.assertEqual(
            self.client.get("/eduassess/clinic/").status_code, 403)
        self.assertFalse(self.services.is_health_staff(self.staff))
        self.assertTrue(self.services.is_health_staff(self.health))

        # Health staff record a visit.
        response = self.health_client.post("/eduassess/clinic/", {
            "student_id": self.ada.pk,
            "visited_on": self.today.isoformat(),
            "reason_category": "first aid",
            "guardian_summary": "Seen in clinic, resting now.",
            "staff_notes": "Internal staff note text",
        })
        self.assertEqual(response.status_code, 302)
        visit = self.ClinicVisit.objects.get(student=self.ada)
        # Plain staff cannot open the detail either.
        self.assertEqual(
            self.client.get(
                f"/eduassess/clinic/{visit.pk}/").status_code, 403)
        page = self.health_client.get(
            f"/eduassess/clinic/{visit.pk}/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Internal staff note text", page.content)
        page = self.health_client.get("/eduassess/clinic/")
        self.assertEqual(page.status_code, 200)

        # Audit rows exist and never carry note/summary text.
        audit = list(self.AuditLog.objects.filter(
            action__in=("clinic_accessed", "clinic_visit_recorded")))
        self.assertGreaterEqual(len(audit), 3)
        for row in audit:
            self.assertNotIn("Internal staff note", row.detail)
            self.assertNotIn("resting now", row.detail)
        recorded = self.AuditLog.objects.get(
            action="clinic_visit_recorded")
        self.assertEqual(recorded.student_id, self.ada.pk)

        # Guardian sees the summary only; other child 404; audited.
        page = self.guardian_client.get(
            f"/eduassess/portal/students/{self.ada.pk}/clinic/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Seen in clinic, resting now.", page.content)
        self.assertNotIn(b"Internal staff note", page.content)
        self.assertEqual(
            self.guardian_client.get(
                f"/eduassess/portal/students/{self.bola.pk}/clinic/"
            ).status_code, 404)
        self.assertTrue(self.AuditLog.objects.filter(
            action="clinic_guardian_viewed",
            student=self.ada).exists())

        # Admin: non-health staff get nothing, health staff do.
        # (Skipped when a host/earlier test module configured
        # settings without the admin app; source wiring above
        # still covers the registration.)
        from django.conf import settings as django_settings

        if "django.contrib.admin" not in (
            django_settings.INSTALLED_APPS or []
        ):
            teacher, approver = self.services.ensure_role_groups()
            self.assertIsNotNone(teacher)
            return
        from django.contrib import admin as django_admin
        from django.test import RequestFactory

        from eduassess_django.admin import ClinicVisitAdmin

        model_admin = ClinicVisitAdmin(
            self.ClinicVisit, django_admin.site)
        factory = RequestFactory()
        staff_request = factory.get("/admin/")
        staff_request.user = self.staff
        self.assertFalse(
            model_admin.has_view_permission(staff_request))
        self.assertFalse(
            model_admin.has_add_permission(staff_request))
        self.assertEqual(
            model_admin.get_queryset(staff_request).count(), 0)
        health_request = factory.get("/admin/")
        health_request.user = self.health
        self.assertTrue(
            model_admin.has_view_permission(health_request))
        self.assertEqual(
            model_admin.get_queryset(health_request).count(), 1)

        # ensure_role_groups creates the health group, returns 2.
        from django.contrib.auth.models import Group

        Group.objects.filter(
            name=self.services.health_group_name()).delete()
        teacher, approver = self.services.ensure_role_groups()
        self.assertTrue(Group.objects.filter(
            name=self.services.health_group_name()).exists())
        self.assertIsNotNone(teacher)
        self.assertIsNotNone(approver)

    # -- backup ------------------------------------------------------

    def _seed_backup_data(self):
        self.ada.house = "Red House"
        self.ada.save(update_fields=["house"])
        self.SchoolSettings.objects.create(currency_label="NGN")
        invoice = self.make_invoice()
        self.record_payment(invoice, "500.25")
        book, copy = self.make_book_copy()
        loan = self.LibraryLoan.objects.create(
            copy=copy, student=self.ada,
            borrowed_on=self.today - datetime.timedelta(days=3),
            due_on=self.today + datetime.timedelta(days=11))
        copy.status = "on_loan"
        copy.save(update_fields=["status"])
        reservation = self.LibraryReservation.objects.create(
            book=book, student=self.bola, status="waiting")
        self.BehaviourRecord.objects.create(
            student=self.ada, category="helpfulness", points=5,
            occurred_on=self.today, summary="Helped a classmate",
            detail_notes="Staff-only detail text",
            detail_notes_staff_only=True)
        visit = self.ClinicVisit.objects.create(
            student=self.ada, visited_on=self.today,
            reason_category="first aid",
            guardian_summary="Seen in clinic, resting now.",
            staff_notes="Internal staff note text")
        return invoice, book, copy, loan, reservation, visit

    def test_backup_excludes_clinic_by_default_and_round_trip(self):
        from django.core.management import call_command

        self._seed_backup_data()

        # Default export: no clinic section, no staff notes anywhere.
        backup = self.services.export_backup()
        self.assertNotIn("clinic_visits", backup["data"])
        self.assertFalse(backup["clinic_included"])
        self.assertNotIn("Internal staff note", str(backup))
        self.assertTrue(any(
            entry.startswith("clinic_visits")
            for entry in backup["excluded"]))
        for section in (
            "fee_invoices", "library_books", "book_copies",
            "library_loans", "library_reservations",
            "behaviour_records",
        ):
            self.assertEqual(len(backup["data"][section]), 1, section)
        fee_record = backup["data"]["fee_invoices"][0]
        self.assertEqual(
            fee_record["line_items"][0]["amount"], "1000.00")
        self.assertIsInstance(
            fee_record["payments"][0]["amount"], str)
        self.assertEqual(
            backup["data"]["students"][0]["house"], "Red House")
        self.assertEqual(
            backup["data"]["school_settings"]["currency_label"],
            "NGN")

        # Explicit opt-in includes clinic (staff notes and all).
        with_clinic = self.services.export_backup(
            include_clinic=True)
        self.assertTrue(with_clinic["clinic_included"])
        self.assertEqual(
            len(with_clinic["data"]["clinic_visits"]), 1)
        self.assertIn(
            "Internal staff note",
            str(with_clinic["data"]["clinic_visits"]))

        # Dry-run restore writes nothing.
        counts_before = (
            self.FeeInvoice.objects.count(),
            self.ClinicVisit.objects.count(),
            self.AuditLog.objects.count(),
        )
        report = self.services.import_backup(
            with_clinic, dry_run=True)
        self.assertEqual(report["errors"], [])
        self.assertEqual(counts_before, (
            self.FeeInvoice.objects.count(),
            self.ClinicVisit.objects.count(),
            self.AuditLog.objects.count(),
        ))

        # Apply into an empty database: everything round-trips,
        # clinic included. The one expected error is the guardian
        # profile: flush removed the user account and restore
        # never creates accounts (documented backup behaviour).
        call_command("flush", verbosity=0, interactive=False)
        report = self.services.import_backup(
            with_clinic, dry_run=False)
        self.assertEqual(len(report["errors"]), 1, report)
        self.assertIn("guardian_profiles", report["errors"][0])
        invoice = self.FeeInvoice.objects.get()
        self.assertEqual(invoice.summary.total, Decimal("1200.50"))
        self.assertEqual(invoice.summary.paid, Decimal("500.25"))
        self.assertEqual(invoice.summary.balance, Decimal("700.25"))
        self.assertEqual(invoice.currency_label, "NGN")
        self.assertEqual(self.LibraryBook.objects.count(), 1)
        copy = self.BookCopy.objects.get(copy_code="BK-1")
        self.assertEqual(copy.status, "on_loan")
        self.assertEqual(self.LibraryLoan.objects.count(), 1)
        self.assertEqual(
            self.LibraryReservation.objects.get().status, "waiting")
        record = self.BehaviourRecord.objects.get()
        self.assertEqual(record.points, 5)
        self.assertTrue(record.detail_notes_staff_only)
        visit = self.ClinicVisit.objects.get()
        self.assertEqual(
            visit.staff_notes, "Internal staff note text")
        ada = self.Student.objects.get(student_id="S1")
        self.assertEqual(ada.house, "Red House")
        self.assertEqual(
            self.SchoolSettings.objects.get().currency_label, "NGN")

        # Re-import is idempotent: no duplicates, no errors.
        report = self.services.import_backup(
            with_clinic, dry_run=False)
        self.assertEqual(len(report["errors"]), 1, report)
        self.assertIn("guardian_profiles", report["errors"][0])
        self.assertEqual(self.FeeInvoice.objects.count(), 1)
        self.assertEqual(self.FeeLineItem.objects.count(), 2)
        self.assertEqual(self.FeePayment.objects.count(), 1)
        self.assertEqual(self.LibraryLoan.objects.count(), 1)
        self.assertEqual(self.LibraryReservation.objects.count(), 1)
        self.assertEqual(self.BehaviourRecord.objects.count(), 1)
        self.assertEqual(self.ClinicVisit.objects.count(), 1)

        # Old backup without v1.9 sections still restores; an
        # unknown section is reported as a conflict, not an error.
        old = {
            "schema_version": 1,
            "data": {
                key: value
                for key, value in backup["data"].items()
                if key not in (
                    "fee_invoices", "library_books", "book_copies",
                    "library_loans", "library_reservations",
                    "behaviour_records", "clinic_visits",
                )
            },
        }
        # The flushed guardian account cannot be restored (restore
        # never creates accounts); that behaviour is asserted
        # above, so leave it out of the old-backup check.
        old["data"]["guardian_profiles"] = []
        for student in old["data"]["students"]:
            student.pop("house", None)
        if old["data"].get("school_settings"):
            old["data"]["school_settings"].pop(
                "currency_label", None)
        report = self.services.import_backup(old, dry_run=True)
        self.assertEqual(report["errors"], [])
        old["data"]["mystery_section"] = []
        report = self.services.import_backup(old, dry_run=True)
        self.assertEqual(report["errors"], [])
        self.assertTrue(any(
            "mystery_section" in conflict
            for conflict in report["conflicts"]))


if __name__ == "__main__":
    unittest.main()
