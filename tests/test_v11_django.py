"""v1.1 Django layer: teacher scope, bulk/template comments, verification.

Source-level assertions run everywhere (the pattern of
``test_v09_django``/``test_v10_compat``). Live tests run when Django
is installed: they bootstrap throwaway in-memory settings (adapting
the minimal settings ``test_v10_compat`` may already have configured
in the same process) and drive the real views/services with
synthetic data and the mock/template providers only -- no real AI
provider is ever called (the monthly-cap test sets a cap of 0, so
the refusal happens before any provider call).

Nothing here auto-approves a comment: generated suggestions are
asserted pending, and report cards are asserted not to print them
until a teacher decision.
"""
import io
import os
import pathlib
import re
import unittest
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"
CODE_RE = re.compile(r"EA-[0-9A-Z]{4}-[0-9A-Z]{4}-[0-9A-Z]{4}")


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class SourceWiringTests(unittest.TestCase):
    def test_migration_0009_depends_on_0008(self):
        migration = read("migrations", "0009_teacher_assignment.py")
        self.assertIn('"0008_indexes"', migration)
        self.assertIn("TeacherAssignment", migration)
        self.assertIn("edu_teacher_assignment_whole_unique", migration)

    def test_model_and_admin(self):
        models = read("models.py")
        self.assertIn("class TeacherAssignment", models)
        self.assertIn('related_name="eduassess_teacher_assignments"', models)
        self.assertIn("TeacherAssignmentAdmin", read("admin.py"))

    def test_urls_and_command(self):
        urls = read("urls.py")
        for name in ("bulk_generate", "verify_report",
                     "api_bulk_generate_comments", "api_verify_report"):
            self.assertIn(name, urls)
        command = read(
            "management", "commands", "bulk_generate_comments.py")
        self.assertIn("--dry-run", command)
        self.assertIn("--class-id", command)

    def test_verify_rate_limit_default(self):
        from eduassess_django import ratelimit

        self.assertEqual(
            ratelimit.rate_limit_for("EDUASSESS_RATE_LIMIT_VERIFY", {}),
            (20, 60),
        )

    def test_scope_setting_default_off_in_services(self):
        services = read("services.py")
        self.assertIn("EDUASSESS_ENFORCE_TEACHER_SCOPE", services)
        self.assertIn("def bulk_generate_comments", services)
        self.assertIn("def create_template_comment_suggestion", services)
        self.assertIn("def report_verification_code", services)


