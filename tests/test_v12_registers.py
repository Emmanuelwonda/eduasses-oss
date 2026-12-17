"""v1.2 Django layer: daily attendance register + subject registration.

Source-level assertions run everywhere (the pattern of
``test_v11_django``). Live tests run when Django is installed: they
bootstrap throwaway in-memory settings and drive the real
services/views with synthetic data only. The live urlconf uses the
real ``eduassess_django.urls`` when it imports, falling back to a
self-contained stub (real register views + dummy routes for the
base-template nav names) so this file does not depend on the rest
of the v1.2 URL wiring landing first; source tests assert the real
``urls.py`` names separately. No AI provider is involved at all.
"""
import datetime
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class SourceWiringTests(unittest.TestCase):
    def test_registers_module_surface(self):
        source = read("registers.py")
        for name in (
            "def save_attendance_register", "def register_rows",
            "def attendance_csv_text", "def register_class_subjects",
            "def set_student_electives",
            "def remove_student_registration",
            "derived_attendance_summary", "registered_subject_ids",
            "def attendance_register", "def attendance_csv",
            "def subject_registration", "def api_subject_registrations",
            "staff_required", "api_auth_required",
        ):
            self.assertIn(name, source)

    def test_services_wiring(self):
        services = read("services.py")
        self.assertIn("def registered_subject_ids", services)
        self.assertIn("def derived_attendance_summary", services)
        self.assertIn('"subject_registrations"', services)  # prefetch
        self.assertIn("def _registration_warnings", services)
        self.assertIn('report["warnings"]', services)
        self.assertIn("explicit", services.lower())

    def test_templates_extend_base_with_csrf_and_labels(self):
        for template in ("attendance_register.html",
                         "subject_registration.html"):
            source = read("templates", "eduassess_django", template)
            self.assertIn(
                '{% extends "eduassess_django/base.html" %}', source)
            self.assertIn("{% csrf_token %}", source)
            self.assertIn("<label", source)

    def test_urls_and_migration_names(self):
        urls = read("urls.py")
        for name in ("attendance_register", "attendance_csv",
                     "subject_registration", "api_subject_registrations"):
            self.assertIn(name, urls)
        migration = read(
            "migrations", "0010_v12_register_registration_promotion.py")
        self.assertIn("AttendanceRecord", migration)
        self.assertIn("StudentSubjectRegistration", migration)
        self.assertIn("0009_teacher_assignment", migration)


_PREVIOUS_ROOT_URLCONF = None


def _bootstrap_django():
    """Configure throwaway Django settings; return False to skip.

    Mirrors ``test_v11_django``: configure fully when nothing is
    configured, adapt known throwaway test settings in place, and
    skip rather than touch a host project's database. The urlconf
    is this file's stub module; the previous ROOT_URLCONF is
    restored in ``tearDownClass`` so later test files see theirs.
    """
    global _PREVIOUS_ROOT_URLCONF
    try:
        import django
        from django.conf import settings
    except ImportError:
        return False
    import sys
    import types

    urlconf = sys.modules.setdefault(
        "eduassess_v12_registers_test_urls",
        types.ModuleType("eduassess_v12_registers_test_urls"))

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
            SECRET_KEY="v12-registers-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v12_registers_test_urls",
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
        settings.ROOT_URLCONF = "eduassess_v12_registers_test_urls"
        # test_v10_compat/v11 throwaway settings omit the sessions
        # app; signed-cookie sessions (set below) need no table, so
        # adapt rather than skip (mirrors test_v11_django).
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
        from django.http import HttpResponse
        from django.urls import clear_url_caches, include, path

        try:
            # Prefer the real wiring (also keeps ROOT_URLCONF usable
            # for other test files run after this one in a process).
            import eduassess_django.urls  # noqa: F401
        except Exception:
            pass
        else:
            urlconf.urlpatterns = [
                path("eduassess/", include("eduassess_django.urls"))
            ]
            clear_url_caches()
            from django.core.management import call_command

            call_command("migrate", run_syncdb=True, verbosity=0)
            return True

        from eduassess_django import registers

        def stub(request, *args, **kwargs):
            return HttpResponse("stub")

        # Dummy routes for every name base.html reverses, plus the
        # real register views under their production names.
        patterns = [
            path("attendance-register/",
                 registers.attendance_register,
                 name="attendance_register"),
            path("attendance-register.csv",
                 registers.attendance_csv, name="attendance_csv"),
            path("subject-registration/",
                 registers.subject_registration,
                 name="subject_registration"),
            path("api/subject-registrations/",
                 registers.api_subject_registrations,
                 name="api_subject_registrations"),
        ]
        for name in ("dashboard", "results", "broadsheet", "analytics",
                     "score_grid", "bulk_generate", "verify_report",
                     "promotion_batch", "term_rollover",
                     "csv_import", "audit_log", "backup",
                     "school_settings", "outbox", "api_keys"):
            patterns.append(path(f"stub/{name}/", stub, name=name))
        urlconf.urlpatterns = [
            path("eduassess/", include((patterns, "eduassess"),
                                        namespace="eduassess"))
        ]
        from django.urls import clear_url_caches

        clear_url_caches()
    from django.core.management import call_command

    call_command("migrate", run_syncdb=True, verbosity=0)
    return True


