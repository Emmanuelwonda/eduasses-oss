"""v1.8 Django layer: assignments, rubrics, mastery, meetings.

Source-level assertions run everywhere. Live tests run when Django
is installed: throwaway in-memory settings, real
``eduassess_django.urls``, synthetic data only.
"""
import datetime
import pathlib
import re
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
DJANGO = ROOT / "eduassess_django"


def read(*parts):
    return DJANGO.joinpath(*parts).read_text(encoding="utf-8")


class SourceWiringTests(unittest.TestCase):
    def test_models_and_migration(self):
        models = read("models.py")
        for name in (
            "class Rubric", "class LearningObjective",
            "class Assignment", "class AssignmentSubmission",
            "class MeetingEvent", "class MeetingSlot",
            "class MeetingBooking",
            "eduassess_one_active_booking_per_slot",
            "eduassess_one_active_booking_per_child_event",
        ):
            self.assertIn(name, models)
        migration = read(
            "migrations",
            "0016_v18_assignments_rubrics_objectives_meetings.py",
        )
        for name in (
            "Rubric", "LearningObjective", "Assignment",
            "AssignmentSubmission", "MeetingEvent", "MeetingSlot",
            "MeetingBooking", "0015_v17_question_bank_quizzes",
        ):
            self.assertIn(name, migration)

    def test_urls_admin_nav_templates(self):
        urls = read("urls.py")
        for name in (
            "assignments", "assignment_detail", "assignment_apply",
            "assignment_submit", "rubrics", "rubric_print",
            "objectives", "mastery", "student_mastery", "meetings",
            "meeting_detail", "portal_assignments", "portal_mastery",
            "portal_meetings", "guardian_assignments",
            "learning_tools",
        ):
            self.assertIn(name, urls)
        admin = read("admin.py")
        for name in (
            "RubricAdmin", "LearningObjectiveAdmin",
            "AssignmentAdmin", "AssignmentSubmissionAdmin",
            "MeetingEventAdmin", "MeetingBookingAdmin",
        ):
            self.assertIn(name, admin)
        base = read("templates", "eduassess_django", "base.html")
        for name in (
            "assignments", "rubrics", "objectives", "mastery",
            "meetings",
        ):
            self.assertIn(f"eduassess:{name}", base)
        for template in (
            "assignments.html", "assignment_detail.html",
            "assignment_submit.html", "rubrics.html",
            "objectives.html", "mastery.html",
            "student_mastery.html", "meetings.html",
            "meeting_detail.html", "portal_assignments.html",
            "portal_mastery.html", "portal_meetings.html",
            "guardian_assignments.html",
        ):
            source = read("templates", "eduassess_django", template)
            self.assertIn(
                '{% extends "eduassess_django/base.html" %}', source
            )
            self.assertNotIn("<script", source)
        po = read("locale", "en", "LC_MESSAGES", "django.po")
        for msgid in (
            "Assignments", "Rubrics", "Learning objectives",
            "Mastery", "Meetings",
        ):
            self.assertIn(f'msgid "{msgid}"', po)

    def test_backup_sections_and_rate_limit(self):
        services = read("services.py")
        for section in (
            '"rubrics"', '"learning_objectives"', '"assignments"',
            '"assignment_submissions"', '"meeting_events"',
            '"meeting_slots"', '"meeting_bookings"',
        ):
            self.assertIn(section, services)
        ratelimit = read("ratelimit.py")
        self.assertIn("EDUASSESS_RATE_LIMIT_ASSIGNMENT", ratelimit)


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
        "eduassess_v18_test_urls",
        types.ModuleType("eduassess_v18_test_urls"))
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
            SECRET_KEY="v18-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v18_test_urls",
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
        settings.ROOT_URLCONF = "eduassess_v18_test_urls"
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


