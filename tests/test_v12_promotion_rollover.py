"""v1.2 Django layer: promotion batch workflow + term rollover.

Source-level assertions run everywhere. Live tests bootstrap
throwaway in-memory settings (following ``test_v11_django``) and
drive the real services/views/commands with synthetic students and
scores only. The promotion/rollover pages are mounted by this
module's own test urlconf (the app urlconf wiring is separate), at
``/promotion-batch/`` and ``/term-rollover/``.

Dry-run honesty is asserted directly: preview and dry runs create no
draft decisions, records, registrations, revocations or audit rows.
"""
import io
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class SourceWiringTests(unittest.TestCase):
    def test_module_surface_and_dry_run_defaults(self):
        source = read("promotion_batch.py")
        for name in ("def promotion_preview", "def apply_promotion_batch",
                     "def term_rollover", "def promotion_batch_page",
                     "def term_rollover_page"):
            self.assertIn(name, source)
        self.assertIn("dry_run=True", source)
        self.assertIn("promotion_batch_applied", source)
        self.assertIn("term_rollover_applied", source)
        self.assertIn("services.finalize_promotion", source)
        self.assertIn("services.revoke_guardian_link", source)
        self.assertIn("staff_required", source)

    def test_templates_extend_base_with_csrf_and_labels(self):
        for name in ("promotion_batch.html", "term_rollover.html"):
            template = read("templates", "eduassess_django", name)
            self.assertIn(
                '{% extends "eduassess_django/base.html" %}', template)
            self.assertIn("{% csrf_token %}", template)
            self.assertIn("<label", template)
            self.assertIn('value="dry_run"', template)
            self.assertIn('value="apply"', template)

    def test_commands_require_username_to_apply(self):
        for name in ("promotion_batch.py", "term_rollover.py"):
            command = read("management", "commands", name)
            self.assertIn("--apply", command)
            self.assertIn("--dry-run", command)
            self.assertIn("--username", command)
        promotion = read("management", "commands", "promotion_batch.py")
        self.assertIn("--class-id", promotion)
        self.assertIn("--target-class-id", promotion)
        rollover = read("management", "commands", "term_rollover.py")
        self.assertIn("--from-term", rollover)
        self.assertIn("--to-term", rollover)
        self.assertIn("--archive-guardian-links", rollover)


def _bootstrap_django():
    """Configure throwaway Django settings; return False to skip.

    Mirrors ``test_v11_django``: configure fully when nothing is
    configured, adapt the minimal ``test_v10_compat`` settings, keep
    another module's throwaway in-memory settings (appending this
    module's two page routes to its urlconf), and skip against a
    host project's real database.
    """
    try:
        import django
        from django.conf import settings
    except ImportError:
        return False
    import sys
    import types

    from django.urls import include, path

    urlconf = sys.modules.setdefault(
        "eduassess_v12pr_test_urls",
        types.ModuleType("eduassess_v12pr_test_urls"))

    if not settings.configured:
        settings.configure(
            DEBUG=False,
            SECRET_KEY="v12pr-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v12pr_test_urls",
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
            PASSWORD_HASHERS=[
                "django.contrib.auth.hashers.MD5PasswordHasher"],
        )
    elif getattr(settings, "ROOT_URLCONF", "") == "eduassess_django.urls":
        from django.template import engines
        from django.urls import clear_url_caches

        settings.ROOT_URLCONF = "eduassess_v12pr_test_urls"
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
        db_name = settings.DATABASES.get("default", {}).get("NAME")
        if db_name != ":memory:":
            return False
    from django.apps import apps

    if not apps.ready:
        django.setup()
    from eduassess_django import promotion_batch as batch_views

    extra_paths = [
        path("promotion-batch/", batch_views.promotion_batch_page,
             name="promotion_batch_test"),
        path("term-rollover/", batch_views.term_rollover_page,
             name="term_rollover_test"),
    ]
    if not hasattr(urlconf, "urlpatterns"):
        urlconf.urlpatterns = [
            path("eduassess/", include("eduassess_django.urls")),
            *extra_paths,
        ]
    if settings.ROOT_URLCONF != "eduassess_v12pr_test_urls":
        # Another test module's throwaway urlconf: append our pages.
        import importlib

        from django.urls import clear_url_caches

        root = importlib.import_module(settings.ROOT_URLCONF)
        existing = {str(p.pattern) for p in root.urlpatterns}
        for extra in extra_paths:
            if str(extra.pattern) not in existing:
                root.urlpatterns.append(extra)
        clear_url_caches()
    from django.core.management import call_command

    call_command("migrate", run_syncdb=True, verbosity=0)
    return True