class LiveV12RegisterTests(unittest.TestCase):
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

        from eduassess_django import registers, services
        from eduassess_django.models import (
            Attendance, AttendanceRecord, AuditLog, SchoolClass, Score,
            Student, StudentSubjectRegistration, Subject,
            TeacherAssignment,
        )

        self.registers = registers
        self.services = services
        self.override_settings = override_settings
        self.Attendance = Attendance
        self.AttendanceRecord = AttendanceRecord
        self.AuditLog = AuditLog
        self.Registration = StudentSubjectRegistration
        call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        self.term, self.session = "Term 1", "2026/2027"
        self.day = datetime.date(2026, 9, 7)
        self.class_a = SchoolClass.objects.create(
            name="JSS 1", academic_year=self.session)
        self.class_b = SchoolClass.objects.create(
            name="JSS 2", academic_year=self.session)
        self.maths = Subject.objects.create(name="Mathematics")
        self.english = Subject.objects.create(name="English")
        self.biology = Subject.objects.create(name="Biology")

        def student(sid, name, school_class, active=True, scores=True):
            row = Student.objects.create(
                student_id=sid, full_name=name,
                school_class=school_class, is_active=active)
            if scores:
                # Maths total 80, English total 70 (CA+exam raw).
                for subject, ca, exam in (
                        (self.maths, 32, 48), (self.english, 28, 42)):
                    Score.objects.create(
                        student=row, subject=subject, term=self.term,
                        session=self.session, ca_score=ca, exam_score=exam)
            return row

        self.s1 = student("S1", "Ada Synthetic", self.class_a)
        self.s2 = student("S2", "Bola Synthetic", self.class_a)
        self.s3 = student("S3", "Chidi Synthetic", self.class_b)
        self.s4 = student(
            "S4", "Dara Synthetic", self.class_a, active=False)

        user_model = get_user_model()
        self.teacher = user_model.objects.create_user(
            "teacher", password="pw", is_staff=True)
        self.admin = user_model.objects.create_superuser(
            "admin", password="pw")
        TeacherAssignment.objects.create(
            user=self.teacher, school_class=self.class_a)
        self.client = Client()
        self.period = {"term": self.term, "session": self.session}

    # -- helpers ------------------------------------------------------
    def url(self, name, **kwargs):
        from django.urls import reverse

        return reverse(f"eduassess:{name}", kwargs=kwargs or None)

    def scope_on(self):
        return self.override_settings(EDUASSESS_ENFORCE_TEACHER_SCOPE=True)

    def save_register(self, statuses=None, school_class=None, day=None,
                      actor=None):
        return self.registers.save_attendance_register(
            school_class or self.class_a, day or self.day,
            self.term, self.session, statuses or {},
            actor=actor if actor is not None else self.teacher)

    # -- daily register -------------------------------------------------
    def test_save_defaults_present_updates_and_audits(self):
        report = self.save_register({self.s1.pk: "absent"})
        self.assertEqual(report["saved"], 2)  # inactive s4 excluded
        self.assertEqual(report["created"], 2)
        self.assertEqual(report["updated"], 0)
        self.assertEqual(report["counts"], {
            "present": 1, "absent": 1, "late": 0, "excused": 0})
        records = {
            r.student_id: r for r in self.AttendanceRecord.objects.all()
        }
        self.assertEqual(records[self.s1.pk].status, "absent")
        self.assertEqual(records[self.s2.pk].status, "present")
        self.assertNotIn(self.s4.pk, records)
        self.assertEqual(records[self.s1.pk].marked_by, self.teacher)
        audit = self.AuditLog.objects.get(
            action="attendance_register_saved")
        self.assertIn("absent 1", audit.detail)

        # Re-saving the same date updates in place, never duplicates.
        report = self.save_register(
            {self.s1.pk: "late", str(self.s2.pk): "excused"})
        self.assertEqual((report["created"], report["updated"]), (0, 2))
        self.assertEqual(self.AttendanceRecord.objects.count(), 2)
        self.assertEqual(
            self.AttendanceRecord.objects.get(student=self.s1).status,
            "late")

        # student_id-string keys work too; forged ids save nothing.
        report = self.save_register({"S2": "absent", 999999: "absent"})
        self.assertEqual(report["counts"]["absent"], 1)
        self.assertEqual(
            self.AttendanceRecord.objects.get(student=self.s2).status,
            "absent")

    def test_save_rejects_invalid_status_and_date_atomically(self):
        with self.assertRaises(ValueError):
            self.save_register({self.s1.pk: "sleeping"})
        with self.assertRaises(ValueError):
            self.registers.save_attendance_register(
                self.class_a, "07/09/2026", self.term, self.session, {})
        self.assertFalse(self.AttendanceRecord.objects.exists())
        self.assertFalse(self.AuditLog.objects.exists())

    def test_register_rows_default_and_marked(self):
        rows = self.registers.register_rows(
            self.class_a, self.day, self.term, self.session)
        self.assertEqual([r["student_id"] for r in rows], ["S1", "S2"])
        self.assertTrue(all(
            r["status"] == "present" and not r["marked"] for r in rows))
        self.save_register({self.s1.pk: "absent"})
        rows = self.registers.register_rows(
            self.class_a, self.day, self.term, self.session)
        by_id = {r["student_id"]: r for r in rows}
        self.assertEqual(by_id["S1"]["status"], "absent")
        self.assertTrue(by_id["S1"]["marked"])
        self.assertTrue(by_id["S2"]["marked"])  # default was stored

    def test_register_scope_enforced(self):
        with self.scope_on():
            with self.assertRaises(PermissionError):
                self.save_register(school_class=self.class_b)
            self.assertFalse(self.AttendanceRecord.objects.exists())
            # Assigned class and exempt superuser both pass.
            self.save_register()
            self.save_register(
                school_class=self.class_b, actor=self.admin)
        # Enforcement off: the same teacher may mark any class.
        self.save_register(school_class=self.class_b)

    # -- derived summary + precedence -----------------------------------
    def test_derived_summary_counts_late_and_excused(self):
        self.assertIsNone(self.registers.derived_attendance_summary(
            self.s1, self.term, self.session))
        for offset, status in enumerate(
                ("present", "late", "absent", "excused", "present")):
            self.save_register(
                {self.s1.pk: status},
                day=self.day + datetime.timedelta(days=offset))
        summary = self.registers.derived_attendance_summary(
            self.s1, self.term, self.session)
        # present+late = 3 present, 1 absent, excused in total only.
        self.assertEqual(summary.days_present, 3)
        self.assertEqual(summary.days_absent, 1)
        self.assertEqual(summary.total_days, 5)
        self.assertEqual(summary.percentage, 60.0)
        # Another period derives nothing.
        self.assertIsNone(self.registers.derived_attendance_summary(
            self.s1, "Term 2", self.session))

    def test_report_extras_explicit_summary_wins_over_derived(self):
        self.save_register({self.s1.pk: "absent"})
        extras = self.services.report_extras(
            self.s1, self.term, self.session)
        self.assertEqual(extras.attendance.days_present, 0)
        self.assertEqual(extras.attendance.days_absent, 1)
        self.assertEqual(extras.attendance.total_days, 1)
        self.Attendance.objects.create(
            student=self.s1, term=self.term, session=self.session,
            days_present=48, days_absent=2, total_days=50)
        extras = self.services.report_extras(
            self.s1, self.term, self.session)
        self.assertEqual(extras.attendance.days_present, 48)
        self.assertEqual(extras.attendance.total_days, 50)
        # A student with neither source has no attendance at all.
        extras = self.services.report_extras(
            self.s3, self.term, self.session)
        self.assertIsNone(extras.attendance)

    def test_attendance_csv_escapes_formula_cells(self):
        from eduassess_django.models import Student

        tricky = Student.objects.create(
            student_id="=S9", full_name="=SUM(A1:A2) Synthetic",
            school_class=self.class_a)
        self.save_register({tricky.pk: "late", self.s1.pk: "present"})
        text = self.registers.attendance_csv_text(
            self.class_a, self.term, self.session)
        lines = text.strip().splitlines()
        self.assertEqual(lines[0], "date,student_id,name,status")
        self.assertIn("'=S9", text)
        self.assertIn("'=SUM(A1:A2) Synthetic", text)
        self.assertIn("2026-09-07,S1,Ada Synthetic,present", text)
        # Other periods export header only.
        other = self.registers.attendance_csv_text(
            self.class_a, "Term 2", self.session)
        self.assertEqual(len(other.strip().splitlines()), 1)

    # -- subject registration -------------------------------------------
    def test_bulk_registration_idempotent_and_audited(self):
        report = self.registers.register_class_subjects(
            self.class_a, [self.maths.pk, self.english.pk],
            self.term, self.session, actor=self.teacher)
        self.assertEqual(report["students"], 2)  # inactive excluded
        self.assertEqual((report["created"], report["existing"]), (4, 0))
        report = self.registers.register_class_subjects(
            self.class_a, [self.maths.pk, self.english.pk],
            self.term, self.session, actor=self.teacher)
        self.assertEqual((report["created"], report["existing"]), (0, 4))
        self.assertEqual(self.Registration.objects.count(), 4)
        self.assertTrue(self.AuditLog.objects.filter(
            action="subject_registration_class").exists())
        self.assertEqual(
            self.registers.registered_subject_ids(
                self.s1, self.term, self.session),
            {self.maths.pk, self.english.pk})
        self.assertIsNone(self.registers.registered_subject_ids(
            self.s3, self.term, self.session))

    def test_registration_rejects_unknown_subject_atomically(self):
        with self.assertRaises(ValueError):
            self.registers.register_class_subjects(
                self.class_a, [self.maths.pk, 999999],
                self.term, self.session, actor=self.teacher)
        with self.assertRaises(ValueError):
            self.registers.set_student_electives(
                self.s1, [], self.term, self.session)
        self.assertFalse(self.Registration.objects.exists())

    def test_electives_additive_and_explicit_remove(self):
        self.registers.register_class_subjects(
            self.class_a, [self.maths.pk], self.term, self.session,
            actor=self.teacher)
        report = self.registers.set_student_electives(
            self.s1, [self.biology.pk, self.maths.pk],
            self.term, self.session, actor=self.teacher)
        self.assertEqual((report["created"], report["existing"]), (1, 1))
        elective = self.Registration.objects.get(
            student=self.s1, subject=self.biology)
        self.assertTrue(elective.is_elective)
        # Class-wide row keeps its flag when re-added as an elective.
        self.assertFalse(self.Registration.objects.get(
            student=self.s1, subject=self.maths).is_elective)

        report = self.registers.remove_student_registration(
            self.s1, self.biology, self.term, self.session,
            actor=self.teacher)
        self.assertTrue(report["removed"])
        self.assertTrue(self.AuditLog.objects.filter(
            action="subject_registration_removed").exists())
        report = self.registers.remove_student_registration(
            self.s1, self.biology, self.term, self.session,
            actor=self.teacher)
        self.assertFalse(report["removed"])

    def test_registration_scope_enforced(self):
        with self.scope_on():
            with self.assertRaises(PermissionError):
                self.registers.register_class_subjects(
                    self.class_b, [self.maths.pk], self.term,
                    self.session, actor=self.teacher)
            with self.assertRaises(PermissionError):
                self.registers.set_student_electives(
                    self.s3, [self.maths.pk], self.term, self.session,
                    actor=self.teacher)
            self.assertFalse(self.Registration.objects.exists())

    # -- results filtering ----------------------------------------------
    def test_results_filter_to_registered_subjects_legacy_otherwise(self):
        # Legacy: no registrations, both subjects count everywhere.
        core = self.services.student_to_core(
            self.s1, self.term, self.session)
        self.assertEqual(
            [s.subject for s in core.scores],
            ["English", "Mathematics"])
        ranked = {
            r.student_id: r for r in self.services.ranked_results(
                self.term, school_class_id=self.class_a.pk,
                session=self.session)
        }
        self.assertEqual(ranked["S1"].average, 75.0)

        # Register s1 for Maths only: English stops counting for s1
        # (score row kept), s2 is untouched.
        self.registers.set_student_electives(
            self.s1, [self.maths.pk], self.term, self.session,
            actor=self.teacher)
        core = self.services.student_to_core(
            self.s1, self.term, self.session)
        self.assertEqual([s.subject for s in core.scores], ["Mathematics"])
        ranked = {
            r.student_id: r for r in self.services.ranked_results(
                self.term, school_class_id=self.class_a.pk,
                session=self.session)
        }
        self.assertEqual(ranked["S1"].average, 80.0)
        self.assertEqual(ranked["S2"].average, 75.0)
        sheet = self.services.get_broadsheet(list(ranked.values()))
        rows = {row["student_id"]: row for row in sheet["rows"]}
        self.assertEqual(rows["S1"]["scores"], {"Mathematics": 80.0})
        self.assertEqual(
            set(rows["S2"]["scores"]), {"Mathematics", "English"})
        from eduassess_django.models import Score

        self.assertTrue(Score.objects.filter(
            student=self.s1, subject=self.english).exists())

        # Removing the last registration restores legacy behaviour.
        self.registers.remove_student_registration(
            self.s1, self.maths, self.term, self.session,
            actor=self.teacher)
        core = self.services.student_to_core(
            self.s1, self.term, self.session)
        self.assertEqual(len(core.scores), 2)

    # -- import dry-run warnings ------------------------------------------
    def test_dry_run_csv_warns_unregistered_without_invalidating(self):
        self.registers.set_student_electives(
            self.s1, [self.maths.pk], self.term, self.session,
            actor=self.teacher)
        text = (
            "student_id,name,class_name,subject,ca_score,exam_score,"
            "term,session\n"
            f"S1,Ada Synthetic,JSS 1,Mathematics,30,50,"
            f"{self.term},{self.session}\n"
            f"S1,Ada Synthetic,JSS 1,English,30,50,"
            f"{self.term},{self.session}\n"
            # s2 has no registrations: legacy, no warning.
            f"S2,Bola Synthetic,JSS 1,English,30,50,"
            f"{self.term},{self.session}\n"
        )
        report = self.services.dry_run_csv(text)
        self.assertTrue(report["valid"])
        self.assertEqual(report["errors"], [])
        self.assertEqual(len(report["warnings"]), 1)
        warning = report["warnings"][0]
        self.assertEqual(warning["student_id"], "S1")
        self.assertEqual(warning["subject"], "English")
        self.assertEqual(warning["term"], self.term)
        self.assertIn("not registered", warning["message"])
        # Fallback term/session apply to rows without their own.
        bare = (
            "student_id,name,subject,ca_score,exam_score\n"
            "S1,Ada Synthetic,English,30,50\n"
        )
        report = self.services.dry_run_csv(
            bare, term=self.term, session=self.session)
        self.assertTrue(report["valid"])
        self.assertEqual(len(report["warnings"]), 1)
        # No registrations anywhere relevant: warnings present but empty.
        report = self.services.dry_run_csv(
            "student_id,name,subject,ca_score,exam_score\n"
            "S2,Bola Synthetic,English,30,50\n",
            term=self.term, session=self.session)
        self.assertEqual(report["warnings"], [])

    def test_dry_run_xlsx_warns_unregistered_without_invalidating(self):
        from eduassess.xlsx_io import write_xlsx

        self.registers.set_student_electives(
            self.s1, [self.maths.pk], self.term, self.session,
            actor=self.teacher)
        data = write_xlsx([
            ["student_id", "name", "class_name", "subject",
             "ca_score", "exam_score", "ca_max", "exam_max",
             "term", "session"],
            ["S1", "Ada Synthetic", "JSS 1", "English",
             30, 50, 40, 60, self.term, self.session],
        ])
        report = self.services.dry_run_xlsx(data)
        self.assertTrue(report["valid"])
        self.assertEqual(len(report["warnings"]), 1)
        self.assertEqual(report["warnings"][0]["subject"], "English")

    # -- views ------------------------------------------------------------
    def test_attendance_register_view_get_post_and_csv(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.url("attendance_register"), {
            **self.period, "class_id": self.class_a.pk,
            "date": self.day.isoformat()})
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Ada Synthetic", response.content)
        self.assertIn(b"csrfmiddlewaretoken", response.content)

        response = self.client.post(self.url("attendance_register"), {
            **self.period, "class_id": self.class_a.pk,
            "date": self.day.isoformat(),
            f"status_{self.s1.pk}": "absent",
            f"status_{self.s2.pk}": "late",
        })
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Saved register", response.content)
        self.assertEqual(
            self.AttendanceRecord.objects.get(student=self.s1).status,
            "absent")

        response = self.client.get(self.url("attendance_csv"), {
            **self.period, "class_id": self.class_a.pk})
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])
        self.assertIn(b"date,student_id,name,status", response.content)
        self.assertIn(b"S1,Ada Synthetic,absent", response.content)
        # Missing class_id is a plain 400, not a crash.
        response = self.client.get(self.url("attendance_csv"), self.period)
        self.assertEqual(response.status_code, 400)

    def test_subject_registration_view_actions(self):
        self.client.force_login(self.teacher)
        response = self.client.get(self.url("subject_registration"), {
            **self.period, "class_id": self.class_a.pk,
            "student_pk": self.s1.pk})
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Register a whole class", response.content)

        response = self.client.post(self.url("subject_registration"), {
            **self.period, "action": "class_bulk",
            "class_id": self.class_a.pk,
            "subject_ids": [self.maths.pk, self.english.pk],
        })
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.Registration.objects.count(), 4)

        response = self.client.post(self.url("subject_registration"), {
            **self.period, "action": "student_electives",
            "class_id": self.class_a.pk, "student_pk": self.s1.pk,
            "subject_ids": [self.biology.pk],
        })
        self.assertEqual(response.status_code, 200)
        self.assertTrue(self.Registration.objects.filter(
            student=self.s1, subject=self.biology,
            is_elective=True).exists())

        response = self.client.post(self.url("subject_registration"), {
            **self.period, "action": "remove",
            "class_id": self.class_a.pk, "student_pk": self.s1.pk,
            "subject_id": self.biology.pk,
        })
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.Registration.objects.filter(
            student=self.s1, subject=self.biology).exists())

    def test_views_require_staff_and_enforce_scope(self):
        # Anonymous: login redirect, nothing saved.
        response = self.client.get(self.url("attendance_register"))
        self.assertEqual(response.status_code, 302)
        response = self.client.get(self.url("subject_registration"))
        self.assertEqual(response.status_code, 302)

        self.client.force_login(self.teacher)
        with self.scope_on():
            for name, params in (
                ("attendance_register",
                 {"class_id": self.class_b.pk}),
                ("attendance_csv", {"class_id": self.class_b.pk}),
                ("subject_registration",
                 {"class_id": self.class_b.pk}),
            ):
                response = self.client.get(
                    self.url(name), {**self.period, **params})
                self.assertEqual(response.status_code, 403, name)
            response = self.client.post(
                self.url("attendance_register"), {
                    **self.period, "class_id": self.class_b.pk,
                    "date": self.day.isoformat(),
                    f"status_{self.s3.pk}": "absent"})
            self.assertEqual(response.status_code, 403)
            self.assertFalse(self.AttendanceRecord.objects.exists())
            response = self.client.post(
                self.url("subject_registration"), {
                    **self.period, "action": "class_bulk",
                    "class_id": self.class_b.pk,
                    "subject_ids": [self.maths.pk]})
            self.assertEqual(response.status_code, 403)
            self.assertFalse(self.Registration.objects.exists())

    def test_api_subject_registrations_get_post_and_key_rules(self):
        self.registers.register_class_subjects(
            self.class_a, [self.maths.pk], self.term, self.session,
            actor=self.teacher)
        # Anonymous API access is a 403 JSON, never a redirect.
        response = self.client.get(
            self.url("api_subject_registrations"), self.period)
        self.assertEqual(response.status_code, 403)

        _row, raw_key = self.services.create_api_key("reader", "read")
        response = self.client.get(
            self.url("api_subject_registrations"),
            {**self.period, "class_id": self.class_a.pk},
            HTTP_X_API_KEY=raw_key)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(payload["count"], 2)
        self.assertEqual(
            {row["subject"] for row in payload["registrations"]},
            {"Mathematics"})
        # A read key cannot write registrations.
        response = self.client.post(
            self.url("api_subject_registrations"),
            data={"class_id": self.class_a.pk,
                  "subject_ids": [self.english.pk], **self.period},
            content_type="application/json", HTTP_X_API_KEY=raw_key)
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.Registration.objects.filter(
            subject=self.english).exists())

        # Staff session POST bulk-assigns (JSON list), idempotently.
        self.client.force_login(self.teacher)
        for expected_created in (2, 0):
            response = self.client.post(
                self.url("api_subject_registrations"),
                data={"class_id": self.class_a.pk,
                      "subject_ids": [self.english.pk], **self.period},
                content_type="application/json")
            self.assertEqual(response.status_code, 201)
            self.assertEqual(
                response.json()["created"], expected_created)
        # Per-student electives via student_pk; bad input is 400.
        response = self.client.post(
            self.url("api_subject_registrations"),
            data={"student_pk": self.s1.pk,
                  "subject_ids": str(self.biology.pk), **self.period},
            content_type="application/json")
        self.assertEqual(response.status_code, 201)
        self.assertTrue(self.Registration.objects.filter(
            student=self.s1, subject=self.biology,
            is_elective=True).exists())
        response = self.client.post(
            self.url("api_subject_registrations"),
            data={"subject_ids": [self.maths.pk], **self.period},
            content_type="application/json")
        self.assertEqual(response.status_code, 400)

        # Scope: staff session cannot list/post an unassigned class.
        with self.scope_on():
            response = self.client.get(
                self.url("api_subject_registrations"),
                {**self.period, "class_id": self.class_b.pk})
            self.assertEqual(response.status_code, 403)
            response = self.client.post(
                self.url("api_subject_registrations"),
                data={"class_id": self.class_b.pk,
                      "subject_ids": [self.maths.pk], **self.period},
                content_type="application/json")
            self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