class LiveV18Tests(unittest.TestCase):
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
        from django.core.cache import cache
        from django.core.management import call_command
        from django.test import Client
        from django.utils import timezone

        from eduassess_django import services
        from eduassess_django.models import (
            AssessmentComponent, Assignment, AssignmentSubmission,
            AuditLog, ComponentScore, GuardianProfile,
            LearningObjective, MeetingBooking, MeetingEvent,
            MeetingSlot, Question, Rubric, SchoolClass, Score,
            Student, Subject,
        )

        self.services = services
        self.timezone = timezone
        self.Assignment = Assignment
        self.AssignmentSubmission = AssignmentSubmission
        self.AuditLog = AuditLog
        self.ComponentScore = ComponentScore
        self.LearningObjective = LearningObjective
        self.MeetingBooking = MeetingBooking
        self.MeetingEvent = MeetingEvent
        self.MeetingSlot = MeetingSlot
        self.Question = Question
        self.Rubric = Rubric
        self.Score = Score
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
        self.other = Student.objects.create(
            student_id="S3", full_name="Other Synthetic",
            school_class=self.class_b)
        user_model = get_user_model()
        self.staff = user_model.objects.create_user(
            "staff", is_staff=True)
        self.guardian = user_model.objects.create_user("guardian")
        profile = GuardianProfile.objects.create(user=self.guardian)
        profile.students.set([self.ada])
        self.profile = profile
        self.component = AssessmentComponent.objects.create(
            name="Homework", max_score=10, weight=1)
        self.client = Client()
        self.client.force_login(self.staff)
        self.guardian_client = Client()
        self.guardian_client.force_login(self.guardian)
        self.anon = Client()
        self.now = timezone.now()

    def make_rubric(self):
        response = self.client.post("/eduassess/rubrics/", {
            "title": "Essay rubric",
            "subject_id": self.english.pk,
            "criteria_spec": (
                "Content | 2 | Excellent:4:Full; Good:3:Mostly; "
                "Weak:1:Gaps\n"
                "Presentation | 1 | Clear:2:Neat; Messy:0:Hard"
            ),
        })
        self.assertEqual(response.status_code, 302)
        return self.Rubric.objects.get(title="Essay rubric")

    def make_assignment(self, rubric=None, due=None, **overrides):
        defaults = {
            "school_class": self.class_a,
            "subject": self.english,
            "title": "Essay homework",
            "instructions": "Write about rain.",
            "due_at": due or (self.now + datetime.timedelta(days=2)),
            "term": self.term,
            "session": self.session,
            "max_marks": 10,
            "is_published": True,
            "component": self.component,
            "rubric": rubric,
        }
        defaults.update(overrides)
        return self.Assignment.objects.create(**defaults)

    def issue_code(self, assignment, student):
        response = self.client.post(
            f"/eduassess/assignments/{assignment.pk}/",
            {"action": "issue_code", "student_id": student.pk},
        )
        self.assertEqual(response.status_code, 200)
        match = re.search(
            rb"EAA-[A-Z2-9]{4}-[A-Z2-9]{4}", response.content
        )
        self.assertIsNotNone(match)
        return match.group(0).decode()

    def test_assignment_lifecycle_code_late_rubric_apply(self):
        rubric = self.make_rubric()
        assignment = self.make_assignment(rubric=rubric)
        code = self.issue_code(assignment, self.ada)
        submission = self.AssignmentSubmission.objects.get(
            assignment=assignment, student=self.ada)
        self.assertNotIn(code, submission.access_code_hash)
        # Wrong code is a generic 404; right code shows only Ada.
        self.assertEqual(
            self.anon.get(
                "/eduassess/assignment-submit/EAA-XXXX-XXXX/"
            ).status_code, 404)
        page = self.anon.get(
            f"/eduassess/assignment-submit/{code}/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Ada Synthetic", page.content)
        self.assertNotIn(b"Bola Synthetic", page.content)
        response = self.anon.post(
            f"/eduassess/assignment-submit/{code}/",
            {"submission_text": "Rain falls."},
        )
        self.assertEqual(response.status_code, 200)
        submission.refresh_from_db()
        self.assertEqual(submission.status, "submitted")
        self.assertFalse(submission.is_late)
        # Grade by rubric: Content Good (2*3/4=1.5) + Presentation
        # Clear (1) = 2.5/3 = 83.33% of 10 = 8.33.
        response = self.client.post(
            f"/eduassess/assignments/{assignment.pk}/",
            {
                "action": "grade",
                "submission_id": submission.pk,
                "rubric_Content": "Good",
                "rubric_Presentation": "Clear",
                "feedback": "Well done",
            },
        )
        self.assertEqual(response.status_code, 302)
        submission.refresh_from_db()
        self.assertEqual(submission.status, "graded")
        self.assertEqual(submission.grade_score, 8.33)
        self.assertEqual(
            submission.rubric_selections,
            {"Content": "Good", "Presentation": "Clear"},
        )
        # Explicit apply to component, once only.
        url = (
            f"/eduassess/assignments/{assignment.pk}/submissions/"
            f"{submission.pk}/apply-component/"
        )
        self.assertEqual(self.client.post(url).status_code, 302)
        score = self.ComponentScore.objects.get(
            student=self.ada, subject=self.english,
            component=self.component)
        self.assertEqual(score.score, 8.33)
        self.assertEqual(self.client.post(url).status_code, 400)
        actions = set(self.AuditLog.objects.values_list(
            "action", flat=True))
        self.assertTrue({
            "assignment_codes_issued", "assignment_submitted",
            "assignment_graded",
            "assignment_grade_applied_to_component",
        } <= actions)

    def test_late_and_paper_submission(self):
        assignment = self.make_assignment(
            due=self.now - datetime.timedelta(days=1))
        code = self.issue_code(assignment, self.bola)
        self.anon.post(
            f"/eduassess/assignment-submit/{code}/",
            {"submission_text": "Late work"},
        )
        submission = self.AssignmentSubmission.objects.get(
            assignment=assignment, student=self.bola)
        self.assertTrue(submission.is_late)
        # Paper submission recorded by staff, graded by score.
        response = self.client.post(
            f"/eduassess/assignments/{assignment.pk}/",
            {
                "action": "record_paper",
                "student_id": self.ada.pk,
                "submitted_at": (
                    self.now - datetime.timedelta(days=2)
                ).strftime("%Y-%m-%dT%H:%M"),
                "submission_text": "Paper essay",
            },
        )
        self.assertEqual(response.status_code, 302)
        paper = self.AssignmentSubmission.objects.get(
            assignment=assignment, student=self.ada)
        self.assertEqual(paper.source, "paper")
        self.assertFalse(paper.is_late)
        self.assertIsNone(paper.access_code_hash)
        response = self.client.post(
            f"/eduassess/assignments/{assignment.pk}/",
            {
                "action": "grade",
                "submission_id": paper.pk,
                "grade_score": "7.5",
                "feedback": "Good",
            },
        )
        self.assertEqual(response.status_code, 302)
        paper.refresh_from_db()
        self.assertEqual(paper.grade_score, 7.5)

    def test_guardian_portal_isolation_and_signed_link(self):
        assignment = self.make_assignment()
        self.make_assignment(
            school_class=self.class_b, title="Other class homework")
        page = self.guardian_client.get(
            f"/eduassess/portal/students/{self.ada.pk}/assignments/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Essay homework", page.content)
        self.assertNotIn(b"Other class homework", page.content)
        # Another child is a plain 404 on every new portal route.
        for suffix in ("assignments", "mastery", "meetings"):
            self.assertEqual(
                self.guardian_client.get(
                    f"/eduassess/portal/students/{self.bola.pk}/"
                    f"{suffix}/"
                ).status_code, 404, suffix)
        # Guardian cannot use staff surfaces.
        self.assertIn(
            self.guardian_client.get(
                "/eduassess/assignments/").status_code, (302, 403))
        # Signed link lists only that student's class assignments.
        _row, token = self.services.issue_guardian_link(
            self.ada, self.term, session=self.session,
            actor=self.staff)
        page = self.anon.get(
            f"/eduassess/guardian/{token}/assignments/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Essay homework", page.content)
        self.assertNotIn(b"Other class homework", page.content)
        self.assertEqual(
            self.anon.get(
                "/eduassess/guardian/not-a-token/assignments/"
            ).status_code, 404)
        self.assertEqual(assignment.title, "Essay homework")

    def test_mastery_denominators_and_insufficient(self):
        objective = self.LearningObjective.objects.create(
            subject=self.maths, code="M1", title="Fractions")
        # Two linked scores: below the 3-evidence minimum.
        for term, ca, exam in (("Term 1", 30, 50), ("Term 2", 35, 55)):
            row = self.Score.objects.create(
                student=self.ada, subject=self.maths, term=term,
                session=self.session, ca_score=ca, exam_score=exam,
                ca_max=40, exam_max=60)
            row.objectives.add(objective)
        page = self.client.get(
            f"/eduassess/objectives/student/{self.ada.pk}/")
        self.assertIn(b"Insufficient evidence", page.content)
        self.assertIn(b"2/3", page.content)
        self.assertIn(b"170.0/200.0", page.content)
        # Third evidence (graded linked assignment) unlocks percent:
        # (170 + 8) / (200 + 10) = 84.76% secure.
        assignment = self.make_assignment(subject=self.maths)
        assignment.objectives.add(objective)
        self.AssignmentSubmission.objects.create(
            assignment=assignment, student=self.ada,
            status="graded", source="paper", grade_score=8,
            submitted_at=self.now)
        page = self.client.get(
            f"/eduassess/objectives/student/{self.ada.pk}/")
        self.assertIn(b"84.76%", page.content)
        self.assertIn(b"secure", page.content)
        self.assertIn(b"3/3", page.content)
        # Heatmap + guardian view agree; Bola has no evidence.
        page = self.client.get(
            "/eduassess/objectives/mastery/",
            {"class_id": self.class_a.pk,
             "subject_id": self.maths.pk})
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"84.76%", page.content)
        self.assertIn(b"Insufficient evidence", page.content)
        page = self.guardian_client.get(
            f"/eduassess/portal/students/{self.ada.pk}/mastery/")
        self.assertIn(b"84.76%", page.content)
        self.assertNotIn(b"Bola Synthetic", page.content)

    def test_objective_linking_subject_guard(self):
        objective = self.LearningObjective.objects.create(
            subject=self.maths, code="M1", title="Fractions")
        question = self.Question.objects.create(
            subject=self.english, topic="Grammar", qtype="mcq",
            text="Pick one", options=["a", "b"], answer_key="A")
        response = self.client.post("/eduassess/objectives/", {
            "action": "link_question",
            "objective_id": objective.pk,
            "question_id": question.pk,
        })
        self.assertEqual(response.status_code, 400)
        self.assertEqual(question.objectives.count(), 0)

    def test_meeting_booking_clash_and_cancellation(self):
        event = self.MeetingEvent.objects.create(
            title="Open evening", school_class=self.class_a,
            term=self.term, session=self.session, is_published=True)
        starts = self.now + datetime.timedelta(days=3)
        slot1 = self.MeetingSlot.objects.create(
            event=event, starts_at=starts,
            ends_at=starts + datetime.timedelta(minutes=15),
            teacher_label="Ms Synthetic", location="Room 1")
        slot2 = self.MeetingSlot.objects.create(
            event=event,
            starts_at=starts + datetime.timedelta(minutes=15),
            ends_at=starts + datetime.timedelta(minutes=30),
            teacher_label="Ms Synthetic", location="Room 1")
        url = f"/eduassess/portal/students/{self.ada.pk}/meetings/"
        response = self.guardian_client.post(url, {
            "action": "book", "slot_id": slot1.pk})
        self.assertEqual(response.status_code, 302)
        booking = self.MeetingBooking.objects.get(
            student=self.ada, status="booked")
        # One per child per event.
        response = self.guardian_client.post(url, {
            "action": "book", "slot_id": slot2.pk})
        self.assertEqual(response.status_code, 400)
        # Another guardian cannot take the same slot (service level).
        from eduassess_django.learning_tools import book_meeting_slot

        with self.assertRaises(ValueError):
            book_meeting_slot(slot1, self.bola)
        # Staff roster shows the booking; staff can cancel (audited).
        page = self.client.get(f"/eduassess/meetings/{event.pk}/")
        self.assertIn(b"Ada Synthetic", page.content)
        response = self.client.post(
            f"/eduassess/meetings/{event.pk}/",
            {"action": "cancel_booking", "booking_id": booking.pk})
        self.assertEqual(response.status_code, 302)
        booking.refresh_from_db()
        self.assertEqual(booking.status, "cancelled")
        self.assertEqual(booking.cancelled_by_label, "staff")
        # Slot is free again; guardian rebooks then cancels own.
        response = self.guardian_client.post(url, {
            "action": "book", "slot_id": slot1.pk})
        self.assertEqual(response.status_code, 302)
        booking2 = self.MeetingBooking.objects.get(
            student=self.ada, status="booked")
        response = self.guardian_client.post(url, {
            "action": "cancel", "booking_id": booking2.pk})
        self.assertEqual(response.status_code, 302)
        booking2.refresh_from_db()
        self.assertEqual(booking2.status, "cancelled")
        actions = set(self.AuditLog.objects.values_list(
            "action", flat=True))
        self.assertIn("meeting_booked", actions)
        self.assertIn("meeting_booking_cancelled", actions)

    def test_backup_round_trip_and_old_backup(self):
        rubric = self.make_rubric()
        objective = self.LearningObjective.objects.create(
            subject=self.english, code="E1", title="Writing")
        assignment = self.make_assignment(rubric=rubric)
        assignment.objectives.add(objective)
        self.AssignmentSubmission.objects.create(
            assignment=assignment, student=self.ada,
            status="graded", source="paper", grade_score=8,
            feedback="Good", submitted_at=self.now,
            rubric_selections={"Content": "Good"})
        event = self.MeetingEvent.objects.create(
            title="Open evening", school_class=self.class_a,
            term=self.term, session=self.session)
        starts = self.now + datetime.timedelta(days=3)
        slot = self.MeetingSlot.objects.create(
            event=event, starts_at=starts,
            ends_at=starts + datetime.timedelta(minutes=15),
            teacher_label="Ms Synthetic")
        self.MeetingBooking.objects.create(
            slot=slot, event=event, student=self.ada,
            guardian=self.profile, status="booked")
        backup = self.services.export_backup()
        for section in (
            "rubrics", "learning_objectives", "assignments",
            "assignment_submissions", "meeting_events",
            "meeting_slots", "meeting_bookings",
        ):
            self.assertEqual(len(backup["data"][section]), 1, section)
        self.assertNotIn(
            "access_code_hash",
            str(backup["data"]["assignment_submissions"]))
        # Restore into the same DB is idempotent (updates, no dupes,
        # no clash error from the active booking).
        report = self.services.import_backup(backup, dry_run=False)
        self.assertEqual(report["errors"], [])
        self.assertEqual(self.Assignment.objects.count(), 1)
        self.assertEqual(self.MeetingBooking.objects.count(), 1)
        self.assertEqual(
            assignment.objectives.count(), 1)
        # Old backup without v1.8 sections still restores.
        old = {
            "schema_version": 1,
            "data": {
                key: value for key, value in backup["data"].items()
                if key not in (
                    "rubrics", "learning_objectives", "assignments",
                    "assignment_submissions", "meeting_events",
                    "meeting_slots", "meeting_bookings",
                )
            },
        }
        report = self.services.import_backup(old, dry_run=True)
        self.assertEqual(report["errors"], [])


if __name__ == "__main__":
    unittest.main()
