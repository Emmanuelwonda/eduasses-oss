"""v1.3 Django layer: moderation, awards, simulator, class comparison.

Source-level assertions run everywhere (the pattern of
``test_v12_registers``). Live tests run when Django is installed:
they bootstrap throwaway in-memory settings and drive the real
services/views with synthetic data only. The live urlconf uses the
real ``eduassess_django.urls`` when it imports, falling back to a
self-contained stub (real v1.3 views + dummy routes for the
base-template nav names); source tests assert the real ``urls.py``
names separately. No AI provider is involved at all.
"""
import datetime
import io
import json
import pathlib
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class SourceWiringTests(unittest.TestCase):
    def test_admin_imports_moderation_record(self):
        # Regression: admin autodiscovery crashed the demo project
        # when ModerationRecord was registered but not imported.
        admin = read("admin.py")
        self.assertIn("ModerationRecord", admin.split(")", 1)[0])

    def test_moderation_module_surface(self):
        source = read("moderation.py")
        for name in (
            "def propose_moderation", "def decide_moderation",
            "def reverse_moderation", "def moderation_record_dict",
            "def moderation_page", "def api_moderations",
            "def api_moderation_decide", "can_decide_moderation",
            "moderation_proposed", "moderation_reversed",
            "staff_required", "api_auth_required",
        ):
            self.assertIn(name, source)

    def test_insights_module_surface(self):
        source = read("insights.py")
        for name in (
            "def compute_awards", "def certificate_code",
            "def render_award_certificate_html",
            "def render_award_certificate_pdf",
            "def build_certificates_zip", "def simulate_grades",
            "def parse_proposed_bands", "def class_comparison",
            "def comparison_csv_text", "def awards_page",
            "def award_certificate", "def award_certificate_pdf",
            "def award_certificates_zip", "def grade_simulator_page",
            "def api_grade_simulator", "def class_comparison_page",
            "def class_comparison_csv",
            # Core-first integration with local fallbacks.
            "from eduassess.awards import",
            "from eduassess.simulator import",
            "from eduassess.certificates import",
            "def _local_overall_top", "def _local_simulation",
            "small_cohort",
        ):
            self.assertIn(name, source)

    def test_services_wiring(self):
        services = read("services.py")
        for name in (
            "def can_decide_moderation", "def moderated_subject_map",
            "def annotate_broadsheet_moderation",
            '"moderation_records"', "moderated_subjects",
        ):
            self.assertIn(name, services)

    def test_model_and_migration(self):
        models = read("models.py")
        self.assertIn("class ModerationRecord", models)
        for field in (
            "original_ca_score", "original_exam_score",
            "proposed_ca_score", "proposed_exam_score", "reason",
            "proposer", "approver", "reversed_by",
        ):
            self.assertIn(field, models)
        migration = read("migrations", "0011_v13_moderation.py")
        self.assertIn("ModerationRecord", migration)
        self.assertIn("0010_v12_register_registration_promotion",
                      migration)

    def test_templates_extend_base_with_csrf_and_labels(self):
        for template in ("moderation.html", "awards.html",
                         "simulator.html", "class_comparison.html"):
            source = read("templates", "eduassess_django", template)
            self.assertIn(
                '{% extends "eduassess_django/base.html" %}', source)
            self.assertIn("<label", source)
        for template in ("moderation.html", "awards.html"):
            source = read("templates", "eduassess_django", template)
            self.assertIn("{% csrf_token %}", source)
        base = read("templates", "eduassess_django", "base.html")
        for name in ("moderation", "awards", "grade_simulator",
                     "class_comparison"):
            self.assertIn(f"eduassess:{name}", base)

    def test_urls_and_admin_names(self):
        urls = read("urls.py")
        for name in (
            "moderation", "awards", "award_certificate",
            "award_certificate_pdf", "award_certificates_zip",
            "grade_simulator", "class_comparison",
            "class_comparison_csv", "api_moderations",
            "api_moderation_decide", "api_grade_simulator",
        ):
            self.assertIn(name, urls)
        admin = read("admin.py")
        self.assertIn("ModerationRecordAdmin", admin)


_PREVIOUS_ROOT_URLCONF = None


