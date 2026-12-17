"""v1.5 Django layer: CA components, GPA, interventions, class lists.

Source-level assertions run everywhere (the pattern of
``test_v14_django``). Live tests run when Django is installed: they
bootstrap throwaway in-memory settings, use the real
``eduassess_django.urls``, and drive the real views/services with
synthetic data only. Totals use the default maximums/weights, where
total = CA + exam, so the hand-computed figures stay readable.
"""
import datetime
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
            "class AssessmentComponent", "class ComponentScore",
            "credit_units", "gpa_scale", "intervention_rules",
        ):
            self.assertIn(name, models)
        migration = read(
            "migrations", "0013_v15_components_gpa.py"
        )
        for name in (
            "AssessmentComponent", "ComponentScore",
            "0012_v14_guardian_release_announcements",
        ):
            self.assertIn(name, migration)

    def test_urls_admin_nav_templates(self):
        urls = read("urls.py")
        for name in (
            "interventions", "interventions_csv", "gpa_summary",
            "gpa_summary_csv", "class_lists", "class_list_print",
            "class_list_pdf", "api_interventions", "api_gpa_summary",
            "class_tools",
        ):
            self.assertIn(name, urls)
        admin = read("admin.py")
        for name in (
            "AssessmentComponentAdmin", "ComponentScoreAdmin",
        ):
            self.assertIn(name, admin)
        imports = admin.split(")", 1)[0]
        for name in ("AssessmentComponent", "ComponentScore"):
            self.assertIn(name, imports)
        base = read("templates", "eduassess_django", "base.html")
        for name in ("interventions", "gpa_summary", "class_lists"):
            self.assertIn(f"eduassess:{name}", base)
        for template in (
            "interventions.html", "gpa_summary.html",
            "class_lists.html",
        ):
            source = read("templates", "eduassess_django", template)
            self.assertIn(
                '{% extends "eduassess_django/base.html" %}', source
            )
            self.assertIn("<label", source)

    def test_services_backup_sections(self):
        services = read("services.py")
        for name in (
            '"assessment_components"', '"component_scores"',
            "def configured_components", "def component_subject_map",
            "def class_gpa_summary_data",
            "def intervention_list_data", "ca_source",
        ):
            self.assertIn(name, services)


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
        "eduassess_v15_test_urls",
        types.ModuleType("eduassess_v15_test_urls"))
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
            SECRET_KEY="v15-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v15_test_urls",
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
        settings.ROOT_URLCONF = "eduassess_v15_test_urls"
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