class LivePromotionRolloverTests(unittest.TestCase):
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

        from eduassess_django import promotion_batch, services
        from eduassess_django.models import (
            AuditLog, GuardianAccessLink, PromotionDecision,
            PromotionRecord, SchoolClass, Score, Student, Subject,
            StudentSubjectRegistration, TeacherAssignment,
        )

        self.batch = promotion_batch
        self.services = services
        self.override_settings = override_settings
        self.AuditLog = AuditLog
        self.GuardianAccessLink = GuardianAccessLink
        self.PromotionDecision = PromotionDecision
        self.PromotionRecord = PromotionRecord
        self.Registration = StudentSubjectRegistration
        call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        self.term, self.session = "Term 3", "2026/2027"
        self.next_term, self.next_session = "Term 1", "2027/2028"
        self.class_a = SchoolClass.objects.create(
            name="JSS 1", academic_year=self.session)
        self.class_b = SchoolClass.objects.create(
            name="JSS 2", academic_year=self.next_session)
        self.class_c = SchoolClass.objects.create(
            name="JSS 3", academic_year=self.session)
        self.maths = Subject.objects.create(name="Mathematics")
        self.english = Subject.objects.create(name="English")
        self.art = Subject.objects.create(name="Art")

        def student(sid, name, school_class, total=None, active=True):
            row = Student.objects.create(
                student_id=sid, full_name=name,
                school_class=school_class, is_active=active)
            if total is not None:
                # ca_max 40 / exam_max 60 with default weights: the
                # weighted total equals ca + exam.
                for subject in (self.maths, self.english):
                    Score.objects.create(
                        student=row, subject=subject, term=self.term,
                        session=self.session,
                        ca_score=total * 0.4, exam_score=total * 0.6)
            return row

        self.promoted = student("P1", "Ada Synthetic", self.class_a, 80)
        self.not_promoted = student(
            "P2", "Bola Synthetic", self.class_a, 20)
        self.review = student("P3", "Chidi Synthetic", self.class_a)
        self.inactive = student(
            "P4", "Dara Synthetic", self.class_a, 90, active=False)
        self.other = student("P5", "Efe Synthetic", self.class_c, 80)

        user_model = get_user_model()
        self.approver = user_model.objects.create_user(
            "approver", password="test-only", is_staff=True)
        group, _ = Group.objects.get_or_create(
            name=services.approver_group_name())
        self.approver.groups.add(group)
        self.teacher = user_model.objects.create_user(
            "teacher", password="test-only", is_staff=True)
        self.outsider = user_model.objects.create_user(
            "outsider", password="test-only", is_staff=True)
        TeacherAssignment.objects.create(
            user=self.teacher, school_class=self.class_a)
        TeacherAssignment.objects.create(
            user=self.outsider, school_class=self.class_c)
        self.client = Client()

    # -- helpers ------------------------------------------------------
    def preview(self, actor=None):
        return self.batch.promotion_preview(
            self.class_a, self.term, self.session,
            actor=actor or self.approver)

    def apply(self, actor=None, overrides=None, dry_run=False):
        return self.batch.apply_promotion_batch(
            self.class_a, self.term, self.session, self.class_b,
            actor=actor or self.approver, overrides=overrides,
            dry_run=dry_run)

    def write_counts(self):
        return (
            self.PromotionDecision.objects.count(),
            self.PromotionRecord.objects.count(),
            self.AuditLog.objects.count(),
            self.Registration.objects.count(),
        )

    def scope_on(self):
        return self.override_settings(
            EDUASSESS_ENFORCE_TEACHER_SCOPE=True)

    def make_registrations(self):
        for student, subject, elective in (
                (self.promoted, self.maths, False),
                (self.promoted, self.english, False),
                (self.promoted, self.art, True),
                (self.not_promoted, self.maths, False)):
            self.Registration.objects.create(
                student=student, subject=subject, term=self.term,
                session=self.session, is_elective=elective)
        # One already present in the destination period.
        self.Registration.objects.create(
            student=self.not_promoted, subject=self.maths,
            term=self.next_term, session=self.next_session)

    def rollover(self, dry_run=True, archive=False, actor=None):
        return self.batch.term_rollover(
            self.term, self.session, self.next_term, self.next_session,
            actor=actor or self.approver,
            archive_guardian_links=archive, dry_run=dry_run)

    # -- promotion preview / dry run ----------------------------------
    def test_preview_decisions_reasons_and_writes_nothing(self):
        before = self.write_counts()
        rows = {row["student_id"]: row for row in self.preview()}
        self.assertEqual(sorted(rows), ["P1", "P2", "P3"])
        self.assertEqual(rows["P1"]["engine_decision"], "promoted")
        self.assertEqual(rows["P1"]["average"], 80.0)
        self.assertEqual(rows["P1"]["failed_subjects"], [])
        self.assertTrue(rows["P1"]["reasons"])
        self.assertEqual(rows["P2"]["engine_decision"], "not_promoted")
        self.assertEqual(rows["P2"]["average"], 20.0)
        self.assertEqual(
            sorted(rows["P2"]["failed_subjects"]),
            ["English", "Mathematics"])
        self.assertEqual(rows["P3"]["engine_decision"], "review")
        self.assertIsNone(rows["P3"]["average"])
        for row in rows.values():
            self.assertFalse(row["finalized"])
            self.assertFalse(row["already_applied"])
        self.assertEqual(self.write_counts(), before)

    def test_dry_run_apply_writes_nothing(self):
        before = self.write_counts()
        report = self.apply(dry_run=True)
        self.assertTrue(report["dry_run"])
        self.assertEqual(report["counts"]["would_apply"], 2)
        self.assertEqual(report["counts"]["applied"], 0)
        self.assertEqual(report["counts"]["promoted"], 1)
        self.assertEqual(report["counts"]["not_promoted"], 1)
        self.assertEqual(report["counts"]["skipped_review"], 1)
        self.assertIsNone(report["finalize_refusal"])
        self.assertEqual(self.write_counts(), before)
        self.promoted.refresh_from_db()
        self.assertEqual(self.promoted.school_class, self.class_a)
        # Anonymous dry run still previews but names the refusal.
        anonymous = self.batch.apply_promotion_batch(
            self.class_a, self.term, self.session, self.class_b,
            actor=None, dry_run=True)
        self.assertIn(
            "authentication required", anonymous["finalize_refusal"])

    # -- promotion apply ------------------------------------------------
    def test_apply_moves_promoted_only_and_records(self):
        report = self.apply()
        self.assertEqual(report["counts"]["applied"], 2)
        self.assertEqual(report["counts"]["skipped_review"], 1)
        self.promoted.refresh_from_db()
        self.not_promoted.refresh_from_db()
        self.review.refresh_from_db()
        self.assertEqual(self.promoted.school_class, self.class_b)
        self.assertEqual(self.not_promoted.school_class, self.class_a)
        self.assertEqual(self.review.school_class, self.class_a)
        records = {
            r.student.student_id: r
            for r in self.PromotionRecord.objects.all()
        }
        self.assertEqual(sorted(records), ["P1", "P2"])
        self.assertEqual(records["P1"].decision, "promoted")
        self.assertEqual(records["P1"].engine_decision, "promoted")
        self.assertFalse(records["P1"].overridden)
        self.assertEqual(records["P1"].override_reason, "")
        self.assertEqual(records["P1"].from_class, self.class_a)
        self.assertEqual(records["P1"].to_class, self.class_b)
        self.assertEqual(records["P1"].applied_by, self.approver)
        self.assertEqual(records["P2"].decision, "not_promoted")
        self.assertEqual(records["P2"].to_class, self.class_a)
        decisions = {
            d.student.student_id: d
            for d in self.PromotionDecision.objects.all()
        }
        self.assertTrue(decisions["P1"].finalized)
        self.assertTrue(decisions["P2"].finalized)
        self.assertNotIn("P3", decisions)  # review skipped, not drafted
        self.assertTrue(self.AuditLog.objects.filter(
            action="promotion_batch_applied").exists())

    def test_override_requires_reason_and_is_recorded(self):
        with self.assertRaises(ValueError) as caught:
            self.apply(overrides={
                self.review.pk: {"decision": "promoted", "reason": ""},
                self.not_promoted.pk: {"decision": "promoted"},
            })
        message = str(caught.exception)
        self.assertIn("Chidi Synthetic (P3)", message)
        self.assertIn("Bola Synthetic (P2)", message)
        self.assertEqual(self.PromotionRecord.objects.count(), 0)

        report = self.apply(overrides={
            self.review.pk: {
                "decision": "not_promoted",
                "reason": "No scores recorded; repeat the term.",
            },
            "P2": {  # school student_id keys are accepted too
                "decision": "promoted",
                "reason": "Passed the resit assessment.",
            },
        })
        self.assertEqual(report["counts"]["applied"], 3)
        self.assertEqual(report["counts"]["overridden"], 2)
        self.assertEqual(report["counts"]["skipped_review"], 0)
        records = {
            r.student.student_id: r
            for r in self.PromotionRecord.objects.all()
        }
        self.assertEqual(records["P3"].engine_decision, "review")
        self.assertEqual(records["P3"].decision, "not_promoted")
        self.assertTrue(records["P3"].overridden)
        self.assertEqual(
            records["P3"].override_reason,
            "No scores recorded; repeat the term.")
        self.assertEqual(records["P2"].engine_decision, "not_promoted")
        self.assertEqual(records["P2"].decision, "promoted")
        self.assertTrue(records["P2"].overridden)
        self.not_promoted.refresh_from_db()
        self.assertEqual(self.not_promoted.school_class, self.class_b)
        decision = self.PromotionDecision.objects.get(
            student=self.review)
        self.assertTrue(decision.finalized)
        self.assertEqual(decision.decision, "not_promoted")

    def test_reapply_is_idempotent_and_never_moves_twice(self):
        self.apply()
        # Someone later moves the promoted student elsewhere; a
        # re-apply must not move them again.
        self.promoted.school_class = self.class_c
        self.promoted.save(update_fields=["school_class"])
        report = self.batch.apply_promotion_batch(
            self.class_a, self.term, self.session, self.class_b,
            actor=self.approver, dry_run=False)
        # Promoted student left the class; the rest are recorded or
        # still in review, so nothing applies again.
        self.assertEqual(report["counts"]["applied"], 0)
        self.assertEqual(
            report["counts"]["skipped_already_applied"], 1)
        self.assertEqual(self.PromotionRecord.objects.count(), 2)
        self.promoted.refresh_from_db()
        self.assertEqual(self.promoted.school_class, self.class_c)
        rows = {row["student_id"]: row for row in self.preview()}
        self.assertTrue(rows["P2"]["already_applied"])
        self.assertTrue(rows["P2"]["finalized"])

    def test_finalize_gate_refuses_non_approver(self):
        with self.override_settings(
                EDUASSESS_REQUIRE_APPROVER_GROUP=True):
            with self.assertRaises(PermissionError):
                self.apply(actor=self.teacher)
            self.assertEqual(self.PromotionRecord.objects.count(), 0)
            self.assertEqual(self.PromotionDecision.objects.count(), 0)
            report = self.apply(actor=self.teacher, dry_run=True)
            self.assertIn("group", report["finalize_refusal"])

    # -- term rollover ---------------------------------------------------
    def test_rollover_dry_run_counts_and_writes_nothing(self):
        self.make_registrations()
        for student in (self.promoted, self.not_promoted):
            self.services.issue_guardian_link(
                student, term=self.term, session=self.session,
                actor=self.approver)
        before = self.write_counts()
        report = self.rollover(dry_run=True, archive=True)
        counts = report["counts"]
        self.assertEqual(counts["classes"], 3)
        self.assertEqual(counts["active_students"], 4)
        self.assertEqual(counts["registrations_from"], 4)
        self.assertEqual(counts["registrations_to_copy"], 3)
        self.assertEqual(counts["registrations_already_present"], 1)
        self.assertEqual(counts["registrations_created"], 0)
        self.assertEqual(counts["guardian_links_from_active"], 2)
        self.assertEqual(counts["guardian_links_to_revoke"], 2)
        self.assertEqual(counts["guardian_links_revoked"], 0)
        self.assertEqual(self.write_counts(), before)
        self.assertFalse(self.GuardianAccessLink.objects.filter(
            revoked_at__isnull=False).exists())

    def test_rollover_apply_copies_idempotently_archive_optional(self):
        self.make_registrations()
        for student in (self.promoted, self.not_promoted):
            self.services.issue_guardian_link(
                student, term=self.term, session=self.session,
                actor=self.approver)
        report = self.rollover(dry_run=False, archive=False)
        self.assertEqual(report["counts"]["registrations_created"], 3)
        self.assertEqual(report["counts"]["registrations_existing"], 1)
        self.assertEqual(report["counts"]["guardian_links_revoked"], 0)
        destination = self.Registration.objects.filter(
            term=self.next_term, session=self.next_session)
        self.assertEqual(destination.count(), 4)
        elective = destination.get(
            student=self.promoted, subject=self.art)
        self.assertTrue(elective.is_elective)
        self.assertFalse(self.GuardianAccessLink.objects.filter(
            revoked_at__isnull=False).exists())
        self.assertTrue(self.AuditLog.objects.filter(
            action="term_rollover_applied").exists())
        # Classes reused, students unmoved.
        self.promoted.refresh_from_db()
        self.assertEqual(self.promoted.school_class, self.class_a)

        again = self.rollover(dry_run=False, archive=True)
        self.assertEqual(again["counts"]["registrations_created"], 0)
        self.assertEqual(again["counts"]["registrations_existing"], 4)
        self.assertEqual(again["counts"]["guardian_links_revoked"], 2)
        self.assertEqual(destination.count(), 4)
        self.assertEqual(self.GuardianAccessLink.objects.filter(
            revoked_at__isnull=False).count(), 2)

    def test_rollover_same_period_refused(self):
        with self.assertRaises(ValueError):
            self.batch.term_rollover(
                self.term, self.session, self.term, self.session,
                actor=self.approver, dry_run=True)

    # -- teacher scope ---------------------------------------------------
    def test_scope_refusals(self):
        with self.scope_on():
            rows = self.preview(actor=self.teacher)
            self.assertEqual(len(rows), 3)
            with self.assertRaises(PermissionError):
                self.preview(actor=self.outsider)
            with self.assertRaises(PermissionError):
                self.batch.apply_promotion_batch(
                    self.class_a, self.term, self.session, self.class_b,
                    actor=self.outsider, dry_run=True)
            with self.assertRaises(PermissionError):
                self.rollover(dry_run=True, actor=self.teacher)
            # Approvers are exempt from scope.
            self.assertEqual(
                self.rollover(dry_run=True)["counts"]["classes"], 3)
            self.client.force_login(self.outsider)
            response = self.client.get("/promotion-batch/", {
                "school_class": self.class_a.pk,
                "term": self.term, "session": self.session})
            self.assertEqual(response.status_code, 403)
            self.client.force_login(self.teacher)
            response = self.client.get("/term-rollover/")
            self.assertEqual(response.status_code, 403)
            self.client.force_login(self.approver)
            response = self.client.get("/term-rollover/")
            self.assertEqual(response.status_code, 200)

    # -- pages -------------------------------------------------------------
    def test_promotion_batch_page_preview_dry_run_and_apply(self):
        self.client.force_login(self.approver)
        response = self.client.get("/promotion-batch/", {
            "school_class": self.class_a.pk,
            "term": self.term, "session": self.session})
        self.assertEqual(response.status_code, 200)
        for text in ("Ada Synthetic", "promoted", "not_promoted",
                     "review", "Dry-run preview",
                     "Apply promotion batch"):
            self.assertIn(text.encode(), response.content)
        before = self.write_counts()
        post = {
            "school_class": self.class_a.pk,
            "target_class": self.class_b.pk,
            "term": self.term, "session": self.session,
            "action": "dry_run",
        }
        response = self.client.post("/promotion-batch/", post)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Dry run", response.content)
        self.assertEqual(self.write_counts(), before)
        post["action"] = "apply"
        post[f"override_decision_{self.review.pk}"] = "not_promoted"
        post[f"override_reason_{self.review.pk}"] = (
            "No scores recorded; repeat the term.")
        response = self.client.post("/promotion-batch/", post)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Applied", response.content)
        self.promoted.refresh_from_db()
        self.assertEqual(self.promoted.school_class, self.class_b)
        self.assertEqual(self.PromotionRecord.objects.count(), 3)

    def test_term_rollover_page_dry_run_and_apply(self):
        self.make_registrations()
        self.client.force_login(self.approver)
        response = self.client.get("/term-rollover/")
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Term rollover", response.content)
        post = {
            "from_term": self.term, "from_session": self.session,
            "to_term": self.next_term, "to_session": self.next_session,
            "copy_registrations": "1", "action": "dry_run",
        }
        before = self.Registration.objects.count()
        response = self.client.post("/term-rollover/", post)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Dry run", response.content)
        self.assertEqual(self.Registration.objects.count(), before)
        post["action"] = "apply"
        response = self.client.post("/term-rollover/", post)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Rollover applied", response.content)
        self.assertEqual(self.Registration.objects.filter(
            term=self.next_term, session=self.next_session).count(), 4)

    def test_pages_require_staff(self):
        response = self.client.get("/promotion-batch/")
        self.assertEqual(response.status_code, 302)  # login redirect
        response = self.client.get("/term-rollover/")
        self.assertEqual(response.status_code, 302)

    # -- management commands ---------------------------------------------
    def test_promotion_batch_command(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        out = io.StringIO()
        call_command(
            "promotion_batch", class_id=self.class_a.pk,
            target_class_id=self.class_b.pk, term=self.term,
            session=self.session, stdout=out)
        self.assertIn("Dry run", out.getvalue())
        self.assertEqual(self.PromotionRecord.objects.count(), 0)
        with self.assertRaises(CommandError):
            call_command(
                "promotion_batch", class_id=self.class_a.pk,
                target_class_id=self.class_b.pk, term=self.term,
                session=self.session, apply=True, stdout=io.StringIO())
        with self.assertRaises(CommandError):
            call_command(
                "promotion_batch", class_id=self.class_a.pk,
                target_class_id=self.class_b.pk, term=self.term,
                session=self.session, apply=True,
                username="nobody-synthetic", stdout=io.StringIO())
        out = io.StringIO()
        call_command(
            "promotion_batch", class_id=self.class_a.pk,
            target_class_id=self.class_b.pk, term=self.term,
            session=self.session, apply=True, username="approver",
            stdout=out)
        self.assertIn("2 applied", out.getvalue())
        self.promoted.refresh_from_db()
        self.assertEqual(self.promoted.school_class, self.class_b)

    def test_term_rollover_command(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError

        self.make_registrations()
        out = io.StringIO()
        call_command(
            "term_rollover", from_term=self.term,
            from_session=self.session, to_term=self.next_term,
            to_session=self.next_session, stdout=out)
        self.assertIn("Dry run", out.getvalue())
        self.assertEqual(self.Registration.objects.filter(
            term=self.next_term, session=self.next_session).count(), 1)
        with self.assertRaises(CommandError):
            call_command(
                "term_rollover", from_term=self.term,
                from_session=self.session, to_term=self.next_term,
                to_session=self.next_session, apply=True,
                stdout=io.StringIO())
        out = io.StringIO()
        call_command(
            "term_rollover", from_term=self.term,
            from_session=self.session, to_term=self.next_term,
            to_session=self.next_session, apply=True,
            username="approver", stdout=out)
        self.assertIn("3 registration(s) copied", out.getvalue())
        self.assertEqual(self.Registration.objects.filter(
            term=self.next_term, session=self.next_session).count(), 4)
