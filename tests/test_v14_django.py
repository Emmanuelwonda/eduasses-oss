"""v1.4 Django layer (part A): guardian portal, releases, announcements.

Source-level assertions run everywhere (the pattern of
``test_v13_django``). Live tests run when Django is installed: they
bootstrap throwaway in-memory settings and drive the real
portal/views/services with synthetic data only. The live urlconf
uses the real ``eduassess_django.urls`` when it imports, falling
back to a self-contained stub (real v1.4 portal/guardian views +
dummy routes for the base-template nav names); source tests assert
the real ``urls.py`` names separately. No AI provider is involved.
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
            "class GuardianProfile", "class ReportRelease",
            "class Announcement", "eduassess_guardian_profile",
            "release_at", "outbox_recorded_at", "audience_label",
        ):
            self.assertIn(name, models)
        migration = read(
            "migrations", "0012_v14_guardian_release_announcements.py"
        )
        for name in (
            "GuardianProfile", "ReportRelease", "Announcement",
            "0011_v13_moderation",
        ):
            self.assertIn(name, migration)

    def test_portal_module_surface(self):
        source = read("portal.py")
        for name in (
            "def guardian_profile_for", "def is_released",
            "def set_report_release", "def link_guardian",
            "def announcements_for_guardian",
            "def announcements_for_staff",
            "def record_due_announcements", "def save_announcement",
            "def portal_home", "def portal_student",
            "def portal_report", "def portal_transcript",
            "def portal_attendance", "def portal_logout",
            "def guardian_admin", "def report_releases",
            "def announcements_page", "guardian_required",
            "staff_required", "recorded",
            "guardian_profile_linked", "report_unreleased",
            "announcement_published",
        ):
            self.assertIn(name, source)

    def test_urls_admin_nav_and_dashboard(self):
        urls = read("urls.py")
        for name in (
            "guardian_admin", "report_releases", "announcements",
            "comment_analytics", "portal_home", "portal_logout",
            "portal_student", "portal_report", "portal_transcript",
            "portal_attendance", "comment_analytics_views",
            "comment_quality_page",
        ):
            self.assertIn(name, urls)
        admin = read("admin.py")
        for name in (
            "GuardianProfileAdmin", "ReportReleaseAdmin",
            "AnnouncementAdmin",
        ):
            self.assertIn(name, admin)
        # Regression guard (v1.3 lesson): registered models imported.
        imports = admin.split(")", 1)[0]
        for name in ("GuardianProfile", "ReportRelease", "Announcement"):
            self.assertIn(name, imports)
        base = read("templates", "eduassess_django", "base.html")
        for name in (
            "guardian_admin", "report_releases", "announcements",
            "comment_analytics", "portal_home",
        ):
            self.assertIn(f"eduassess:{name}", base)
        dashboard = read(
            "templates", "eduassess_django", "dashboard.html"
        )
        self.assertIn("portal_announcements.html", dashboard)

    def test_templates_extend_base_with_csrf_and_labels(self):
        for template in (
            "portal_home.html", "portal_student.html",
            "portal_report.html", "portal_transcript.html",
            "portal_attendance.html", "portal_not_available.html",
            "guardian_admin.html", "report_releases.html",
            "announcements.html",
        ):
            source = read("templates", "eduassess_django", template)
            self.assertIn(
                '{% extends "eduassess_django/base.html" %}', source
            )
        for template in (
            "portal_home.html", "guardian_admin.html",
            "report_releases.html", "announcements.html",
        ):
            source = read("templates", "eduassess_django", template)
            self.assertIn("{% csrf_token %}", source)
        for template in (
            "guardian_admin.html", "report_releases.html",
            "announcements.html",
        ):
            source = read("templates", "eduassess_django", template)
            self.assertIn("<label", source)

    def test_views_release_gate_and_backup_sections(self):
        views = read("views.py")
        self.assertIn("portal.is_released", views)
        self.assertIn("announcements_for_staff", views)
        services = read("services.py")
        for name in (
            '"guardian_profiles"', '"report_releases"',
            '"announcements"', "student_ids",
        ):
            self.assertIn(name, services)


_PREVIOUS_ROOT_URLCONF = None


def _bootstrap_django():
    """Configure throwaway Django settings; return False to skip.

    Mirrors ``test_v13_django``: configure fully when nothing is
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
        "eduassess_v14_test_urls",
        types.ModuleType("eduassess_v14_test_urls"))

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
            SECRET_KEY="v14-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v14_test_urls",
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
        settings.ROOT_URLCONF = "eduassess_v14_test_urls"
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

        from eduassess_django import portal, views

        def stub(request, *args, **kwargs):
            return HttpResponse("stub")

        patterns = [
            path("guardian-admin/", portal.guardian_admin,
                 name="guardian_admin"),
            path("report-releases/", portal.report_releases,
                 name="report_releases"),
            path("announcements/", portal.announcements_page,
                 name="announcements"),
            path("comment-analytics/", stub, name="comment_analytics"),
            path("portal/", portal.portal_home, name="portal_home"),
            path("portal/logout/", portal.portal_logout,
                 name="portal_logout"),
            path("portal/students/<int:pk>/", portal.portal_student,
                 name="portal_student"),
            path("portal/students/<int:pk>/report/",
                 portal.portal_report, name="portal_report"),
            path("portal/students/<int:pk>/transcript/",
                 portal.portal_transcript, name="portal_transcript"),
            path("portal/students/<int:pk>/attendance/",
                 portal.portal_attendance, name="portal_attendance"),
            path("guardian/<str:token>/", views.guardian_report,
                 name="guardian_report"),
            path("guardian/<str:token>/report.pdf",
                 views.guardian_report_pdf, name="guardian_report_pdf"),
            path("students/<int:pk>/report/", views.report_card_html,
                 name="report_card_html"),
            path("dashboard/", views.dashboard, name="dashboard"),
            path("", stub, name="results"),
        ]
        for name in (
            "broadsheet", "analytics", "score_grid", "bulk_generate",
            "verify_report", "attendance_register",
            "subject_registration", "moderation", "awards",
            "grade_simulator", "class_comparison", "promotion_batch",
            "term_rollover", "csv_import", "audit_log", "backup",
            "school_settings", "outbox", "api_keys",
        ):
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