def _bootstrap_django():
    """Configure throwaway Django settings; return False to skip.

    Handles three cases: nothing configured yet (configure fully),
    the minimal throwaway settings from test_v10_compat (adapt them:
    sessions/templates/urlconf, in-memory DB), or a host project
    (skip live tests rather than touch a real database).
    """
    try:
        import django
        from django.conf import settings
    except ImportError:
        return False
    import sys
    import types

    from django.urls import include, path

    # Populated after django.setup(): include() imports the views,
    # which import models and need the app registry ready.
    urlconf = sys.modules.setdefault(
        "eduassess_v11_test_urls",
        types.ModuleType("eduassess_v11_test_urls"))

    if not settings.configured:
        settings.configure(
            DEBUG=False,
            SECRET_KEY="v11-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v11_test_urls",
            INSTALLED_APPS=[
                "django.contrib.contenttypes",
                "django.contrib.auth",
                "django.contrib.sessions",
                "django.contrib.messages",
                "eduassess_django",
            ],
            MIDDLEWARE=[
                "django.contrib.sessions.middleware.SessionMiddleware",
                "django.middleware.common.CommonMiddleware",
                "django.middleware.csrf.CsrfViewMiddleware",
                "django.contrib.auth.middleware.AuthenticationMiddleware",
                "django.contrib.messages.middleware.MessageMiddleware",
            ],
            TEMPLATES=[{
                "BACKEND": "django.template.backends.django.DjangoTemplates",
                "DIRS": [], "APP_DIRS": True,
                "OPTIONS": {"context_processors": [
                    "django.template.context_processors.request",
                    "django.contrib.auth.context_processors.auth",
                    "django.contrib.messages.context_processors.messages",
                ]},
            }],
            DATABASES={"default": {
                "ENGINE": "django.db.backends.sqlite3",
                "NAME": ":memory:",
            }},
            USE_TZ=True,
            STATIC_URL="/static/",
            # Throwaway test users only; keep the suite fast.
            PASSWORD_HASHERS=[
                "django.contrib.auth.hashers.MD5PasswordHasher"],
        )
    elif getattr(settings, "ROOT_URLCONF", "") == "eduassess_django.urls":
        # test_v10_compat's minimal throwaway settings: adapt in place.
        from django.template import engines
        from django.urls import clear_url_caches

        settings.ROOT_URLCONF = "eduassess_v11_test_urls"
        settings.SESSION_ENGINE = (
            "django.contrib.sessions.backends.signed_cookies"
        )
        settings.MIDDLEWARE = [
            "django.contrib.sessions.middleware.SessionMiddleware",
            "django.middleware.common.CommonMiddleware",
            "django.middleware.csrf.CsrfViewMiddleware",
            "django.contrib.auth.middleware.AuthenticationMiddleware",
            "django.contrib.messages.middleware.MessageMiddleware",
        ]
        settings.TEMPLATES = [{
            "BACKEND": "django.template.backends.django.DjangoTemplates",
            "DIRS": [], "APP_DIRS": True,
            "OPTIONS": {"context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ]},
        }]
        if not getattr(settings, "STATIC_URL", None):
            settings.STATIC_URL = "/static/"
        settings.PASSWORD_HASHERS = [
            "django.contrib.auth.hashers.MD5PasswordHasher"]
        engines._engines.clear()
        clear_url_caches()
    else:
        # A host project's settings: do not run live tests against it.
        db_name = settings.DATABASES.get("default", {}).get("NAME")
        if db_name != ":memory:":
            return False
    from django.apps import apps

    if not apps.ready:
        django.setup()
    if not hasattr(urlconf, "urlpatterns"):
        urlconf.urlpatterns = [
            path("eduassess/", include("eduassess_django.urls"))
        ]
        from django.urls import clear_url_caches

        clear_url_caches()
    from django.core.management import call_command

    call_command("migrate", run_syncdb=True, verbosity=0)
    return True


class LiveV11Tests(unittest.TestCase):
    """Live behaviour against an in-memory database (synthetic data)."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if not _bootstrap_django():
            raise unittest.SkipTest(
                "Django unavailable or host settings configured")

    def setUp(self):
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import Group
        from django.core.cache import cache
        from django.core.management import call_command
        from django.test import Client, override_settings

        from eduassess_django import services
        from eduassess_django.models import (
            CommentApproval, SchoolClass, Score, Student, Subject,
            TeacherAssignment,
        )

        self.services = services
        self.override_settings = override_settings
        call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        self.term, self.session = "Term 1", "2026/2027"
        self.class_a = SchoolClass.objects.create(
            name="JSS 1", academic_year=self.session)
        self.class_b = SchoolClass.objects.create(
            name="JSS 2", academic_year=self.session)
        self.maths = Subject.objects.create(name="Mathematics")
        self.english = Subject.objects.create(name="English")

        def student(sid, name, school_class, active=True, scores=True):
            row = Student.objects.create(
                student_id=sid, full_name=name,
                school_class=school_class, is_active=active)
            if scores:
                for subject, ca, exam in (
                        (self.maths, 32, 48), (self.english, 28, 42)):
                    Score.objects.create(
                        student=row, subject=subject, term=self.term,
                        session=self.session, ca_score=ca, exam_score=exam)
            return row

        self.s1 = student("S1", "Ada Synthetic", self.class_a)
        self.s2 = student("S2", "Bola Synthetic", self.class_a)
        self.s3 = student("S3", "Chidi Synthetic", self.class_b)
        self.s4 = student("S4", "Dara Synthetic", self.class_a, scores=False)
        self.s5 = student("S5", "Efe Synthetic", self.class_a, active=False)
        self.CommentApproval = CommentApproval

        user_model = get_user_model()
        self.teacher = user_model.objects.create_user(
            "teacher", password="pw", is_staff=True)
        self.subject_teacher = user_model.objects.create_user(
            "maths_teacher", password="pw", is_staff=True)
        self.approver = user_model.objects.create_user(
            "approver", password="pw", is_staff=True)
        group, _ = Group.objects.get_or_create(
            name=services.approver_group_name())
        self.approver.groups.add(group)
        self.admin = user_model.objects.create_superuser(
            "admin", password="pw")
        TeacherAssignment.objects.create(
            user=self.teacher, school_class=self.class_a)
        TeacherAssignment.objects.create(
            user=self.subject_teacher, school_class=self.class_a,
            subject=self.maths)
        self.client = Client()
        self.period = {"term": self.term, "session": self.session}

    # -- helpers ------------------------------------------------------
    def assertContains(self, response, text):
        self.assertEqual(response.status_code, 200)
        self.assertIn(text.encode(), response.content)

    def assertNotContains(self, response, text):
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(text.encode(), response.content)

    def url(self, name, **kwargs):
        from django.urls import reverse

        return reverse(f"eduassess:{name}", kwargs=kwargs or None)

    def login(self, user):
        self.client.force_login(user)

    def scope_on(self):
        return self.override_settings(EDUASSESS_ENFORCE_TEACHER_SCOPE=True)

    def approve(self, approval, user=None):
        return self.services.apply_comment_decision(
            approval, "approve", teacher=user or self.approver)

    # -- teacher scope --------------------------------------------------
    def test_scope_off_is_current_behaviour(self):
        self.login(self.teacher)
        response = self.client.get(self.url("results"), self.period)
        self.assertContains(response, "Chidi Synthetic")
        response = self.client.get(
            self.url("student_detail", pk=self.s3.pk), self.period)
        self.assertEqual(response.status_code, 200)

    def test_scope_on_filters_cohorts_and_403s_students(self):
        with self.scope_on():
            self.login(self.teacher)
            response = self.client.get(self.url("results"), self.period)
            self.assertContains(response, "Ada Synthetic")
            self.assertNotContains(response, "Chidi Synthetic")
            response = self.client.get(self.url("api_results"), self.period)
            ids = [r["student_id"] for r in response.json()["results"]]
            self.assertEqual(sorted(ids), ["S1", "S2", "S4", "S5"][:3])
            self.assertNotIn("S3", ids)
            response = self.client.get(self.url("broadsheet"), self.period)
            self.assertNotContains(response, "Chidi Synthetic")
            for name in ("student_detail", "report_card_html",
                         "report_card_pdf", "report_data", "transcript",
                         "guardian_links"):
                response = self.client.get(
                    self.url(name, pk=self.s3.pk), self.period)
                self.assertEqual(response.status_code, 403, name)
            response = self.client.post(
                self.url("generate_comment", pk=self.s3.pk),
                {**self.period, "source": "template"})
            self.assertEqual(response.status_code, 403)
            self.assertFalse(self.CommentApproval.objects.exists())
            # Decide on an unassigned student's comment: 403.
            approval = self.services.create_template_comment_suggestion(
                self.s3, term=self.term, session=self.session)
            response = self.client.post(
                self.url("approve_comment", approval_id=approval.pk))
            self.assertEqual(response.status_code, 403)
            approval.refresh_from_db()
            self.assertEqual(approval.status, "pending")
            # API generate + verify are scope-checked for staff too.
            response = self.client.post(
                self.url("api_generate_comment", pk=self.s3.pk),
                data={**self.period, "source": "template"},
                content_type="application/json")
            self.assertEqual(response.status_code, 403)
            response = self.client.post(
                self.url("api_verify_report"),
                data={"student_id": "S3", **self.period, "code": "EA-0000-0000-0000"},
                content_type="application/json")
            self.assertEqual(response.status_code, 403)
            # Bulk ZIP for an unassigned class contains no PDFs.
            response = self.client.post(self.url("bulk_report_zip"), {
                **self.period, "class_id": self.class_b.pk})
            self.assertEqual(response.status_code, 200)
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                self.assertEqual(
                    [n for n in archive.namelist()
                     if n.endswith(".pdf")], [])
            # Service-level bulk scope.
            with self.assertRaises(PermissionError):
                self.services.bulk_generate_comments(
                    self.class_b.pk, self.term, session=self.session,
                    source="template", actor=self.teacher)

    def test_approver_and_superuser_exempt(self):
        with self.scope_on():
            for user in (self.approver, self.admin):
                self.login(user)
                response = self.client.get(
                    self.url("student_detail", pk=self.s3.pk), self.period)
                self.assertEqual(response.status_code, 200)
                response = self.client.get(self.url("results"), self.period)
                self.assertContains(response, "Chidi Synthetic")

    def test_api_key_unaffected_by_scope(self):
        _row, raw = self.services.create_api_key("reader", "read")
        with self.scope_on():
            response = self.client.get(
                self.url("api_results"), self.period,
                HTTP_X_API_KEY=raw)
            ids = [r["student_id"] for r in response.json()["results"]]
            self.assertIn("S3", ids)

    def test_score_grid_subject_scope(self):
        with self.scope_on():
            self.login(self.subject_teacher)
            base = {**self.period, "class_id": self.class_a.pk}
            response = self.client.get(
                self.url("score_grid"),
                {**base, "subject_id": self.english.pk})
            self.assertEqual(response.status_code, 403)
            response = self.client.get(
                self.url("score_grid"),
                {**base, "subject_id": self.maths.pk})
            self.assertEqual(response.status_code, 200)
            response = self.client.get(
                self.url("score_grid"),
                {**self.period, "class_id": self.class_b.pk,
                 "subject_id": self.maths.pk})
            self.assertEqual(response.status_code, 403)
            # POSTing English scores as the Maths-only teacher: 403,
            # and the stored score is unchanged.
            response = self.client.post(self.url("score_grid"), {
                **self.period, "class_id": self.class_a.pk,
                "subject_id": self.english.pk,
                f"ca_{self.s1.pk}": "1", f"exam_{self.s1.pk}": "1",
            })
            self.assertEqual(response.status_code, 403)
            # Whole-class teacher may open English.
            self.login(self.teacher)
            response = self.client.get(
                self.url("score_grid"),
                {**base, "subject_id": self.english.pk})
            self.assertEqual(response.status_code, 200)

    def test_import_scope_rejects_and_imports_nothing(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from eduassess_django.models import Score, Student

        def upload(rows):
            text = (
                "student_id,name,class_name,subject,ca_score,exam_score,"
                "term,session\n" + "\n".join(rows) + "\n"
            )
            return SimpleUploadedFile(
                "scores.csv", text.encode(), content_type="text/csv")

        with self.scope_on():
            self.login(self.subject_teacher)
            response = self.client.post(self.url("csv_import"), {
                **self.period,
                "csv_file": upload([
                    f"S9,New Synthetic,JSS 1,English,20,30,"
                    f"{self.term},{self.session}",
                ]),
            })
            self.assertContains(response, "not assigned to you")
            self.assertFalse(Student.objects.filter(student_id="S9").exists())
            # Unassigned class for the whole-class teacher.
            self.login(self.teacher)
            response = self.client.post(self.url("csv_import"), {
                **self.period,
                "csv_file": upload([
                    f"S8,Other Synthetic,JSS 2,Mathematics,20,30,"
                    f"{self.term},{self.session}",
                ]),
            })
            self.assertContains(response, "nothing was imported")
            self.assertFalse(Student.objects.filter(student_id="S8").exists())
            # Assigned class + subjects import fine.
            response = self.client.post(self.url("csv_import"), {
                **self.period,
                "csv_file": upload([
                    f"S7,Ok Synthetic,JSS 1,English,20,30,"
                    f"{self.term},{self.session}",
                ]),
            })
            self.assertEqual(response.status_code, 302)
            self.assertTrue(Score.objects.filter(
                student__student_id="S7").exists())
            # The XLSX path shares the same service validation.
            from eduassess.models import Student as CoreStudent
            from eduassess.models import SubjectScore

            with self.assertRaises(ValueError):
                self.services.import_core_students(
                    [CoreStudent(
                        student_id="S6", name="Xlsx Synthetic",
                        class_name="JSS 1",
                        scores=[SubjectScore("English", 10, 10)],
                        term=self.term, session=self.session)],
                    actor=self.subject_teacher, source="xlsx")
            self.assertFalse(
                Student.objects.filter(student_id="S6").exists())

    # -- bulk generation --------------------------------------------------
    def test_bulk_dry_run_template_and_idempotent(self):
        from eduassess_django.models import AuditLog

        report = self.services.bulk_generate_comments(
            self.class_a.pk, self.term, session=self.session,
            source="template", dry_run=True)
        self.assertEqual(report["counts"]["eligible"], 2)
        self.assertEqual(report["counts"]["would_generate"], 2)
        reasons = {r["student_id"]: r["reason"] for r in report["skipped"]}
        self.assertIn("no scores", reasons["S4"])
        self.assertIn("inactive", reasons["S5"])
        self.assertFalse(self.CommentApproval.objects.exists())
        self.assertFalse(AuditLog.objects.exists())

        report = self.services.bulk_generate_comments(
            self.class_a.pk, self.term, session=self.session,
            source="template", actor=self.teacher)
        self.assertEqual(sorted(report["generated"]), ["S1", "S2"])
        approvals = list(self.CommentApproval.objects.all())
        self.assertEqual(len(approvals), 2)
        for approval in approvals:
            self.assertEqual(approval.status, "pending")
            self.assertEqual(approval.provider, "template")
            self.assertTrue(approval.prompt_version)
            self.assertIsNone(approval.total_tokens)
        # Idempotent re-run: everything skipped, nothing new.
        report = self.services.bulk_generate_comments(
            self.class_a.pk, self.term, session=self.session,
            source="template", actor=self.teacher)
        self.assertEqual(report["counts"]["generated"], 0)
        self.assertEqual(report["counts"]["eligible"], 0)
        self.assertEqual(self.CommentApproval.objects.count(), 2)
        # Rejected does not block regeneration.
        first = self.CommentApproval.objects.get(student=self.s1)
        self.services.apply_comment_decision(
            first, "reject", teacher=self.approver)
        report = self.services.bulk_generate_comments(
            self.class_a.pk, self.term, session=self.session,
            source="template", actor=self.teacher)
        self.assertEqual(report["generated"], ["S1"])

    def test_bulk_ai_mock_pending_only(self):
        report = self.services.bulk_generate_comments(
            self.class_a.pk, self.term, session=self.session,
            source="ai", actor=self.teacher)
        self.assertEqual(sorted(report["generated"]), ["S1", "S2"])
        for approval in self.CommentApproval.objects.all():
            self.assertEqual(approval.status, "pending")
            self.assertEqual(approval.provider, "mock")

    def test_bulk_monthly_cap_failure(self):
        from eduassess.ai import ENV_API_KEY, ENV_MODEL

        with self.override_settings(EDUASSESS_AI_MONTHLY_CALL_CAP=0):
            with unittest.mock.patch.dict(
                    os.environ, {ENV_API_KEY: "test-only-not-real", ENV_MODEL: "test-model"}):
                report = self.services.bulk_generate_comments(
                    self.class_a.pk, self.term, session=self.session,
                    source="ai", actor=self.teacher)
        self.assertEqual(report["counts"]["generated"], 0)
        self.assertEqual(report["counts"]["failed"], 2)
        self.assertTrue(all(
            row.get("code") == "monthly_cap_exceeded"
            for row in report["failed"]))
        self.assertFalse(self.CommentApproval.objects.exists())

    def test_bulk_page_api_and_command(self):
        from django.core.management import call_command

        self.login(self.teacher)
        response = self.client.post(self.url("bulk_generate"), {
            "school_class": self.class_a.pk, **self.period,
            "source": "template", "dry_run": "on",
        })
        self.assertContains(response, "Would generate: 2")
        self.assertFalse(self.CommentApproval.objects.exists())
        response = self.client.post(
            self.url("api_bulk_generate_comments"),
            data={"class_id": self.class_a.pk, **self.period,
                  "source": "template"},
            content_type="application/json")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["counts"]["generated"], 2)
        out = io.StringIO()
        call_command(
            "bulk_generate_comments", class_id=self.class_b.pk,
            term=self.term, session=self.session, source="template",
            dry_run=True, stdout=out)
        self.assertIn("1 would be generated", out.getvalue())
        # Scope: unassigned class is 403 on page and API.
        with self.scope_on():
            response = self.client.post(self.url("bulk_generate"), {
                "school_class": self.class_b.pk, **self.period,
                "source": "template",
            })
            self.assertEqual(response.status_code, 403)
            response = self.client.post(
                self.url("api_bulk_generate_comments"),
                data={"class_id": self.class_b.pk, **self.period,
                      "source": "template"},
                content_type="application/json")
            self.assertEqual(response.status_code, 403)

    # -- template single --------------------------------------------------
    def test_template_single_and_approval_gate(self):
        self.login(self.teacher)
        response = self.client.post(
            self.url("generate_comment", pk=self.s1.pk),
            {**self.period, "source": "template"})
        self.assertEqual(response.status_code, 302)
        approval = self.CommentApproval.objects.get(student=self.s1)
        self.assertEqual(approval.status, "pending")
        self.assertEqual(approval.provider, "template")
        # Pending template text must not print.
        response = self.client.get(
            self.url("report_card_html", pk=self.s1.pk), self.period)
        self.assertNotIn(
            approval.suggestion_text.split(".")[0].encode(),
            response.content)
        self.approve(approval)
        response = self.client.get(
            self.url("report_card_html", pk=self.s1.pk), self.period)
        self.assertIn(b"Template-generated", response.content)
        # API source=template.
        response = self.client.post(
            self.url("api_generate_comment", pk=self.s2.pk),
            data={**self.period, "source": "template"},
            content_type="application/json")
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json()["provider"], "template")
        self.assertEqual(response.json()["status"], "pending")

    def test_comment_templates_setting_validation(self):
        with self.override_settings(EDUASSESS_COMMENT_TEMPLATES={
                "excellent": "Superb synthetic progress."}):
            approval = self.services.create_template_comment_suggestion(
                self.s1, term=self.term, session=self.session)
            self.assertIn("Superb synthetic progress.",
                          approval.suggestion_text)
        with self.override_settings(EDUASSESS_COMMENT_TEMPLATES={
                "bogus": "Nope."}):
            with self.assertRaises(ValueError):
                self.services.create_template_comment_suggestion(
                    self.s2, term=self.term, session=self.session)

    # -- verification -------------------------------------------------------
    def _report_code(self, student=None):
        self.login(self.teacher)
        response = self.client.get(
            self.url("report_card_html", pk=(student or self.s1).pk),
            self.period)
        self.assertEqual(response.status_code, 200)
        match = CODE_RE.search(response.content.decode())
        self.assertIsNotNone(match, response.content[:500])
        return match.group(0)

    def test_verification_match_tamper_unknown(self):
        from eduassess_django.models import AuditLog

        code = self._report_code()
        response = self.client.post(self.url("verify_report"), {
            "student_id": "S1", **self.period, "code": code})
        self.assertContains(response, "<strong>Match</strong>")
        tampered = code[:-1] + ("0" if code[-1] != "0" else "1")
        response = self.client.post(self.url("verify_report"), {
            "student_id": "S1", **self.period, "code": tampered})
        self.assertContains(response, "<strong>No match</strong>")
        response = self.client.post(self.url("verify_report"), {
            "student_id": "NOPE", **self.period, "code": code})
        self.assertContains(response, "<strong>No match</strong>")
        response = self.client.post(
            self.url("api_verify_report"),
            data={"student_id": "S1", **self.period, "code": code},
            content_type="application/json")
        self.assertEqual(response.json()["match"], True)
        response = self.client.post(
            self.url("api_verify_report"),
            data={"student_id": "NOPE", **self.period, "code": code},
            content_type="application/json")
        self.assertEqual(response.json()["match"], False)
        # Audit records attempts but never the code value.
        details = " ".join(
            AuditLog.objects.filter(
                action="report_verification"
            ).values_list("detail", flat=True))
        self.assertIn("match", details)
        self.assertNotIn(code, details)
        # Scope: unassigned student is a clear 403 for staff.
        with self.scope_on():
            response = self.client.post(self.url("verify_report"), {
                "student_id": "S3", **self.period, "code": code})
            self.assertEqual(response.status_code, 403)

    def test_guardian_and_bulk_zip_carry_code(self):
        approval = self.services.create_template_comment_suggestion(
            self.s1, term=self.term, session=self.session)
        self.approve(approval)
        code = self._report_code()
        _row, token = self.services.issue_guardian_link(
            self.s1, self.term, self.session, 30, self.teacher, "Guardian")
        response = self.client.get(
            self.url("guardian_report", token=token))
        self.assertContains(response, code)
        response = self.client.get(
            self.url("guardian_report_pdf", token=token))
        self.assertIn(code.encode(), response.content)
        # Bulk ZIP PDF carries the same code.
        self.login(self.teacher)
        response = self.client.post(self.url("bulk_report_zip"), {
            **self.period, "class_id": self.class_a.pk})
        self.assertEqual(response.status_code, 200)
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            pdfs = [n for n in archive.namelist() if n.endswith(".pdf")]
            self.assertEqual(len(pdfs), 1)
            self.assertIn(code.encode(), archive.read(pdfs[0]))

    def test_verify_rate_limit(self):
        code = self._report_code()
        with self.override_settings(EDUASSESS_RATE_LIMIT_VERIFY="2/60"):
            statuses = []
            for _ in range(3):
                response = self.client.post(
                    self.url("api_verify_report"),
                    data={"student_id": "S1", **self.period, "code": code},
                    content_type="application/json")
                statuses.append(response.status_code)
            self.assertEqual(statuses, [200, 200, 429])

    def test_duplicate_whole_class_assignment_rejected(self):
        from django.db import IntegrityError

        from eduassess_django.models import TeacherAssignment

        with self.assertRaises(IntegrityError):
            TeacherAssignment.objects.create(
                user=self.teacher, school_class=self.class_a)

    def test_verification_secret_setting(self):
        default_code = self._report_code()
        with self.override_settings(
                EDUASSESS_VERIFICATION_SECRET="school-secret-test"):
            secret_code = self._report_code()
            self.assertNotEqual(secret_code, default_code)
            response = self.client.post(
                self.url("api_verify_report"),
                data={"student_id": "S1", **self.period,
                      "code": secret_code},
                content_type="application/json")
            self.assertEqual(response.json()["match"], True)
            response = self.client.post(
                self.url("api_verify_report"),
                data={"student_id": "S1", **self.period,
                      "code": default_code},
                content_type="application/json")
            self.assertEqual(response.json()["match"], False)

    # -- backup -------------------------------------------------------------
    def test_backup_teacher_assignments_and_old_backup(self):
        from eduassess_django.models import TeacherAssignment

        payload = self.services.export_backup()
        rows = payload["data"]["teacher_assignments"]
        self.assertEqual(len(rows), 2)
        self.assertIn(
            {"username": "maths_teacher", "class_name": "JSS 1",
             "class_academic_year": self.session,
             "subject_name": "Mathematics"}, rows)
        TeacherAssignment.objects.all().delete()
        report = self.services.import_backup(payload, dry_run=False)
        self.assertEqual(report["errors"], [])
        self.assertEqual(TeacherAssignment.objects.count(), 2)
        # Old backup without the section still restores.
        del payload["data"]["teacher_assignments"]
        report = self.services.import_backup(payload, dry_run=True)
        self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main()