class LiveV15Tests(unittest.TestCase):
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
            AssessmentComponent, Attendance, AttendanceRecord,
            ComponentScore, GuardianProfile, SchoolClass, Score,
            Student, Subject, TeacherAssignment,
        )

        self.services = services
        self.AssessmentComponent = AssessmentComponent
        self.ComponentScore = ComponentScore
        self.Attendance = Attendance
        self.AttendanceRecord = AttendanceRecord
        self.Score = Score
        self.Student = Student
        self.Subject = Subject
        self.TeacherAssignment = TeacherAssignment
        self.override_settings = override_settings
        call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        self.session = "2026/2027"
        self.class_a = SchoolClass.objects.create(
            name="JSS 2", academic_year=self.session)
        self.class_b = SchoolClass.objects.create(
            name="JSS 3", academic_year=self.session)
        self.maths = Subject.objects.create(name="Mathematics")
        self.english = Subject.objects.create(name="English")
        self.physics = Subject.objects.create(name="Physics")
        self.ada = Student.objects.create(
            student_id="S1", full_name="Ada Synthetic",
            school_class=self.class_a)
        self.bola = Student.objects.create(
            student_id="S2", full_name="Bola Synthetic",
            school_class=self.class_a)
        self.chidi = Student.objects.create(
            student_id="S3", full_name="Chidi Synthetic",
            school_class=self.class_b)
        self.staff = get_user_model().objects.create_user(
            "staff", password="pw-test-only", is_staff=True)
        self.plain = get_user_model().objects.create_user(
            "plain", password="pw-test-only")
        self.guardian = get_user_model().objects.create_user(
            "guardian", password="pw-test-only")
        profile = GuardianProfile.objects.create(user=self.guardian)
        profile.students.set([self.ada])
        self.client = Client()
        self.client.force_login(self.staff)

    # -- helpers -----------------------------------------------------

    def score(self, student, subject, term, ca, exam):
        return self.Score.objects.create(
            student=student, subject=subject, term=term,
            session=self.session, ca_score=ca, exam_score=exam)

    def make_components(self):
        quiz = self.AssessmentComponent.objects.create(
            name="Quiz 1", max_score=10, weight=20, sort_order=1)
        test = self.AssessmentComponent.objects.create(
            name="Class test", max_score=20, weight=30, sort_order=2)
        assignment = self.AssessmentComponent.objects.create(
            name="Assignment", max_score=10, weight=50, sort_order=3)
        return quiz, test, assignment

    def component_score(self, student, subject, component, term, value):
        return self.ComponentScore.objects.create(
            student=student, subject=subject, component=component,
            term=term, session=self.session, score=value)

    # -- CA components -------------------------------------------------

    def test_derived_ca_wins_over_manual_and_is_labelled(self):
        quiz, test, assignment = self.make_components()
        # Manual CA 10 + exam 30 would total 40.
        self.score(self.ada, self.maths, "Term 1", 10, 30)
        result = self.services.result_for_student(
            self.ada, "Term 1", session=self.session)
        self.assertEqual(result.subjects[0].total, 40.0)
        # Components derive CA 33.4 (hand-computed in core tests),
        # so the total becomes 33.4 + 30 = 63.4.
        self.component_score(self.ada, self.maths, quiz, "Term 1", 8)
        self.component_score(self.ada, self.maths, test, "Term 1", 15)
        self.component_score(
            self.ada, self.maths, assignment, "Term 1", 9)
        result = self.services.result_for_student(
            self.ada, "Term 1", session=self.session)
        self.assertEqual(result.subjects[0].total, 63.4)
        data = self.services.result_to_dict(
            result, "Term 1", self.session)
        self.assertEqual(
            data["subjects"][0]["ca_source"], "components")
        self.assertEqual(data["ca_derived_subjects"], ["Mathematics"])
        # Broadsheet annotation carries the marker too.
        sheet = self.services.cached_broadsheet(
            "Term 1", session=self.session,
            school_class_id=self.class_a.pk)
        row = [r for r in sheet["rows"]
               if r["student_id"] == "S1"][0]
        self.assertEqual(row["ca_derived_subjects"], ["Mathematics"])
        # Removing component scores restores manual CA exactly.
        self.ComponentScore.objects.all().delete()
        result = self.services.result_for_student(
            self.ada, "Term 1", session=self.session)
        self.assertEqual(result.subjects[0].total, 40.0)
        data = self.services.result_to_dict(
            result, "Term 1", self.session)
        self.assertNotIn("ca_source", data["subjects"][0])

    def test_grid_component_entry_derives_ca(self):
        quiz, test, _assignment = self.make_components()
        # Blank CA + component cells + exam: derived CA fills in.
        # Quiz 8/10, test 15/20, assignment missing ->
        # (16+22.5)/50*40 = 30.8 renormalised.
        report = self.services.save_score_grid(
            self.class_a, self.maths, "Term 1", self.session,
            {
                f"comp_{quiz.pk}_{self.ada.pk}": "8",
                f"comp_{test.pk}_{self.ada.pk}": "15",
                f"exam_{self.ada.pk}": "30",
            },
            actor=self.staff,
        )
        self.assertEqual(report["errors"], [])
        self.assertEqual(report["component_saved"], 2)
        self.assertEqual(report["saved"], 1)
        stored = self.Score.objects.get(
            student=self.ada, subject=self.maths, term="Term 1")
        self.assertEqual(stored.ca_score, 30.8)
        result = self.services.result_for_student(
            self.ada, "Term 1", session=self.session)
        self.assertEqual(result.subjects[0].total, 60.8)
        rows = self.services.score_grid_rows(
            self.class_a, self.maths, "Term 1", self.session)
        ada_row = [r for r in rows if r["student_id"] == "S1"][0]
        self.assertEqual(ada_row["derived_ca"], 30.8)
        # Invalid component cell: reported, not saved; valid saves.
        report = self.services.save_score_grid(
            self.class_a, self.maths, "Term 1", self.session,
            {
                f"comp_{quiz.pk}_{self.bola.pk}": "99",
                f"comp_{test.pk}_{self.bola.pk}": "10",
            },
            actor=self.staff,
        )
        self.assertEqual(len(report["errors"]), 1)
        self.assertEqual(
            report["errors"][0]["field"], "component:Quiz 1")
        self.assertEqual(report["component_saved"], 1)
        # Component-only entry (no exam yet) is stored, no Score row.
        self.assertFalse(self.Score.objects.filter(
            student=self.bola, subject=self.maths).exists())
        self.assertTrue(self.ComponentScore.objects.filter(
            student=self.bola, component=test).exists())

    def test_csv_import_components_and_credit_units(self):
        self.make_components()
        from eduassess.csv_io import import_students_csv

        text = (
            "student_id,name,class_name,subject,ca_score,exam_score,"
            "term,session,credit_units,component:Quiz 1,"
            "component:Assignment\n"
            "S9,Dara Synthetic,JSS 2,Mathematics,30,45,Term 1,"
            "2026/2027,3,8,9\n"
        )
        counts = self.services.import_core_students(
            import_students_csv(text), actor=self.staff)
        self.assertEqual(counts["component_scores"], 2)
        self.maths.refresh_from_db()
        self.assertEqual(self.maths.credit_units, 3.0)
        self.assertEqual(
            self.ComponentScore.objects.filter(
                student__student_id="S9").count(), 2)
        # Unknown component: whole import rejected, nothing written.
        bad = text.replace("component:Quiz 1", "component:Mystery")
        report = self.services.dry_run_csv(bad)
        self.assertTrue(any(
            "Mystery" in w["message"] for w in report["warnings"]))
        with self.assertRaises(ValueError):
            self.services.import_core_students(
                import_students_csv(
                    bad.replace("S9", "S10")), actor=self.staff)
        self.assertFalse(
            self.Student.objects.filter(student_id="S10").exists())

    def test_school_settings_component_management(self):
        response = self.client.post(
            "/eduassess/school-settings/",
            {"action": "add_component", "component_name": "Quiz 1",
             "component_max": "10", "component_weight": "20"})
        self.assertEqual(response.status_code, 302)
        component = self.AssessmentComponent.objects.get(
            name="Quiz 1")
        # Duplicate name is refused with a message, not a 500.
        response = self.client.post(
            "/eduassess/school-settings/",
            {"action": "add_component", "component_name": "Quiz 1",
             "component_max": "10", "component_weight": "20"},
            follow=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.AssessmentComponent.objects.count(), 1)
        response = self.client.post(
            "/eduassess/school-settings/",
            {"action": "delete_component",
             "component_id": str(component.pk)})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            self.AssessmentComponent.objects.count(), 0)

    # -- GPA ------------------------------------------------------------

    def gpa_data(self):
        self.maths.credit_units = 3
        self.maths.save()
        self.english.credit_units = 2
        self.english.save()
        self.physics.credit_units = 1
        self.physics.save()
        # Term 1 totals 80/55/45 -> GPA 3.83 (core hand maths).
        self.score(self.ada, self.maths, "Term 1", 32, 48)
        self.score(self.ada, self.english, "Term 1", 22, 33)
        self.score(self.ada, self.physics, "Term 1", 18, 27)
        # Term 2 totals 65/75 -> GPA 4.4; CGPA 45/11 = 4.09.
        self.score(self.ada, self.maths, "Term 2", 26, 39)
        self.score(self.ada, self.english, "Term 2", 30, 45)

    def test_gpa_summary_page_csv_api_and_transcript(self):
        self.gpa_data()
        data = self.services.class_gpa_summary_data(
            "Term 1", session=self.session,
            school_class_id=self.class_a.pk)
        self.assertTrue(data["has_credit_units"])
        self.assertTrue(data["scale_is_example"])
        ada = [r for r in data["rows"] if r["student_id"] == "S1"][0]
        self.assertEqual(ada["gpa"], 3.83)
        self.assertEqual(ada["credit_units"], 6.0)
        bola = [r for r in data["rows"] if r["student_id"] == "S2"][0]
        self.assertIsNone(bola["gpa"])  # no scores: no data, not 0
        self.assertEqual(data["summary"]["students_with_gpa"], 1)

        response = self.client.get(
            "/eduassess/gpa-summary/",
            {"term": "Term 1", "session": self.session,
             "class_id": self.class_a.pk})
        self.assertEqual(response.status_code, 200)
        self.assertIn("3.83", response.content.decode())
        self.assertIn("example", response.content.decode())
        response = self.client.get(
            "/eduassess/gpa-summary.csv",
            {"term": "Term 1", "session": self.session})
        self.assertEqual(response.status_code, 200)
        self.assertIn("3.83", response.content.decode())
        response = self.client.get(
            "/eduassess/api/gpa-summary/",
            {"term": "Term 1", "session": self.session})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json()["gpa_summary"]["summary"]
            ["students_with_gpa"], 1)

        transcript = self.services.transcript_for_student(self.ada)
        self.assertEqual(transcript.cgpa, 4.09)
        response = self.client.get(
            f"/eduassess/students/{self.ada.pk}/transcript/")
        self.assertIn("CGPA: 4.09", response.content.decode())
        response = self.client.get(
            f"/eduassess/api/transcript/{self.ada.pk}/")
        self.assertEqual(
            response.json()["transcript"]["cgpa"], 4.09)

    def test_gpa_no_units_state(self):
        self.score(self.ada, self.maths, "Term 1", 32, 48)
        data = self.services.class_gpa_summary_data(
            "Term 1", session=self.session)
        self.assertFalse(data["has_credit_units"])
        response = self.client.get(
            "/eduassess/gpa-summary/",
            {"term": "Term 1", "session": self.session})
        self.assertIn("No subject carries credit units", response.content.decode())
        transcript = self.services.transcript_for_student(self.ada)
        self.assertIsNone(transcript.cgpa)

    # -- Interventions ----------------------------------------------------

    def intervention_data(self):
        self.services.save_school_settings({
            "intervention_rules": {
                "core_subjects": ["Mathematics"],
                "core_pass_mark": 40,
                "decline_points": 10,
                "attendance_min_percent": 75,
            },
        }, actor=self.staff)
        # Bola: Term 1 avg 70, Term 2 Maths 35 / English 55 (avg 45).
        self.score(self.bola, self.maths, "Term 1", 28, 42)
        self.score(self.bola, self.english, "Term 1", 28, 42)
        self.score(self.bola, self.maths, "Term 2", 14, 21)
        self.score(self.bola, self.english, "Term 2", 22, 33)
        # Explicit summary 60/100 wins over a perfect register.
        self.Attendance.objects.create(
            student=self.bola, term="Term 2", session=self.session,
            days_present=60, days_absent=40, total_days=100)
        for day in range(5, 15):
            self.AttendanceRecord.objects.create(
                student=self.bola,
                date=datetime.date(2027, 1, day), term="Term 2",
                session=self.session, status="present")
        # Ada is fine on every rule.
        self.score(self.ada, self.maths, "Term 2", 32, 48)
        self.score(self.ada, self.english, "Term 2", 32, 48)

    def test_intervention_list_staff_only(self):
        self.intervention_data()
        data = self.services.intervention_list_data(
            "Term 2", session=self.session,
            school_class_id=self.class_a.pk)
        self.assertEqual(data["students_assessed"], 2)
        self.assertEqual(data["flagged"], 1)
        (flag,) = data["flags"]
        self.assertEqual(flag["student_id"], "S2")
        self.assertEqual(
            [r["code"] for r in flag["reasons"]],
            ["core_below_pass", "declining_trend",
             "attendance_risk"])
        self.assertEqual(
            flag["denominators"]["attendance_days_recorded"], 100)

        response = self.client.get(
            "/eduassess/interventions/",
            {"term": "Term 2", "session": self.session,
             "class_id": self.class_a.pk})
        self.assertEqual(response.status_code, 200)
        self.assertIn("Bola Synthetic", response.content.decode())
        self.assertIn("below the core pass mark", response.content.decode())
        response = self.client.get(
            "/eduassess/interventions.csv",
            {"term": "Term 2", "session": self.session})
        self.assertIn("core_below_pass", response.content.decode())
        response = self.client.get(
            "/eduassess/api/interventions/",
            {"term": "Term 2", "session": self.session})
        self.assertEqual(response.status_code, 200)

        # Guardians and plain users never see the list.
        for user in (self.guardian, self.plain):
            self.client.force_login(user)
            response = self.client.get("/eduassess/interventions/")
            self.assertEqual(response.status_code, 403)
            response = self.client.get(
                "/eduassess/api/interventions/")
            self.assertEqual(response.status_code, 403)
            response = self.client.get("/eduassess/gpa-summary/")
            self.assertEqual(response.status_code, 403)
            response = self.client.get("/eduassess/class-lists/")
            self.assertEqual(response.status_code, 403)
        self.client.logout()
        response = self.client.get("/eduassess/interventions/")
        self.assertEqual(response.status_code, 302)  # login redirect

    # -- Printable class lists --------------------------------------------

    def test_class_lists_html_pdf_and_seeded_seating(self):
        self.make_components()
        response = self.client.get("/eduassess/class-lists/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("Printable class lists", response.content.decode())

        response = self.client.get(
            "/eduassess/class-lists/print/",
            {"class_id": self.class_a.pk, "kind": "register",
             "term": "Term 1", "session": self.session})
        self.assertEqual(response.status_code, 200)
        body = response.content.decode()
        self.assertIn("Class register list", body)
        self.assertIn("Ada Synthetic", body)
        self.assertLess(body.index("Ada"), body.index("Bola"))

        response = self.client.get(
            "/eduassess/class-lists/print/",
            {"class_id": self.class_a.pk, "kind": "score_sheet",
             "subject_id": self.maths.pk, "term": "Term 1"})
        body = response.content.decode()
        self.assertIn("Quiz 1 (max 10)", body)
        self.assertIn("Assignment (max 10)", body)

        params = {"class_id": self.class_a.pk, "kind": "seating",
                  "order": "random", "seed": "7"}
        first = self.client.get(
            "/eduassess/class-lists/print/", params)
        second = self.client.get(
            "/eduassess/class-lists/print/", params)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.content, second.content)
        self.assertIn("seed 7", first.content.decode())
        # Random without a seed is refused, not silently shuffled.
        response = self.client.get(
            "/eduassess/class-lists/print/",
            {"class_id": self.class_a.pk, "kind": "seating",
             "order": "random"})
        self.assertEqual(response.status_code, 400)

        response = self.client.get(
            "/eduassess/class-lists/print.pdf",
            {"class_id": self.class_a.pk, "kind": "register"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF"))

    def test_teacher_scope_respected(self):
        from django.contrib.auth import get_user_model

        teacher = get_user_model().objects.create_user(
            "teacher", password="pw-test-only", is_staff=True)
        self.TeacherAssignment.objects.create(
            user=teacher, school_class=self.class_a)
        self.client.force_login(teacher)
        with self.override_settings(
                EDUASSESS_ENFORCE_TEACHER_SCOPE=True):
            response = self.client.get(
                "/eduassess/class-lists/print/",
                {"class_id": self.class_a.pk, "kind": "register"})
            self.assertEqual(response.status_code, 200)
            response = self.client.get(
                "/eduassess/class-lists/print/",
                {"class_id": self.class_b.pk, "kind": "register"})
            self.assertEqual(response.status_code, 403)
            response = self.client.get(
                "/eduassess/interventions/",
                {"class_id": self.class_b.pk})
            self.assertEqual(response.status_code, 403)
            response = self.client.get(
                "/eduassess/gpa-summary/",
                {"class_id": self.class_b.pk})
            self.assertEqual(response.status_code, 403)
            # Unfiltered intervention list only covers assigned class.
            data = self.services.intervention_list_data(
                "Term 1", session=self.session, user=teacher)
            self.assertEqual(data["students_assessed"], 2)

    # -- Backup -------------------------------------------------------------

    def test_backup_round_trip_and_old_backup(self):
        quiz, _test, _assignment = self.make_components()
        self.maths.credit_units = 3
        self.maths.save()
        self.score(self.ada, self.maths, "Term 1", 30, 45)
        self.component_score(self.ada, self.maths, quiz, "Term 1", 8)
        self.services.save_school_settings({
            "gpa_scale": [
                {"label": "A", "minimum": 70, "maximum": 100,
                 "points": 5},
                {"label": "F", "minimum": 0, "maximum": 69.99,
                 "points": 0},
            ],
            "intervention_rules": {"core_subjects": ["Mathematics"]},
        }, actor=self.staff)
        backup = self.services.export_backup()
        self.assertIn("assessment_components", backup["data"])
        self.assertIn("component_scores", backup["data"])
        maths_row = [
            r for r in backup["data"]["subjects"]
            if r["name"] == "Mathematics"][0]
        self.assertEqual(maths_row["credit_units"], 3.0)
        self.assertTrue(backup["data"]["school_settings"]["gpa_scale"])

        # Wipe the v1.5 data and restore from the backup.
        self.ComponentScore.objects.all().delete()
        self.AssessmentComponent.objects.all().delete()
        self.maths.credit_units = None
        self.maths.save()
        report = self.services.import_backup(
            backup, dry_run=False, actor=self.staff)
        self.assertEqual(report["errors"], [])
        self.assertEqual(
            self.AssessmentComponent.objects.count(), 3)
        self.assertEqual(self.ComponentScore.objects.count(), 1)
        self.maths.refresh_from_db()
        self.assertEqual(self.maths.credit_units, 3.0)

        # An old backup without the v1.5 sections/fields restores
        # unchanged and leaves v1.5 data alone.
        import copy

        old = copy.deepcopy(backup)
        del old["data"]["assessment_components"]
        del old["data"]["component_scores"]
        for row in old["data"]["subjects"]:
            row.pop("credit_units", None)
        old["data"]["school_settings"].pop("gpa_scale", None)
        old["data"]["school_settings"].pop(
            "intervention_rules", None)
        report = self.services.import_backup(
            old, dry_run=False, actor=self.staff)
        self.assertEqual(report["errors"], [])
        self.assertEqual(
            self.AssessmentComponent.objects.count(), 3)
        self.maths.refresh_from_db()
        self.assertEqual(self.maths.credit_units, 3.0)
        effective = self.services.effective_school_settings()
        self.assertTrue(effective["gpa_scale"])
        self.assertEqual(
            effective["intervention_rules"]["core_subjects"],
            ["Mathematics"])


if __name__ == "__main__":
    unittest.main()
