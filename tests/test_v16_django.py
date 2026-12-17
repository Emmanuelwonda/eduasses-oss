"""v1.6 Django layer: exam timetable, ID cards, outbox dispatch,
data-quality dashboard.

Source-level assertions run everywhere (the pattern of
``test_v15_django``). Live tests run when Django is installed: they
bootstrap throwaway in-memory settings, use the real
``eduassess_django.urls``, and drive the real views/commands with
synthetic data only. Email tests use Django's locmem backend and a
failing backend stub defined here -- no real mail is ever sent.
"""
import datetime
import io
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class SourceWiringTests(unittest.TestCase):
    def test_models_and_migration(self):
        models = read("models.py")
        for name in (
            "class ExamSlot", "exam_slots", "retry_count",
            "last_error", "sent_at",
        ):
            self.assertIn(name, models)
        migration = read(
            "migrations", "0014_v16_exam_timetable_outbox.py"
        )
        for name in (
            "ExamSlot", "retry_count", "last_error", "sent_at",
            "0013_v15_components_gpa",
        ):
            self.assertIn(name, migration)

    def test_urls_admin_nav_templates(self):
        urls = read("urls.py")
        for name in (
            "exam_timetable", "exam_timetable_print",
            "exam_timetable_pdf", "portal_timetable", "id_cards",
            "id_cards_print", "id_cards_pdf", "data_quality",
            "data_quality_csv", "exam_tools",
        ):
            self.assertIn(name, urls)
        admin = read("admin.py")
        self.assertIn("ExamSlotAdmin", admin)
        self.assertIn("ExamSlot", admin.split(")", 1)[0])
        base = read("templates", "eduassess_django", "base.html")
        for name in ("exam_timetable", "id_cards", "data_quality"):
            self.assertIn(f"eduassess:{name}", base)
        for template in (
            "exam_timetable.html", "id_cards.html", "data_quality.html",
            "portal_timetable.html",
        ):
            source = read("templates", "eduassess_django", template)
            self.assertIn(
                '{% extends "eduassess_django/base.html" %}', source
            )
        portal_student = read(
            "templates", "eduassess_django", "portal_student.html"
        )
        self.assertIn("eduassess:portal_timetable", portal_student)
        po = read("locale", "en", "LC_MESSAGES", "django.po")
        for msgid in ("Exam timetable", "Student ID cards",
                      "Data quality"):
            self.assertIn(f'msgid "{msgid}"', po)

    def test_dispatch_command_and_backup_section(self):
        command = read(
            "management", "commands", "dispatch_outbox.py"
        )
        for name in (
            "--send", "--dry-run", "--limit", "get_connection",
            "EmailMessage", "DEFAULT_FROM_EMAIL", "announcement",
        ):
            self.assertIn(name, command)
        services = read("services.py")
        self.assertIn('"exam_slots"', services)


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
        "eduassess_v16_test_urls",
        types.ModuleType("eduassess_v16_test_urls"))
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
            SECRET_KEY="v16-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v16_test_urls",
            LOGIN_URL="/accounts/login/",
            INSTALLED_APPS=[
                "django.contrib.contenttypes",
                "django.contrib.auth",
                "django.contrib.sessions",
                "django.contrib.messages",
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
        settings.ROOT_URLCONF = "eduassess_v16_test_urls"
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


try:
    from django.core.mail.backends.base import BaseEmailBackend

    class FailingEmailBackend(BaseEmailBackend):
        """Synthetic backend that always fails (tests only)."""

        def send_messages(self, email_messages):
            raise RuntimeError("synthetic backend failure " + "x" * 600)

except Exception:  # Django absent: source tests only.
    FailingEmailBackend = None


class LiveV16Tests(unittest.TestCase):
    """Live behaviour against an in-memory database (synthetic data)."""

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
        from django.core.cache import cache
        from django.core.management import call_command
        from django.test import Client, override_settings

        from eduassess_django import services
        from eduassess_django.models import (
            Attendance, AttendanceRecord, AuditLog, CommentApproval,
            ExamSlot, GuardianAccessLink, GuardianProfile,
            NotificationOutbox, SchoolClass, Score, Student, Subject,
            StudentSubjectRegistration, TeacherAssignment,
        )

        self.services = services
        self.Attendance = Attendance
        self.AttendanceRecord = AttendanceRecord
        self.AuditLog = AuditLog
        self.CommentApproval = CommentApproval
        self.ExamSlot = ExamSlot
        self.GuardianAccessLink = GuardianAccessLink
        self.NotificationOutbox = NotificationOutbox
        self.Score = Score
        self.Student = Student
        self.StudentSubjectRegistration = StudentSubjectRegistration
        self.TeacherAssignment = TeacherAssignment
        self.override_settings = override_settings
        call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        self.session = "2026/2027"
        self.term = "Term 1"
        self.class_a = SchoolClass.objects.create(
            name="JSS 2", academic_year=self.session)
        self.class_b = SchoolClass.objects.create(
            name="JSS 3", academic_year=self.session)
        self.maths = Subject.objects.create(name="Mathematics")
        self.english = Subject.objects.create(name="English")
        self.ada = Student.objects.create(
            student_id="S1", full_name="Ada Synthetic",
            school_class=self.class_a)
        self.bola = Student.objects.create(
            student_id="S2", full_name="Bola Synthetic",
            school_class=self.class_a)
        self.chidi = Student.objects.create(
            student_id="S3", full_name="Chidi Synthetic",
            school_class=self.class_b)
        self.inactive = Student.objects.create(
            student_id="S4", full_name="Dara Synthetic",
            school_class=self.class_a, is_active=False)
        user_model = get_user_model()
        self.staff = user_model.objects.create_user(
            "staff", is_staff=True)
        self.teacher = user_model.objects.create_user(
            "teacher", is_staff=True)
        TeacherAssignment.objects.create(
            user=self.teacher, school_class=self.class_a)
        self.guardian = user_model.objects.create_user("guardian")
        profile = GuardianProfile.objects.create(user=self.guardian)
        profile.students.set([self.ada])
        self.client = Client()
        self.client.force_login(self.staff)

    # -- helpers -----------------------------------------------------

    def slot(self, school_class=None, subject=None, **kwargs):
        defaults = {
            "school_class": school_class or self.class_a,
            "subject": subject or self.maths,
            "term": self.term,
            "session": self.session,
            "exam_date": datetime.date(2027, 3, 15),
            "start_time": datetime.time(9, 0),
            "duration_minutes": 60,
            "venue": "Hall A",
            "invigilator": "Ms Synthetic",
        }
        defaults.update(kwargs)
        return self.ExamSlot.objects.create(**defaults)

    def post_slot(self, **overrides):
        data = {
            "action": "add",
            "class_id": str(self.class_a.pk),
            "subject_id": str(self.english.pk),
            "term": self.term,
            "session": self.session,
            "exam_date": "2027-03-15",
            "start_time": "09:30",
            "duration_minutes": "60",
            "venue": "Hall B",
            "invigilator": "Mr Synthetic",
        }
        data.update(overrides)
        return self.client.post("/eduassess/exam-timetable/", data)

    # -- exam timetable ----------------------------------------------

    def test_add_slot_without_clash_saves_and_audits(self):
        response = self.post_slot(start_time="11:00")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.ExamSlot.objects.count(), 1)
        self.assertTrue(self.AuditLog.objects.filter(
            action="exam_slot_created").exists())
        page = self.client.get(
            "/eduassess/exam-timetable/",
            {"term": self.term, "session": self.session,
             "class_id": self.class_a.pk})
        self.assertEqual(page.status_code, 200)
        self.assertIn("English".encode(), page.content)
        self.assertIn("12:00".encode(), page.content)

    def test_clash_blocks_save_until_explicit_confirm(self):
        self.slot()  # Mathematics 09:00-10:00, class A
        response = self.post_slot()  # English 09:30, same class
        self.assertEqual(response.status_code, 200)
        self.assertIn("Clash warnings".encode(), response.content)
        self.assertIn("confirm_clash".encode(), response.content)
        # Not saved silently; the blocked attempt is audited.
        self.assertEqual(self.ExamSlot.objects.count(), 1)
        self.assertTrue(self.AuditLog.objects.filter(
            action="exam_slot_clash_blocked").exists())
        confirmed = self.post_slot(confirm_clash="1")
        self.assertEqual(confirmed.status_code, 302)
        self.assertEqual(self.ExamSlot.objects.count(), 2)
        audit = self.AuditLog.objects.filter(
            action="exam_slot_created").latest("id")
        self.assertIn("explicit confirmation", audit.detail)

    def test_delete_slot(self):
        slot = self.slot()
        response = self.client.post(
            "/eduassess/exam-timetable/",
            {"action": "delete", "slot_id": str(slot.pk)})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.ExamSlot.objects.count(), 0)
        self.assertTrue(self.AuditLog.objects.filter(
            action="exam_slot_deleted").exists())

    def test_printable_timetable_html_and_pdf(self):
        self.slot()
        query = {
            "class_id": self.class_a.pk, "term": self.term,
            "session": self.session,
        }
        html = self.client.get(
            "/eduassess/exam-timetable/print/", query)
        self.assertEqual(html.status_code, 200)
        self.assertIn(b"Mathematics", html.content)
        pdf = self.client.get(
            "/eduassess/exam-timetable/print.pdf", query)
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_portal_timetable_own_child_only(self):
        self.slot()
        self.client.force_login(self.guardian)
        own = self.client.get(
            f"/eduassess/portal/students/{self.ada.pk}/timetable/")
        self.assertEqual(own.status_code, 200)
        self.assertIn("Mathematics".encode(), own.content)
        other = self.client.get(
            f"/eduassess/portal/students/{self.chidi.pk}/timetable/")
        self.assertEqual(other.status_code, 404)
        child_page = self.client.get(
            f"/eduassess/portal/students/{self.ada.pk}/")
        self.assertIn("Exam timetable".encode(), child_page.content)

    # -- ID cards ------------------------------------------------------

    def test_id_cards_html_pdf_active_only(self):
        from eduassess.id_cards import id_card_code

        html = self.client.get(
            "/eduassess/id-cards/print/",
            {"class_id": self.class_a.pk})
        self.assertEqual(html.status_code, 200)
        self.assertIn(b"Ada Synthetic", html.content)
        self.assertIn(b"Bola Synthetic", html.content)
        self.assertNotIn(b"Dara Synthetic", html.content)  # inactive
        self.assertNotIn(b"Chidi Synthetic", html.content)  # other class
        code = id_card_code("S1", str(self.class_a))
        self.assertIn(code.encode(), html.content)
        pdf = self.client.get(
            "/eduassess/id-cards/print.pdf",
            {"class_id": self.class_a.pk})
        self.assertEqual(pdf.status_code, 200)
        self.assertTrue(pdf.content.startswith(b"%PDF"))

    def test_teacher_scope_blocks_unassigned_class(self):
        self.slot(school_class=self.class_b)
        self.client.force_login(self.teacher)
        with self.override_settings(
                EDUASSESS_ENFORCE_TEACHER_SCOPE=True):
            for url, params in (
                ("/eduassess/exam-timetable/",
                 {"class_id": self.class_b.pk}),
                ("/eduassess/exam-timetable/print/",
                 {"class_id": self.class_b.pk}),
                ("/eduassess/id-cards/print/",
                 {"class_id": self.class_b.pk}),
                ("/eduassess/data-quality/",
                 {"class_id": self.class_b.pk}),
            ):
                response = self.client.get(url, params)
                self.assertEqual(response.status_code, 403, url)
            own = self.client.get(
                "/eduassess/id-cards/print/",
                {"class_id": self.class_a.pk})
            self.assertEqual(own.status_code, 200)

    # -- outbox dispatch ----------------------------------------------

    def outbox_row(self, **kwargs):
        defaults = {
            "student": self.ada,
            "channel": "email",
            "recipient": "guardian@example.invalid",
            "subject": "Synthetic report ready",
            "body": "Synthetic body.",
            "status": "pending",
            "term": self.term,
            "session": self.session,
        }
        defaults.update(kwargs)
        return self.NotificationOutbox.objects.create(**defaults)

    def test_dispatch_dry_run_sends_nothing(self):
        from django.core import mail
        from django.core.management import call_command

        row = self.outbox_row()
        mail.outbox = []
        out = io.StringIO()
        with self.override_settings(
                EMAIL_BACKEND=(
                    "django.core.mail.backends.locmem.EmailBackend")):
            call_command("dispatch_outbox", stdout=out)
            self.assertEqual(len(mail.outbox), 0)
        self.assertIn("dry-run", out.getvalue())
        row.refresh_from_db()
        self.assertEqual(row.status, "pending")
        self.assertIsNone(row.sent_at)

    def test_dispatch_send_marks_sent_and_skips_other_rows(self):
        from django.core import mail
        from django.core.management import call_command

        row = self.outbox_row()
        announcement = self.outbox_row(
            channel="announcement", status="recorded",
            recipient="", subject="Synthetic announcement")
        not_configured = self.outbox_row(status="not_configured")
        sms = self.outbox_row(channel="sms")
        mail.outbox = []
        with self.override_settings(
                EMAIL_BACKEND=(
                    "django.core.mail.backends.locmem.EmailBackend"),
                DEFAULT_FROM_EMAIL="school@example.invalid"):
            call_command("dispatch_outbox", "--send", stdout=io.StringIO())
            self.assertEqual(len(mail.outbox), 1)
            self.assertEqual(
                mail.outbox[0].to, ["guardian@example.invalid"])
            self.assertEqual(
                mail.outbox[0].from_email, "school@example.invalid")
        row.refresh_from_db()
        self.assertEqual(row.status, "sent")
        self.assertIsNotNone(row.sent_at)
        for untouched in (announcement, not_configured, sms):
            untouched.refresh_from_db()
            self.assertNotEqual(untouched.status, "sent")
            self.assertIsNone(untouched.sent_at)
        announcement.refresh_from_db()
        self.assertEqual(announcement.status, "recorded")
        self.assertEqual(announcement.retry_count, 0)

    def test_dispatch_failure_keeps_pending_and_counts_retry(self):
        from django.core.management import call_command

        row = self.outbox_row()
        backend = f"{__name__}.FailingEmailBackend"
        with self.override_settings(EMAIL_BACKEND=backend):
            call_command("dispatch_outbox", "--send", stdout=io.StringIO())
        row.refresh_from_db()
        self.assertEqual(row.status, "pending")
        self.assertIsNone(row.sent_at)
        self.assertEqual(row.retry_count, 1)
        self.assertIn("synthetic backend failure", row.last_error)
        self.assertLessEqual(len(row.last_error), 500)

    def test_dispatch_bad_backend_path_records_failure_not_crash(self):
        from django.core.management import call_command

        row = self.outbox_row()
        with self.override_settings(
                EMAIL_BACKEND="nonexistent.backend.EmailBackend"):
            call_command("dispatch_outbox", "--send", stdout=io.StringIO())
        row.refresh_from_db()
        self.assertEqual(row.status, "pending")
        self.assertEqual(row.retry_count, 1)
        self.assertTrue(row.last_error)

    # -- data quality ---------------------------------------------------

    def build_quality_fixture(self):
        from django.utils import timezone

        # A second active "Ada Synthetic" in class A (duplicate name).
        Student = self.Student
        Student.objects.create(
            student_id="S9", full_name="Ada Synthetic",
            school_class=self.class_a)
        self.Score.objects.create(
            student=self.ada, subject=self.maths, term=self.term,
            session=self.session, ca_score=20, exam_score=30)
        now = timezone.now()
        for days in (1, 10, 40):
            comment = self.CommentApproval.objects.create(
                student=self.ada, term=self.term, session=self.session,
                suggestion_text="Synthetic suggestion.",
                status="pending")
            self.CommentApproval.objects.filter(pk=comment.pk).update(
                created_at=now - datetime.timedelta(days=days))
        self.AttendanceRecord.objects.create(
            student=self.ada, date=datetime.date(2027, 1, 12),
            term=self.term, session=self.session, status="present")
        self.Attendance.objects.create(
            student=self.ada, term=self.term, session=self.session,
            days_present=10, days_absent=1, total_days=11)
        # Orphan: registration for the inactive student.
        self.StudentSubjectRegistration.objects.create(
            student=self.inactive, subject=self.maths,
            term=self.term, session=self.session)
        self.GuardianAccessLink.objects.create(
            student=self.ada, term=self.term, session=self.session,
            token_hash="a" * 64,
            expires_at=now - datetime.timedelta(days=1))
        self.GuardianAccessLink.objects.create(
            student=self.ada, term=self.term, session=self.session,
            token_hash="b" * 64,
            expires_at=now + datetime.timedelta(days=7),
            revoked_at=now)

    def test_data_quality_counts_and_denominators(self):
        from eduassess_django.exam_tools import data_quality_rows

        self.build_quality_fixture()
        rows = data_quality_rows(self.term, session=self.session)

        def find(check, detail_part=""):
            matches = [
                row for row in rows
                if row["check"] == check
                and detail_part in row["detail"]
            ]
            self.assertEqual(len(matches), 1, (check, detail_part))
            return matches[0]

        # 4 active students (Ada, Bola, Chidi, Ada-2); only Ada has a
        # Mathematics score; nobody has English.
        maths = find("Students missing scores", "Mathematics")
        self.assertEqual(
            (maths["count"], maths["denominator"], maths["percent"]),
            (3, 4, 75.0))
        english = find("Students missing scores", "English")
        self.assertEqual(
            (english["count"], english["denominator"]), (4, 4))
        for bucket in ("0-7 days", "8-30 days", ">30 days"):
            row = find("Unapproved (pending) comments by age", bucket)
            self.assertEqual(
                (row["count"], row["denominator"]), (1, 3))
        duplicates = find("Duplicate student names within a class")
        self.assertEqual(
            (duplicates["count"], duplicates["denominator"]), (2, 4))
        duplicate_ids = find("Duplicate student IDs")
        self.assertEqual(
            (duplicate_ids["count"], duplicate_ids["denominator"]),
            (0, 4))
        gaps = find("Attendance register gaps")
        # Class A has register records; 3 active students there, 2 gaps.
        self.assertEqual((gaps["count"], gaps["denominator"]), (2, 3))
        summary = find("Attendance summary missing")
        self.assertEqual(
            (summary["count"], summary["denominator"]), (3, 4))
        orphans = find("Orphan subject registrations")
        self.assertEqual(
            (orphans["count"], orphans["denominator"]), (1, 1))
        expired = find("Stale guardian links (expired)")
        self.assertEqual(
            (expired["count"], expired["denominator"]), (1, 2))
        revoked = find("Stale guardian links (revoked)")
        self.assertEqual(
            (revoked["count"], revoked["denominator"]), (1, 2))
        for row in rows:
            self.assertTrue(row["fix_url"], row)

    def test_data_quality_page_and_csv(self):
        self.build_quality_fixture()
        params = {"term": self.term, "session": self.session}
        page = self.client.get("/eduassess/data-quality/", params)
        self.assertEqual(page.status_code, 200)
        self.assertIn("Students missing scores".encode(), page.content)
        self.assertIn("75.0%".encode(), page.content)
        csv_response = self.client.get(
            "/eduassess/data-quality.csv", params)
        self.assertEqual(csv_response.status_code, 200)
        text = csv_response.content.decode("utf-8")
        self.assertIn(
            "check,detail,count,denominator,percent,fix,fix_url", text)
        self.assertIn("Students missing scores", text)

    def test_data_quality_csv_escapes_formula_cells(self):
        from eduassess_django.exam_tools import data_quality_csv_text

        text = data_quality_csv_text([{
            "check": "=Synthetic", "detail": "@cmd", "count": 1,
            "denominator": 2, "percent": 50.0,
            "fix_label": "Fix", "fix_url": "/eduassess/",
        }])
        self.assertIn("'=Synthetic", text)
        self.assertIn("'@cmd", text)

    def test_backup_round_trips_exam_slots_and_old_backup_restores(self):
        self.slot()
        backup = self.services.export_backup()
        self.assertEqual(len(backup["data"]["exam_slots"]), 1)
        self.ExamSlot.objects.all().delete()
        report = self.services.import_backup(backup, dry_run=False)
        self.assertEqual(report["errors"], [])
        self.assertEqual(self.ExamSlot.objects.count(), 1)
        # Idempotent: restoring again creates no duplicate.
        self.services.import_backup(backup, dry_run=False)
        self.assertEqual(self.ExamSlot.objects.count(), 1)
        # An old backup without the section still restores.
        del backup["data"]["exam_slots"]
        report = self.services.import_backup(backup, dry_run=True)
        self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main()