def _bootstrap_django():
    """Configure throwaway Django settings; return False to skip.

    Mirrors ``test_v12_registers``: configure fully when nothing is
    configured, adapt known throwaway test settings in place, and
    skip rather than touch a host project's database.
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
        "eduassess_v13_test_urls",
        types.ModuleType("eduassess_v13_test_urls"))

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
            SECRET_KEY="v13-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v13_test_urls",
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
        settings.ROOT_URLCONF = "eduassess_v13_test_urls"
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

        from eduassess_django import insights, moderation

        def stub(request, *args, **kwargs):
            return HttpResponse("stub")

        patterns = [
            path("moderation/", moderation.moderation_page,
                 name="moderation"),
            path("awards/", insights.awards_page, name="awards"),
            path("awards/certificate/", insights.award_certificate,
                 name="award_certificate"),
            path("awards/certificate.pdf",
                 insights.award_certificate_pdf,
                 name="award_certificate_pdf"),
            path("awards/certificates.zip",
                 insights.award_certificates_zip,
                 name="award_certificates_zip"),
            path("simulator/", insights.grade_simulator_page,
                 name="grade_simulator"),
            path("class-comparison/", insights.class_comparison_page,
                 name="class_comparison"),
            path("class-comparison.csv", insights.class_comparison_csv,
                 name="class_comparison_csv"),
            path("api/moderations/", moderation.api_moderations,
                 name="api_moderations"),
            path("api/moderations/<int:record_id>/decide/",
                 moderation.api_moderation_decide,
                 name="api_moderation_decide"),
            path("api/simulator/", insights.api_grade_simulator,
                 name="api_grade_simulator"),
            path("", stub, name="results"),
            path("broadsheet/", stub, name="broadsheet"),
            path("api/results/", stub, name="api_results"),
            path("api/broadsheet/", stub, name="api_broadsheet"),
            path("students/<int:pk>/", stub, name="student_detail"),
        ]
        for name in ("dashboard", "analytics", "score_grid",
                     "bulk_generate", "verify_report",
                     "attendance_register", "subject_registration",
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


class LiveV13Tests(unittest.TestCase):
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

        from eduassess_django import insights, moderation, services
        from eduassess_django.models import (
            AttendanceRecord, AuditLog, ModerationRecord, SchoolClass,
            SchoolSettings, Score, Student, Subject, TeacherAssignment,
        )

        self.insights = insights
        self.moderation = moderation
        self.services = services
        self.override_settings = override_settings
        self.AttendanceRecord = AttendanceRecord
        self.AuditLog = AuditLog
        self.ModerationRecord = ModerationRecord
        self.SchoolSettings = SchoolSettings
        self.Score = Score
        call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        self.term, self.session = "Term 2", "2026/2027"
        self.class_a = SchoolClass.objects.create(
            name="JSS 1", academic_year=self.session)
        self.class_b = SchoolClass.objects.create(
            name="JSS 2", academic_year=self.session)
        self.class_c = SchoolClass.objects.create(
            name="JSS 3", academic_year=self.session)
        self.maths = Subject.objects.create(name="Mathematics")
        self.english = Subject.objects.create(name="English")
        self.biology = Subject.objects.create(name="Biology")

        def student(sid, name, school_class, term_scores):
            row = Student.objects.create(
                student_id=sid, full_name=name,
                school_class=school_class)
            for term, scores in term_scores.items():
                for subject, ca, exam in scores:
                    Score.objects.create(
                        student=row, subject=subject, term=term,
                        session=self.session, ca_score=ca,
                        exam_score=exam)
            return row

        # Term 2 averages: S1 75, S2 65, S3 42; Term 1: 55, 65, 42.
        self.s1 = student("S1", "Ada Synthetic", self.class_a, {
            "Term 2": [(self.maths, 32, 48), (self.english, 28, 42)],
            "Term 1": [(self.maths, 24, 36), (self.english, 20, 30)],
        })
        self.s2 = student("S2", "Bola Synthetic", self.class_a, {
            "Term 2": [(self.maths, 32, 48), (self.english, 20, 30)],
            "Term 1": [(self.maths, 28, 42), (self.english, 24, 36)],
        })
        # Asymmetric CA/exam percentages so weight previews move.
        self.s3 = student("S3", "Chidi Synthetic", self.class_a, {
            "Term 2": [(self.maths, 8, 36), (self.english, 16, 24)],
            "Term 1": [(self.maths, 8, 36), (self.english, 16, 24)],
        })
        self.s4 = student("S4", "Dara Synthetic", self.class_b, {
            "Term 2": [(self.maths, 36, 54), (self.english, 36, 54)],
        })
        # Ten identical averages: overall-top tie + not small cohort.
        for index in range(1, 11):
            student(f"C{index:02d}", f"Cohort Synthetic {index}",
                    self.class_c,
                    {"Term 2": [(self.maths, 20, 30)]})

        day = datetime.date(2027, 1, 4)
        register = {
            self.s1: ["present", "present", "present"],
            self.s2: ["present", "late", "absent"],
            self.s3: ["present", "present", "excused"],
        }
        for row, statuses in register.items():
            for offset, status in enumerate(statuses):
                AttendanceRecord.objects.create(
                    student=row,
                    date=day + datetime.timedelta(days=offset),
                    term=self.term, session=self.session, status=status)

        user_model = get_user_model()
        self.teacher = user_model.objects.create_user(
            "teacher", password="x", is_staff=True)
        self.approver = user_model.objects.create_user(
            "approver", password="x", is_staff=True)
        self.admin = user_model.objects.create_superuser(
            "admin", password="x")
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

    def assertContains(self, response, text, status_code=200):
        self.assertEqual(response.status_code, status_code)
        self.assertIn(text, response.content.decode("utf-8", "replace"))

    def assertNotContains(self, response, text, status_code=200):
        self.assertEqual(response.status_code, status_code)
        self.assertNotIn(
            text, response.content.decode("utf-8", "replace"))

    def propose(self, student=None, subject=None, ca=36, exam=54,
                reason="Script re-marked (synthetic).", actor=None):
        return self.moderation.propose_moderation(
            student or self.s1, subject or self.maths,
            self.term, self.session, ca, exam, reason,
            actor=actor if actor is not None else self.teacher)

    def maths_score(self, student=None):
        return self.Score.objects.get(
            student=student or self.s1, subject=self.maths,
            term=self.term, session=self.session)

    # -- moderation ---------------------------------------------------
    def test_propose_requires_reason_and_real_change(self):
        for reason in ("", "   ", None):
            with self.assertRaises(ValueError):
                self.propose(reason=reason)
        with self.assertRaises(ValueError):  # unchanged marks
            self.propose(ca=32, exam=48)
        with self.assertRaises(ValueError):  # out of range
            self.propose(ca=41)
        with self.assertRaises(ValueError):  # no recorded score
            self.propose(subject=self.biology, ca=10, exam=10)
        self.assertFalse(self.ModerationRecord.objects.exists())
        self.assertFalse(self.AuditLog.objects.exists())

    def test_approve_updates_score_preserves_original_and_marks(self):
        record = self.propose()
        self.assertEqual(record.status, "proposed")
        self.assertEqual(
            (record.original_ca_score, record.original_exam_score),
            (32.0, 48.0))
        self.assertEqual((record.ca_delta, record.exam_delta), (4.0, 6.0))
        # Not applied until approved.
        self.assertEqual(self.maths_score().ca_score, 32.0)
        self.assertEqual(
            self.services.moderated_subject_map(
                self.term, self.session), {})

        record = self.moderation.decide_moderation(
            record, "approve", actor=self.approver, note="Checked.")
        self.assertEqual(record.status, "approved")
        self.assertEqual(record.approver, self.approver)
        self.assertIsNotNone(record.decided_at)
        score = self.maths_score()
        self.assertEqual((score.ca_score, score.exam_score), (36.0, 54.0))
        # Original preserved on the record.
        self.assertEqual(record.original_ca_score, 32.0)
        self.assertEqual(
            self.services.moderated_subject_map(self.term, self.session),
            {"S1": {"Mathematics"}})
        # Additive API markers.
        result = self.services.result_for_student(
            self.s1, self.term, session=self.session)
        data = self.services.result_to_dict(
            result, term=self.term, session=self.session)
        self.assertEqual(data["moderated_subjects"], ["Mathematics"])
        maths = [s for s in data["subjects"]
                 if s["subject"] == "Mathematics"][0]
        self.assertTrue(maths["moderated"])
        self.assertEqual(maths["total"], 90.0)
        english = [s for s in data["subjects"]
                   if s["subject"] == "English"][0]
        self.assertNotIn("moderated", english)
        # Broadsheet annotation + audit trail.
        sheet = self.services.cached_broadsheet(
            self.term, session=self.session,
            school_class_id=self.class_a.pk)
        row = [r for r in sheet["rows"] if r["student_id"] == "S1"][0]
        self.assertEqual(row["moderated_subjects"], ["Mathematics"])
        actions = list(self.AuditLog.objects.order_by("id")
                       .values_list("action", flat=True))
        self.assertEqual(
            actions, ["moderation_proposed", "moderation_approved"])
        # Deciding again is refused.
        with self.assertRaises(ValueError):
            self.moderation.decide_moderation(
                record, "approve", actor=self.approver)

    def test_reject_leaves_score_and_reverse_restores(self):
        rejected = self.propose(student=self.s2)
        rejected = self.moderation.decide_moderation(
            rejected, "reject", actor=self.approver)
        self.assertEqual(rejected.status, "rejected")
        self.assertEqual(self.maths_score(self.s2).ca_score, 32.0)
        with self.assertRaises(ValueError):
            self.moderation.reverse_moderation(
                rejected, actor=self.approver)

        record = self.propose()
        self.moderation.decide_moderation(
            record, "approve", actor=self.approver)
        self.assertEqual(self.maths_score().ca_score, 36.0)
        record = self.moderation.reverse_moderation(
            record, actor=self.approver, note="Wrong script.")
        self.assertEqual(record.status, "reversed")
        self.assertIsNotNone(record.reversed_at)
        score = self.maths_score()
        self.assertEqual((score.ca_score, score.exam_score), (32.0, 48.0))
        self.assertEqual(
            self.services.moderated_subject_map(
                self.term, self.session), {})
        actions = list(self.AuditLog.objects.order_by("id")
                       .values_list("action", flat=True))
        self.assertEqual(actions, [
            "moderation_proposed", "moderation_rejected",
            "moderation_proposed", "moderation_approved",
            "moderation_reversed",
        ])

    def test_separation_of_duties_and_approver_gate(self):
        record = self.propose()
        with self.override_settings(EDUASSESS_SEPARATION_OF_DUTIES=True):
            with self.assertRaises(PermissionError):
                self.moderation.decide_moderation(
                    record, "approve", actor=self.teacher)
            self.moderation.decide_moderation(
                record, "approve", actor=self.approver)
            with self.assertRaises(PermissionError):
                self.moderation.reverse_moderation(
                    record, actor=self.teacher)
        # Approver-group gate: plain staff cannot decide.
        second = self.propose(student=self.s2)
        _teachers, approvers = self.services.ensure_role_groups()
        self.approver.groups.add(approvers)
        with self.override_settings(
                EDUASSESS_REQUIRE_APPROVER_GROUP=True):
            with self.assertRaises(PermissionError):
                self.moderation.decide_moderation(
                    second, "reject", actor=self.teacher)
            decided = self.moderation.decide_moderation(
                second, "reject", actor=self.approver)
            self.assertEqual(decided.status, "rejected")

    def test_duplicate_pending_and_stale_proposals_refused(self):
        record = self.propose()
        with self.assertRaises(ValueError):
            self.propose(ca=34, exam=50)
        # Score edited after proposal: approving must not clobber.
        score = self.maths_score()
        score.ca_score = 30.0
        score.save()
        with self.assertRaises(ValueError):
            self.moderation.decide_moderation(
                record, "approve", actor=self.approver)
        self.assertEqual(self.maths_score().ca_score, 30.0)
        self.moderation.decide_moderation(
            record, "reject", actor=self.approver)

    def test_moderation_scope_and_api_flow(self):
        # Admin proposes for the unassigned class; scoped teacher
        # neither sees it in the list nor may propose there.
        hidden = self.propose(
            student=self.s4, ca=38, exam=57, actor=self.admin)
        with self.scope_on():
            with self.assertRaises(PermissionError):
                self.propose(student=self.s4, subject=self.english,
                             ca=38, exam=57)
            self.client.force_login(self.teacher)
            response = self.client.get(
                self.url("api_moderations"), self.period)
            self.assertEqual(response.status_code, 200)
            ids = [row["id"] for row in response.json()["moderations"]]
            self.assertNotIn(hidden.pk, ids)
            response = self.client.post(
                self.url("api_moderations"),
                {"student_pk": self.s4.pk,
                 "subject_id": self.english.pk,
                 "proposed_ca_score": 38, "proposed_exam_score": 57,
                 "reason": "Synthetic.", **self.period})
            self.assertEqual(response.status_code, 403)
        # API propose -> decide as staff session; anonymous is 403.
        self.client.force_login(self.teacher)
        response = self.client.post(
            self.url("api_moderations"),
            {"student_pk": self.s1.pk, "subject_id": self.maths.pk,
             "proposed_ca_score": 36, "proposed_exam_score": 54,
             "reason": "Synthetic re-mark.", **self.period})
        self.assertEqual(response.status_code, 201, response.content)
        record_id = response.json()["moderation"]["id"]
        self.client.force_login(self.approver)
        response = self.client.post(
            self.url("api_moderation_decide", record_id=record_id),
            {"action": "approve"})
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(
            response.json()["moderation"]["status"], "approved")
        self.client.logout()
        response = self.client.get(
            self.url("api_moderations"), self.period)
        self.assertEqual(response.status_code, 403)
        # Marker reaches the frozen results API additively.
        self.client.force_login(self.teacher)
        response = self.client.get(
            self.url("api_results"),
            {**self.period, "class_id": self.class_a.pk})
        self.assertEqual(response.status_code, 200)
        s1 = [r for r in response.json()["results"]
              if r["student_id"] == "S1"][0]
        self.assertEqual(s1["moderated_subjects"], ["Mathematics"])
        # And the staff pages render the * marker.
        response = self.client.get(
            self.url("results"),
            {**self.period, "class_id": self.class_a.pk})
        self.assertContains(response, "90.0*")
        response = self.client.get(
            self.url("broadsheet"),
            {**self.period, "class_id": self.class_a.pk})
        self.assertContains(response, "90.0*")
        response = self.client.get(self.url("moderation"), self.period)
        self.assertContains(response, "Synthetic re-mark.")

    def test_backup_section_round_trip_and_old_backup(self):
        record = self.propose()
        self.moderation.decide_moderation(
            record, "approve", actor=self.approver)
        backup = self.services.export_backup()
        self.assertEqual(
            len(backup["data"]["moderation_records"]), 1)
        exported = backup["data"]["moderation_records"][0]
        self.assertEqual(exported["status"], "approved")
        self.assertEqual(exported["proposer_label"], "teacher")
        # Old backup (no section) still restores cleanly.
        old = dict(backup)
        old["data"] = {
            key: value for key, value in backup["data"].items()
            if key != "moderation_records"
        }
        report = self.services.import_backup(old, dry_run=True)
        self.assertEqual(report["errors"], [])
        # Restoring the section alone recreates the record as a
        # label-only history row and never re-applies its marks.
        score = self.maths_score()
        score.ca_score, score.exam_score = 32.0, 48.0
        score.save()
        self.ModerationRecord.objects.all().delete()
        payload = {
            "schema_version": 1,
            "data": {"moderation_records": [exported]},
        }
        report = self.services.import_backup(payload, dry_run=False)
        self.assertEqual(report["errors"], [], report)
        self.assertEqual(report["created"]["moderation_records"], 1)
        restored = self.ModerationRecord.objects.get()
        self.assertEqual(restored.status, "approved")
        self.assertEqual(restored.proposer_label, "teacher")
        self.assertIsNone(restored.proposer_id)
        self.assertEqual(self.maths_score().ca_score, 32.0)
        # Idempotent: restoring again updates, never duplicates.
        report = self.services.import_backup(payload, dry_run=False)
        self.assertEqual(report["updated"]["moderation_records"], 1)
        self.assertEqual(self.ModerationRecord.objects.count(), 1)

    # -- awards ---------------------------------------------------------
    def test_awards_sections_ties_criteria_denominators(self):
        data = self.insights.compute_awards(
            self.class_a, self.term, self.session, top_n=1)
        self.assertEqual(data["previous_term"], "Term 1")
        self.assertEqual(data["denominators"]["students_with_scores"], 3)
        self.assertEqual(data["denominators"]["students_both_terms"], 3)
        self.assertEqual(
            data["denominators"]["register_student_days"], 9)
        sections = {s["kind"]: s for s in data["sections"]}
        overall = sections["overall_top"]
        self.assertEqual(overall["denominator"], 3)
        self.assertEqual(
            [(a["student_id"], a["value"]) for a in overall["awards"]],
            [("S1", 75.0)])
        self.assertIn("Denominator: 3", overall["criteria"])
        subject = sections["subject_best"]
        maths_winners = [
            a["student_id"] for a in subject["awards"]
            if a["subject"] == "Mathematics"]
        self.assertEqual(maths_winners, ["S1", "S2"])  # tie shown
        self.assertIn("Mathematics 3", subject["criteria"])
        improved = sections["most_improved"]
        self.assertEqual(
            [(a["student_id"], a["value"]) for a in improved["awards"]],
            [("S1", 20.0)])
        perfect = sections["perfect_attendance"]
        self.assertEqual(
            [a["student_id"] for a in perfect["awards"]], ["S1"])
        self.assertEqual(perfect["denominator"], 3)
        for section in data["sections"]:
            for award in section["awards"]:
                self.assertTrue(award["criteria"])
                self.assertGreaterEqual(award["rank"], 1)
        # Overall tie at the cutoff: all ten identical averages win.
        tied = self.insights.compute_awards(
            self.class_c, self.term, self.session, top_n=1)
        overall = tied["sections"][0]
        self.assertEqual(len(overall["awards"]), 10)
        self.assertTrue(
            all(a["rank"] == 1 for a in overall["awards"]))

    def test_awards_page_certificates_and_bulk_zip(self):
        self.client.force_login(self.teacher)
        params = {**self.period, "class_id": self.class_a.pk,
                  "top_n": 1}
        response = self.client.get(self.url("awards"), params)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Overall Top 1")
        self.assertContains(response, "Denominator: 3")
        self.assertContains(response, "Perfect Attendance")
        cert_params = {
            **params, "kind": "overall_top", "student_id": "S1",
            "label": "Overall Top 1",
        }
        response = self.client.get(
            self.url("award_certificate"), cert_params)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Ada Synthetic")
        self.assertContains(response, "EA-")
        response = self.client.get(
            self.url("award_certificate_pdf"), cert_params)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.content.startswith(b"%PDF-"))
        # Forged award (S3 did not win overall) cannot mint a cert.
        forged = dict(cert_params, student_id="S3")
        response = self.client.get(
            self.url("award_certificate"), forged)
        self.assertEqual(response.status_code, 404)
        # Bulk ZIP: one PDF per award + manifest with criteria.
        response = self.client.post(
            self.url("award_certificates_zip"), params)
        self.assertEqual(response.status_code, 200)
        archive = zipfile.ZipFile(io.BytesIO(response.content))
        names = archive.namelist()
        self.assertIn("manifest.txt", names)
        pdfs = [n for n in names if n.endswith(".pdf")]
        data = self.insights.compute_awards(
            self.class_a, self.term, self.session, top_n=1)
        award_count = sum(
            len(s["awards"]) for s in data["sections"])
        self.assertEqual(len(pdfs), award_count)
        manifest = archive.read("manifest.txt").decode()
        self.assertIn("Ada Synthetic", manifest)
        self.assertIn("Verification code: EA-", manifest)
        for name in pdfs:
            self.assertTrue(archive.read(name).startswith(b"%PDF-"))

    def test_awards_scope(self):
        with self.scope_on():
            with self.assertRaises(PermissionError):
                self.insights.compute_awards(
                    self.class_b, self.term, self.session,
                    actor=self.teacher)
            self.client.force_login(self.teacher)
            response = self.client.get(
                self.url("awards"),
                {**self.period, "class_id": self.class_b.pk})
            self.assertEqual(response.status_code, 403)
            response = self.client.get(
                self.url("awards"),
                {**self.period, "class_id": self.class_a.pk})
            self.assertEqual(response.status_code, 200)

    # -- simulator ------------------------------------------------------
    def test_simulator_bands_and_weights_preview(self):
        bands = self.insights.simulate_grades(
            self.term, self.session, school_class_id=self.class_a.pk,
            proposed_bands="A,85,100\nB,60,84.99\nF,0,59.99")
        self.assertEqual(
            bands["denominators"],
            {"subject_scores": 6, "students_with_scores": 3})
        # Totals 80,70,80,50,44,40: current A3 C1 E2.
        self.assertEqual(bands["current_distribution"]["A"], 3)
        self.assertEqual(bands["proposed_distribution"],
                         {"A": 0, "B": 3, "F": 3})
        self.assertEqual(bands["current_pass_rate"], 100.0)
        self.assertEqual(bands["changed_count"], 6)
        weights = self.insights.simulate_grades(
            self.term, self.session, school_class_id=self.class_a.pk,
            ca_weight=100, exam_weight=0)
        # CA-only totals: 80,70,80,50,20,40 -> 5 of 6 pass (>= 40).
        self.assertEqual(weights["current_pass_count"], 6)
        self.assertEqual(weights["proposed_pass_count"], 5)
        self.assertEqual(weights["proposed_pass_rate"], 83.33)
        self.assertTrue(weights["weights_changed"])
        with self.assertRaises(ValueError):
            self.insights.simulate_grades(
                self.term, self.session, ca_weight=70, exam_weight=20)
        with self.assertRaises(ValueError):
            self.insights.simulate_grades(
                self.term, self.session,
                proposed_bands="A,not-a-number,100")

    def test_simulator_writes_nothing(self):
        self.services.save_school_settings(
            {"ca_weight": 40, "exam_weight": 60, "ca_max": 40,
             "exam_max": 60},
            actor=self.admin)
        before = {
            "settings": list(self.SchoolSettings.objects.values()),
            "scores": list(self.Score.objects.order_by("id")
                           .values_list("ca_score", "exam_score")),
            "audit": self.AuditLog.objects.count(),
            "moderations": self.ModerationRecord.objects.count(),
            "effective": self.services.effective_school_settings(),
        }
        self.client.force_login(self.teacher)
        response = self.client.get(
            self.url("grade_simulator"),
            {**self.period, "class_id": self.class_a.pk,
             "ca_weight": 100, "exam_weight": 0,
             "proposed_bands": "A,85,100\nB,60,84.99\nF,0,59.99"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "writes nothing")
        self.assertContains(response, "school settings")
        response = self.client.post(
            self.url("api_grade_simulator"),
            data=json.dumps({
                **self.period, "class_id": self.class_a.pk,
                "ca_weight": 10, "exam_weight": 90}),
            content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content)
        self.assertTrue(
            response.json()["simulation"]["writes_nothing"])
        after = {
            "settings": list(self.SchoolSettings.objects.values()),
            "scores": list(self.Score.objects.order_by("id")
                           .values_list("ca_score", "exam_score")),
            "audit": self.AuditLog.objects.count(),
            "moderations": self.ModerationRecord.objects.count(),
            "effective": self.services.effective_school_settings(),
        }
        self.assertEqual(before, after)

    def test_simulator_scope(self):
        with self.scope_on():
            with self.assertRaises(PermissionError):
                self.insights.simulate_grades(
                    self.term, self.session,
                    school_class_id=self.class_b.pk,
                    ca_weight=50, actor=self.teacher)
            # Unscoped preview only covers assigned classes.
            result = self.insights.simulate_grades(
                self.term, self.session, ca_weight=50,
                actor=self.teacher)
            self.assertEqual(
                result["denominators"]["subject_scores"], 6)
            self.client.force_login(self.teacher)
            response = self.client.get(
                self.url("api_grade_simulator"),
                {**self.period, "class_id": self.class_b.pk})
            self.assertEqual(response.status_code, 403)

    # -- class comparison -------------------------------------------------
    def test_comparison_denominators_small_cohort_and_csv(self):
        comparison = self.insights.class_comparison(
            self.term, self.session)
        rows = {row["class_id"]: row for row in comparison["classes"]}
        class_a = rows[self.class_a.pk]
        self.assertEqual(class_a["students"], 3)
        self.assertEqual(class_a["students_with_scores"], 3)
        self.assertTrue(class_a["small_cohort"])
        self.assertEqual(class_a["average"], 60.67)
        self.assertEqual(class_a["pass_rate"], 100.0)
        self.assertEqual(class_a["pass_count"], 3)
        self.assertEqual(class_a["attendance_rate"], 77.78)
        self.assertEqual(class_a["attendance_attended_days"], 7)
        self.assertEqual(class_a["attendance_recorded_days"], 9)
        self.assertEqual(
            class_a["subject_averages"]["Mathematics"],
            {"average": 68.0, "students": 3})
        self.assertEqual(
            class_a["subject_averages"]["English"],
            {"average": 53.33, "students": 3})
        class_c = rows[self.class_c.pk]
        self.assertEqual(class_c["students"], 10)
        self.assertFalse(class_c["small_cohort"])
        self.assertIsNone(class_c["attendance_rate"])
        # Heat cells carry value + denominator as text.
        cells = {c["subject"]: c for c in class_a["subject_cells"]}
        self.assertEqual(cells["Mathematics"]["students"], 3)
        self.assertIn("rgba", cells["Mathematics"]["heat"])
        csv_text = self.insights.comparison_csv_text(comparison)
        self.assertIn("students_with_scores", csv_text)
        self.assertIn("small_cohort", csv_text)
        self.assertIn("Mathematics students", csv_text)
        self.assertIn("yes", csv_text)
        self.assertIn("77.78", csv_text)
        # Page + CSV download.
        self.client.force_login(self.teacher)
        response = self.client.get(
            self.url("class_comparison"), self.period)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Small cohort")
        self.assertContains(response, "68.0 (n=3)")
        self.assertContains(response, "7/9 days")
        response = self.client.get(
            self.url("class_comparison_csv"), self.period)
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response["Content-Type"])

    def test_local_fallbacks_match_core_semantics(self):
        # The fallbacks used when eduassess.awards/simulator/
        # certificates are absent from an older core checkout.
        insights = self.insights
        overall = insights._local_overall_top(
            {"S1": 75.0, "S2": 75.0, "S3": 40.0}, 1)
        self.assertEqual(
            [a["student_id"] for a in overall], ["S1", "S2"])
        improved = insights._local_most_improved(
            {"S1": 50.0}, {"S1": 60.0}, 3)
        self.assertEqual(improved[0]["value"], 10.0)
        perfect = insights._local_perfect_attendance([{
            "student_id": "S1", "present": 2, "late": 1,
            "absent": 0, "excused": 0,
        }])
        self.assertEqual(len(perfect), 1)
        self.assertIn("late", perfect[0]["note"])
        bands = [
            {"label": "A", "minimum": 70, "maximum": 100},
            {"label": "F", "minimum": 0, "maximum": 69.99},
        ]
        local = insights._local_simulation(
            [80.0, 30.0], [80.0, 30.0], bands, bands, 40.0)
        self.assertEqual(local["current_pass_rate"], 50.0)
        award = {
            "kind": "overall_top", "student_id": "S1",
            "name": "Ada Synthetic", "label": "Overall Top 1",
            "value": 75.0, "rank": 1,
            "criteria": "Ranked 1 of 3.", "subject": "", "note": "",
        }
        code = insights.certificate_code(award, self.term, self.session)
        pdf = insights._local_certificate_pdf(
            award, self.term, self.session, code)
        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertIn(code.encode(), pdf)
        data = insights.compute_awards(
            self.class_a, self.term, self.session, top_n=1)
        self.assertIn(data["source"], ("core", "local"))

    def test_simulator_combined_bands_and_weights(self):
        result = self.insights.simulate_grades(
            self.term, self.session, school_class_id=self.class_a.pk,
            proposed_bands=[
                {"label": "A", "minimum": 85, "maximum": 100},
                {"label": "B", "minimum": 60, "maximum": 84.99},
                {"label": "F", "minimum": 0, "maximum": 59.99},
            ],
            ca_weight=100, exam_weight=0)
        self.assertTrue(result["bands_changed"])
        self.assertTrue(result["weights_changed"])
        # Current side still graded under current bands/weights.
        self.assertEqual(result["current_distribution"]["A"], 3)
        # CA-only totals 80,70,80,50,20,40 under proposed bands.
        self.assertEqual(
            result["proposed_distribution"],
            {"A": 0, "B": 3, "F": 3})
        self.assertEqual(result["proposed_pass_count"], 5)

    def test_comparison_scope(self):
        with self.scope_on():
            comparison = self.insights.class_comparison(
                self.term, self.session, actor=self.teacher)
            self.assertEqual(
                [row["class_id"] for row in comparison["classes"]],
                [self.class_a.pk])
            self.client.force_login(self.teacher)
            response = self.client.get(
                self.url("class_comparison"), self.period)
            self.assertContains(response, "JSS 1")
            self.assertNotContains(response, "JSS 2")
            self.assertNotContains(response, "JSS 3")
            response = self.client.get(
                self.url("class_comparison_csv"), self.period)
            self.assertNotIn(b"JSS 2", response.content)


if __name__ == "__main__":
    unittest.main()