class LiveV14Tests(unittest.TestCase):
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
        from django.test import Client
        from django.utils import timezone

        from eduassess_django import portal, services
        from eduassess_django.models import (
            Announcement, Attendance, AttendanceRecord, AuditLog,
            CommentApproval, GuardianProfile, NotificationOutbox,
            ReportRelease, SchoolClass, Score, Student, Subject,
        )

        self.portal = portal
        self.services = services
        self.timezone = timezone
        self.Announcement = Announcement
        self.AuditLog = AuditLog
        self.GuardianProfile = GuardianProfile
        self.NotificationOutbox = NotificationOutbox
        self.ReportRelease = ReportRelease
        self.Student = Student
        self.user_model = get_user_model()
        self.Client = Client
        call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        self.term, self.session = "Term 2", "2026/2027"
        self.class_a = SchoolClass.objects.create(
            name="JSS 1", academic_year=self.session)
        self.class_b = SchoolClass.objects.create(
            name="JSS 2", academic_year=self.session)
        self.maths = Subject.objects.create(name="Mathematics")
        self.english = Subject.objects.create(name="English")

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

        # Ada Term 2: 90 + 70 (avg 80); Term 1: 60 + 50 (avg 55).
        self.child1 = student("S1", "Ada Synthetic", self.class_a, {
            "Term 2": [(self.maths, 36, 54), (self.english, 28, 42)],
            "Term 1": [(self.maths, 24, 36), (self.english, 20, 30)],
        })
        self.child2 = student("S2", "Bola Synthetic", self.class_a, {
            "Term 2": [(self.maths, 20, 30), (self.english, 16, 24)],
        })
        self.other = student("S3", "Chidi Synthetic", self.class_b, {
            "Term 2": [(self.maths, 32, 48)],
        })
        self.no_class = student("S4", "Dara Synthetic", None, {
            "Term 2": [(self.maths, 20, 30)],
        })
        CommentApproval.objects.create(
            student=self.child1, term=self.term, session=self.session,
            suggestion_text="Draft synthetic.",
            approved_text="Ada approved comment synthetic.",
            status=CommentApproval.Status.APPROVED)
        CommentApproval.objects.create(
            student=self.child2, term=self.term, session=self.session,
            suggestion_text="Bola pending secret synthetic.",
            status=CommentApproval.Status.PENDING)
        Attendance.objects.create(
            student=self.child1, term=self.term, session=self.session,
            days_present=51, days_absent=4, total_days=55)
        Attendance.objects.create(
            student=self.child1, term="Term 1", session=self.session,
            days_present=40, days_absent=10, total_days=50)
        for day, status, term in (
            (datetime.date(2027, 1, 5), "present", "Term 2"),
            (datetime.date(2027, 1, 6), "late", "Term 2"),
            (datetime.date(2026, 10, 5), "present", "Term 1"),
        ):
            AttendanceRecord.objects.create(
                student=self.child1, date=day, term=term,
                session=self.session, status=status)

        self.staff = self.user_model.objects.create_user(
            "staff", password="x", is_staff=True)
        self.guardian = self.user_model.objects.create_user(
            "guardian", password="x")
        self.profile = GuardianProfile.objects.create(
            user=self.guardian)
        self.profile.students.set([self.child1, self.child2])
        self.guardian_other = self.user_model.objects.create_user(
            "guardian2", password="x")
        other_profile = GuardianProfile.objects.create(
            user=self.guardian_other)
        other_profile.students.set([self.other])
        self.staff_guardian = self.user_model.objects.create_user(
            "staffguardian", password="x", is_staff=True)
        staff_profile = GuardianProfile.objects.create(
            user=self.staff_guardian)
        staff_profile.students.set([self.child1])
        self.plain = self.user_model.objects.create_user(
            "plain", password="x")
        self.new_user = self.user_model.objects.create_user(
            "newguardian", password="x")
        self.client = Client()
        self.period = {"term": self.term, "session": self.session}

    # -- helpers ------------------------------------------------------
    def url(self, name, **kwargs):
        from django.urls import reverse

        return reverse(f"eduassess:{name}", kwargs=kwargs or None)

    def content(self, response):
        return response.content.decode("utf-8", "replace")

    def assertContains(self, response, text, status_code=200):
        self.assertEqual(response.status_code, status_code)
        self.assertIn(text, self.content(response))

    def assertNotContains(self, response, text, status_code=200):
        self.assertEqual(response.status_code, status_code)
        self.assertNotIn(text, self.content(response))

    def future(self, hours=24):
        return self.timezone.now() + datetime.timedelta(hours=hours)

    def past(self, hours=24):
        return self.timezone.now() - datetime.timedelta(hours=hours)

    def form_dt(self, moment):
        return self.timezone.localtime(moment).strftime(
            "%Y-%m-%dT%H:%M")

    def make_announcement(self, title, audience="all", school_class=None,
                          publish_at=None, expires_at=None, actor=None):
        return self.portal.save_announcement(
            {
                "title": title,
                "body": f"Body of {title} (synthetic).",
                "audience": audience,
                "school_class": school_class,
                "publish_at": publish_at or self.past(1),
                "expires_at": expires_at,
            },
            actor=actor if actor is not None else self.staff,
        )

    # -- portal access and isolation ----------------------------------
    def test_portal_lists_only_own_children(self):
        self.client.force_login(self.guardian)
        response = self.client.get(self.url("portal_home"))
        self.assertContains(response, "Ada Synthetic")
        self.assertContains(response, "Bola Synthetic")
        self.assertNotContains(response, "Chidi Synthetic")

    def test_other_child_is_404_on_every_portal_route(self):
        self.client.force_login(self.guardian)
        for name in ("portal_student", "portal_report",
                     "portal_transcript", "portal_attendance"):
            response = self.client.get(
                self.url(name, pk=self.other.pk), self.period)
            self.assertEqual(response.status_code, 404, name)
            self.assertNotContains(
                response, "Chidi Synthetic", status_code=404)
        # Nonexistent students look exactly the same.
        response = self.client.get(
            self.url("portal_student", pk=999999))
        self.assertEqual(response.status_code, 404)

    def test_anonymous_redirects_to_host_login(self):
        response = self.client.get(self.url("portal_home"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            response["Location"].startswith("/accounts/login/"))

    def test_user_without_profile_is_forbidden(self):
        self.client.force_login(self.plain)
        self.assertEqual(
            self.client.get(self.url("portal_home")).status_code, 403)
        # Staff without a profile have no children to show either.
        self.client.force_login(self.staff)
        self.assertEqual(
            self.client.get(self.url("portal_home")).status_code, 403)

    def test_staff_with_profile_keeps_staff_and_portal(self):
        self.client.force_login(self.staff_guardian)
        response = self.client.get(self.url("portal_home"))
        self.assertContains(response, "Ada Synthetic")
        self.assertNotContains(response, "Bola Synthetic")
        self.assertContains(
            self.client.get(self.url("dashboard")), "Dashboard")

    def test_guardian_blocked_from_staff_surfaces(self):
        self.client.force_login(self.guardian)
        for name in ("dashboard", "results", "guardian_admin",
                     "report_releases", "announcements",
                     "comment_analytics", "backup"):
            response = self.client.get(self.url(name))
            self.assertEqual(response.status_code, 403, name)
        # And cannot link themselves to another child by POSTing.
        response = self.client.post(self.url("guardian_admin"), {
            "action": "assign",
            "profile_id": self.profile.pk,
            "student_pk": self.other.pk,
        })
        self.assertEqual(response.status_code, 403)
        self.assertFalse(
            self.profile.students.filter(pk=self.other.pk).exists())

    def test_portal_logout_post(self):
        self.client.force_login(self.guardian)
        response = self.client.post(self.url("portal_logout"))
        self.assertEqual(response.status_code, 302)
        self.assertTrue(
            response["Location"].startswith("/accounts/login/"))
        response = self.client.get(self.url("portal_home"))
        self.assertEqual(response.status_code, 302)

    # -- portal report --------------------------------------------------
    def test_portal_report_approved_and_no_release_row(self):
        self.client.force_login(self.guardian)
        response = self.client.get(
            self.url("portal_report", pk=self.child1.pk), self.period)
        self.assertContains(response, "Ada approved comment synthetic.")
        self.assertContains(response, "Mathematics")
        self.assertContains(response, "90")

    def test_portal_report_unapproved_comment_not_shown(self):
        self.client.force_login(self.guardian)
        response = self.client.get(
            self.url("portal_report", pk=self.child2.pk), self.period)
        self.assertContains(response, "Not available yet")
        self.assertNotContains(
            response, "Bola pending secret synthetic.")
        self.assertNotContains(response, "Mathematics")

    def test_release_gate_portal_before_after_and_unreleased(self):
        self.client.force_login(self.guardian)
        report_url = self.url("portal_report", pk=self.child1.pk)
        self.portal.set_report_release(
            self.class_a, self.term, self.session,
            release_at=self.future(), actor=self.staff)
        response = self.client.get(report_url, self.period)
        self.assertContains(response, "Not available yet")
        self.assertNotContains(
            response, "Ada approved comment synthetic.")
        self.assertNotContains(response, "Mathematics")
        # Release time reached.
        self.portal.set_report_release(
            self.class_a, self.term, self.session,
            release_at=self.past(), actor=self.staff)
        self.assertContains(
            self.client.get(report_url, self.period),
            "Ada approved comment synthetic.")
        # Explicitly unreleased hides it again (row kept, not deleted).
        self.portal.set_report_release(
            self.class_a, self.term, self.session,
            release_at=None, actor=self.staff)
        row = self.ReportRelease.objects.get(
            school_class=self.class_a, term=self.term,
            session=self.session)
        self.assertIsNone(row.release_at)
        self.assertContains(
            self.client.get(report_url, self.period),
            "Not available yet")
        # Removing the row restores released-by-default.
        row.delete()
        self.assertContains(
            self.client.get(report_url, self.period),
            "Ada approved comment synthetic.")

    def test_is_released_helper_semantics(self):
        is_released = self.portal.is_released
        self.assertTrue(is_released(self.class_b, self.term, self.session))
        self.assertTrue(is_released(self.child1, self.term, self.session))
        self.assertTrue(
            is_released(self.no_class, self.term, self.session))
        release_at = self.future()
        self.portal.set_report_release(
            self.class_a, self.term, self.session,
            release_at=release_at, actor=self.staff)
        self.assertFalse(is_released(
            self.child1, self.term, self.session,
            now=release_at - datetime.timedelta(seconds=1)))
        # The release moment itself is inclusive.
        self.assertTrue(is_released(
            self.class_a, self.term, self.session, now=release_at))
        self.portal.set_report_release(
            self.class_a, self.term, self.session,
            release_at=None, actor=self.staff)
        self.assertFalse(is_released(
            self.child1, self.term, self.session,
            now=self.future(24 * 365)))
        # Other terms of the same class are unaffected.
        self.assertTrue(
            is_released(self.child1, "Term 1", self.session))

    def test_signed_link_release_gate_and_staff_unaffected(self):
        _row, token = self.services.issue_guardian_link(
            self.child1, self.term, session=self.session,
            actor=self.staff)
        anonymous = self.Client()
        link_url = self.url("guardian_report", token=token)
        pdf_url = self.url("guardian_report_pdf", token=token)
        self.assertContains(
            anonymous.get(link_url),
            "Ada approved comment synthetic.")
        self.portal.set_report_release(
            self.class_a, self.term, self.session,
            release_at=self.future(), actor=self.staff)
        # Generic 404, indistinguishable from any other link failure.
        response = anonymous.get(link_url)
        self.assertEqual(response.status_code, 404)
        self.assertNotContains(
            response, "Ada approved comment synthetic.",
            status_code=404)
        self.assertEqual(anonymous.get(pdf_url).status_code, 404)
        # Staff still see the report card while unreleased.
        self.client.force_login(self.staff)
        self.assertContains(
            self.client.get(
                self.url("report_card_html", pk=self.child1.pk),
                self.period),
            "Ada Synthetic")
        # After release the link works again, PDF included.
        self.portal.set_report_release(
            self.class_a, self.term, self.session,
            release_at=self.past(), actor=self.staff)
        self.assertContains(
            anonymous.get(link_url),
            "Ada approved comment synthetic.")
        pdf = anonymous.get(pdf_url)
        self.assertEqual(pdf.status_code, 200)
        self.assertEqual(pdf["Content-Type"], "application/pdf")

    def test_transcript_and_attendance_hide_unreleased_terms(self):
        self.portal.set_report_release(
            self.class_a, self.term, self.session,
            release_at=self.future(), actor=self.staff)
        self.client.force_login(self.guardian)
        response = self.client.get(
            self.url("portal_transcript", pk=self.child1.pk))
        self.assertContains(response, "Term 1")
        self.assertNotContains(response, "Term 2")
        self.assertNotContains(response, "90.0")
        # Cumulative average recomputed over released terms only.
        self.assertContains(response, "55.0")
        response = self.client.get(
            self.url("portal_attendance", pk=self.child1.pk))
        self.assertContains(response, "Term 1")
        self.assertNotContains(response, "Term 2")
        self.assertNotContains(response, "51")
        self.assertContains(response, "Oct. 5, 2026")
        self.assertNotContains(response, "Jan. 5, 2027")
        # Once released, both terms appear.
        self.portal.set_report_release(
            self.class_a, self.term, self.session,
            release_at=self.past(), actor=self.staff)
        response = self.client.get(
            self.url("portal_transcript", pk=self.child1.pk))
        self.assertContains(response, "Term 2")
        response = self.client.get(
            self.url("portal_attendance", pk=self.child1.pk))
        self.assertContains(response, "51")


    # -- guardian admin -------------------------------------------------
    def test_guardian_admin_links_existing_user_only(self):
        self.client.force_login(self.staff)
        users_before = self.user_model.objects.count()
        response = self.client.post(self.url("guardian_admin"), {
            "action": "link",
            "username": "newguardian",
            "student_pks": [str(self.other.pk)],
        })
        self.assertContains(response, "Guardian profile linked")
        profile = self.GuardianProfile.objects.get(user=self.new_user)
        self.assertEqual(
            list(profile.students.all()), [self.other])
        self.assertEqual(
            self.user_model.objects.count(), users_before)
        # Unknown username: error, and no account is created.
        response = self.client.post(self.url("guardian_admin"), {
            "action": "link", "username": "ghostuser",
        })
        self.assertContains(response, "no existing user account")
        self.assertFalse(self.user_model.objects.filter(
            username="ghostuser").exists())
        self.assertEqual(
            self.user_model.objects.count(), users_before)
        # Already-linked user: error, no duplicate profile.
        response = self.client.post(self.url("guardian_admin"), {
            "action": "link", "username": "guardian",
        })
        self.assertContains(response, "already has a guardian profile")
        self.assertEqual(
            self.GuardianProfile.objects.filter(
                user=self.guardian).count(), 1)

    def test_guardian_admin_assign_unassign_delete(self):
        self.client.force_login(self.staff)
        response = self.client.post(self.url("guardian_admin"), {
            "action": "assign",
            "profile_id": self.profile.pk,
            "student_pk": self.other.pk,
        })
        self.assertContains(response, "assigned to")
        self.assertTrue(
            self.profile.students.filter(pk=self.other.pk).exists())
        response = self.client.post(self.url("guardian_admin"), {
            "action": "unassign",
            "profile_id": self.profile.pk,
            "student_pk": self.other.pk,
        })
        self.assertContains(response, "unassigned from")
        self.assertFalse(
            self.profile.students.filter(pk=self.other.pk).exists())
        actions = set(self.AuditLog.objects.values_list(
            "action", flat=True))
        self.assertIn("guardian_student_assigned", actions)
        self.assertIn("guardian_student_unassigned", actions)
        response = self.client.post(self.url("guardian_admin"), {
            "action": "delete_profile",
            "profile_id": self.profile.pk,
        })
        self.assertContains(response, "deleted")
        self.assertFalse(self.GuardianProfile.objects.filter(
            pk=self.profile.pk).exists())
        # The user account itself survives profile deletion.
        self.assertTrue(self.user_model.objects.filter(
            username="guardian").exists())

    # -- report releases UI ---------------------------------------------
    def test_report_releases_ui_actions_are_audited(self):
        self.client.force_login(self.staff)
        response = self.client.post(self.url("report_releases"), {
            "action": "save",
            "class_id": self.class_b.pk,
            "term": self.term,
            "session": self.session,
            "mode": "schedule",
            "release_at": self.form_dt(self.future()),
        })
        self.assertContains(response, "scheduled")
        self.assertFalse(self.portal.is_released(
            self.other, self.term, self.session))
        row = self.ReportRelease.objects.get(school_class=self.class_b)
        response = self.client.post(self.url("report_releases"), {
            "action": "release_now", "release_id": row.pk,
        })
        self.assertContains(response, "released")
        self.assertTrue(self.portal.is_released(
            self.other, self.term, self.session))
        response = self.client.post(self.url("report_releases"), {
            "action": "unrelease", "release_id": row.pk,
        })
        self.assertContains(response, "unreleased")
        row.refresh_from_db()
        self.assertIsNone(row.release_at)
        self.assertFalse(self.portal.is_released(
            self.other, self.term, self.session))
        actions = list(self.AuditLog.objects.values_list(
            "action", flat=True))
        for action in ("report_release_scheduled", "report_released",
                       "report_unreleased"):
            self.assertIn(action, actions)

    # -- announcements ----------------------------------------------------
    def test_announcement_audiences_portal_and_dashboard(self):
        self.make_announcement("For everyone synthetic", "all")
        self.make_announcement("For guardians synthetic", "guardians")
        self.make_announcement(
            "For JSS 1 synthetic", "class", self.class_a)
        self.make_announcement(
            "For JSS 2 synthetic", "class", self.class_b)
        self.client.force_login(self.guardian)
        response = self.client.get(self.url("portal_home"))
        self.assertContains(response, "For everyone synthetic")
        self.assertContains(response, "For guardians synthetic")
        self.assertContains(response, "For JSS 1 synthetic")
        self.assertNotContains(response, "For JSS 2 synthetic")
        self.client.force_login(self.guardian_other)
        response = self.client.get(self.url("portal_home"))
        self.assertContains(response, "For JSS 2 synthetic")
        self.assertNotContains(response, "For JSS 1 synthetic")
        # Staff dashboard shows every current announcement.
        self.client.force_login(self.staff)
        response = self.client.get(self.url("dashboard"))
        for title in ("For everyone synthetic",
                      "For guardians synthetic",
                      "For JSS 1 synthetic", "For JSS 2 synthetic"):
            self.assertContains(response, title)

    def test_announcement_window_boundaries_and_expiry(self):
        publish_at = self.future(2)
        expires_at = self.future(4)
        announcement = self.make_announcement(
            "Window synthetic", "guardians",
            publish_at=publish_at, expires_at=expires_at)
        # Scheduled: no outbox record yet, not displayed.
        self.assertEqual(
            self.NotificationOutbox.objects.count(), 0)
        self.client.force_login(self.guardian)
        self.assertNotContains(
            self.client.get(self.url("portal_home")),
            "Window synthetic")
        for_guardian = self.portal.announcements_for_guardian
        second = datetime.timedelta(seconds=1)
        self.assertEqual(
            for_guardian(self.profile, now=publish_at - second), [])
        self.assertEqual(
            [a.pk for a in for_guardian(
                self.profile, now=publish_at)],
            [announcement.pk])  # publish_at inclusive
        self.assertEqual(
            [a.pk for a in for_guardian(
                self.profile, now=expires_at - second)],
            [announcement.pk])
        self.assertEqual(
            for_guardian(self.profile, now=expires_at), []
        )  # expires_at exclusive
        # Expired announcements vanish from portal and dashboard.
        self.make_announcement(
            "Expired synthetic", "all",
            publish_at=self.past(48), expires_at=self.past(24))
        self.assertNotContains(
            self.client.get(self.url("portal_home")),
            "Expired synthetic")
        self.assertEqual(
            self.portal.announcements_for_staff(), [])
        self.client.force_login(self.staff)
        # (The title may still appear in the dashboard's recent-audit
        # table; the announcements block itself must be empty.)
        self.assertContains(
            self.client.get(self.url("dashboard")),
            "No announcements at the moment.")
        # But staff still list them with their state.
        response = self.client.get(self.url("announcements"))
        self.assertContains(response, "Expired synthetic")
        self.assertContains(response, "expired")
        self.assertContains(response, "scheduled")

    def test_announcement_publish_records_outbox_once(self):
        announcement = self.make_announcement(
            "Published synthetic", "guardians")
        outbox = self.NotificationOutbox.objects.get()
        self.assertEqual(outbox.channel, "announcement")
        self.assertEqual(outbox.status, "recorded")
        self.assertNotEqual(outbox.status, "sent")
        self.assertEqual(outbox.recipient, "all guardians")
        self.assertIn("Published synthetic", outbox.body)
        self.assertIsNotNone(announcement.outbox_recorded_at)
        self.assertTrue(self.AuditLog.objects.filter(
            action="announcement_published").exists())
        # Editing while current records nothing new.
        self.portal.save_announcement(
            {
                "title": "Published synthetic edited",
                "body": "Edited body (synthetic).",
                "audience": "guardians",
                "school_class": None,
                "publish_at": announcement.publish_at,
                "expires_at": None,
            },
            actor=self.staff, announcement=announcement)
        self.assertEqual(
            self.NotificationOutbox.objects.count(), 1)
        # Unpublishing then republishing records a fresh row.
        self.portal.save_announcement(
            {
                "title": "Published synthetic edited",
                "body": "Edited body (synthetic).",
                "audience": "guardians",
                "school_class": None,
                "publish_at": self.future(),
                "expires_at": None,
            },
            actor=self.staff, announcement=announcement)
        self.assertEqual(
            self.NotificationOutbox.objects.count(), 1)
        self.portal.save_announcement(
            {
                "title": "Published synthetic edited",
                "body": "Edited body (synthetic).",
                "audience": "guardians",
                "school_class": None,
                "publish_at": self.past(1),
                "expires_at": None,
            },
            actor=self.staff, announcement=announcement)
        self.assertEqual(
            self.NotificationOutbox.objects.count(), 2)

    def test_scheduled_announcement_records_lazily_when_due(self):
        # Created outside the service (e.g. admin) already current,
        # with no outbox record: the next portal view records it once.
        self.Announcement.objects.create(
            title="Lazy synthetic", body="Body (synthetic).",
            audience="guardians", publish_at=self.past(1),
            created_by=self.staff)
        self.assertEqual(
            self.NotificationOutbox.objects.count(), 0)
        self.client.force_login(self.guardian)
        self.assertContains(
            self.client.get(self.url("portal_home")), "Lazy synthetic")
        self.assertEqual(
            self.NotificationOutbox.objects.count(), 1)
        self.client.get(self.url("portal_home"))
        self.assertEqual(
            self.NotificationOutbox.objects.count(), 1)

    def test_announcements_ui_crud_and_validation(self):
        self.client.force_login(self.staff)
        response = self.client.post(self.url("announcements"), {
            "action": "create",
            "title": "UI synthetic",
            "body": "Created through the UI (synthetic).",
            "audience": "class",
            "class_id": self.class_a.pk,
            "publish_at": self.form_dt(self.past(1)),
            "expires_at": "",
        })
        self.assertContains(response, "UI synthetic")
        announcement = self.Announcement.objects.get(
            title="UI synthetic")
        self.assertEqual(
            self.NotificationOutbox.objects.count(), 1)
        self.assertEqual(
            self.NotificationOutbox.objects.get().recipient,
            f"guardians of {self.class_a}")
        # Class audience without a class is refused.
        response = self.client.post(self.url("announcements"), {
            "action": "create",
            "title": "No class synthetic",
            "body": "Body (synthetic).",
            "audience": "class",
            "class_id": "",
            "publish_at": self.form_dt(self.past(1)),
            "expires_at": "",
        })
        self.assertContains(response, "school_class")
        self.assertFalse(self.Announcement.objects.filter(
            title="No class synthetic").exists())
        # Expiry before publish is refused by the service.
        with self.assertRaises(ValueError):
            self.make_announcement(
                "Backwards synthetic", "all",
                publish_at=self.future(2), expires_at=self.future(1))
        # Edit then delete through the UI.
        response = self.client.get(
            self.url("announcements"),
            {"edit": announcement.pk})
        self.assertContains(response, "Edit announcement")
        response = self.client.post(self.url("announcements"), {
            "action": "update",
            "announcement_id": announcement.pk,
            "title": "UI synthetic edited",
            "body": "Edited through the UI (synthetic).",
            "audience": "all",
            "class_id": "",
            "publish_at": self.form_dt(self.past(1)),
            "expires_at": "",
        })
        self.assertContains(response, "UI synthetic edited")
        response = self.client.post(self.url("announcements"), {
            "action": "delete",
            "announcement_id": announcement.pk,
        })
        self.assertContains(response, "deleted")
        self.assertFalse(self.Announcement.objects.filter(
            pk=announcement.pk).exists())
        # The recorded-only outbox history survives deletion.
        self.assertEqual(
            self.NotificationOutbox.objects.count(), 1)

    # -- backup -----------------------------------------------------------
    def test_backup_round_trip_v14_sections(self):
        announcement = self.make_announcement(
            "Backup synthetic", "class", self.class_a)
        self.portal.set_report_release(
            self.class_b, self.term, self.session,
            release_at=None, actor=self.staff)
        backup = self.services.export_backup()
        data = backup["data"]
        self.assertIn("guardian_profiles", data)
        self.assertIn("report_releases", data)
        self.assertIn("announcements", data)
        guardian_record = next(
            r for r in data["guardian_profiles"]
            if r["username"] == "guardian")
        self.assertEqual(guardian_record["student_ids"], ["S1", "S2"])
        release_record = data["report_releases"][0]
        self.assertIsNone(release_record["release_at"])

        self.GuardianProfile.objects.all().delete()
        self.ReportRelease.objects.all().delete()
        self.Announcement.objects.all().delete()
        dry = self.services.import_backup(backup, dry_run=True)
        self.assertEqual(dry["errors"], [])
        self.assertGreaterEqual(dry["created"]["guardian_profiles"], 1)
        self.assertEqual(self.GuardianProfile.objects.count(), 0)
        report = self.services.import_backup(backup, dry_run=False)
        self.assertEqual(report["errors"], [])
        profile = self.GuardianProfile.objects.get(user=self.guardian)
        self.assertEqual(
            sorted(s.student_id for s in profile.students.all()),
            ["S1", "S2"])
        release = self.ReportRelease.objects.get(
            school_class=self.class_b)
        self.assertIsNone(release.release_at)
        restored = self.Announcement.objects.get(
            title="Backup synthetic")
        self.assertEqual(restored.audience, "class")
        self.assertEqual(restored.school_class, self.class_a)
        self.assertIsNotNone(restored.outbox_recorded_at)
        self.assertEqual(restored.created_by, self.staff)
        # Restoring again updates in place, never duplicates.
        again = self.services.import_backup(backup, dry_run=False)
        self.assertEqual(again["errors"], [])
        self.assertEqual(
            self.Announcement.objects.filter(
                title="Backup synthetic").count(), 1)
        self.assertEqual(
            self.GuardianProfile.objects.filter(
                user=self.guardian).count(), 1)
        self.assertEqual(announcement.title, "Backup synthetic")

    def test_backup_restore_skips_unknown_user_and_student(self):
        backup = self.services.export_backup()
        backup["data"]["guardian_profiles"] = [
            {"username": "ghostuser", "student_ids": ["S1"]},
            {"username": "plain", "student_ids": ["S1", "NOPE"]},
        ]
        report = self.services.import_backup(backup, dry_run=False)
        self.assertTrue(any(
            "ghostuser" in error for error in report["errors"]))
        self.assertTrue(any(
            "NOPE" in conflict for conflict in report["conflicts"]))
        self.assertFalse(self.user_model.objects.filter(
            username="ghostuser").exists())
        profile = self.GuardianProfile.objects.get(user=self.plain)
        self.assertEqual(
            [s.student_id for s in profile.students.all()], ["S1"])

    def test_old_backup_without_v14_sections_restores(self):
        backup = self.services.export_backup()
        for section in ("guardian_profiles", "report_releases",
                        "announcements"):
            backup["data"].pop(section, None)
        dry = self.services.import_backup(backup, dry_run=True)
        self.assertEqual(dry["errors"], [])
        report = self.services.import_backup(backup, dry_run=False)
        self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main()
