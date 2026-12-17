"""v1.7 Django layer: question bank, quizzes, online attempts, SMS.

Source-level assertions run everywhere. Live tests run when Django
is installed: throwaway in-memory settings, real
``eduassess_django.urls``, synthetic data only. Questions in these
tests are invented fixtures, not exam-board content.
"""
import datetime
import hashlib
import io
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
            "class Question", "class Quiz", "class QuizQuestion",
            "class QuizAttempt", "access_code_hash",
            "correct_answer", "is_online_enabled",
        ):
            self.assertIn(name, models)
        migration = read(
            "migrations", "0015_v17_question_bank_quizzes.py"
        )
        for name in (
            "Question", "Quiz", "QuizQuestion", "QuizAttempt",
            "0014_v16_exam_timetable_outbox",
        ):
            self.assertIn(name, migration)

    def test_urls_admin_nav_templates(self):
        urls = read("urls.py")
        for name in (
            "question_bank", "question_bank_export",
            "question_delete", "quiz_list", "quiz_detail",
            "quiz_paper", "quiz_paper_pdf", "quiz_scheme",
            "quiz_scheme_pdf", "quiz_attempt_mark",
            "quiz_attempt_apply", "quiz_attempt",
            "sms_results", "sms_results_csv", "quiz_tools",
        ):
            self.assertIn(name, urls)
        admin = read("admin.py")
        for name in ("QuestionAdmin", "QuizAdmin",
                     "QuizAttemptAdmin"):
            self.assertIn(name, admin)
        base = read("templates", "eduassess_django", "base.html")
        for name in ("question_bank", "quiz_list", "sms_results"):
            self.assertIn(f"eduassess:{name}", base)
        for template in (
            "question_bank.html", "quiz_list.html",
            "quiz_detail.html", "quiz_attempt.html",
            "sms_results.html",
        ):
            source = read("templates", "eduassess_django", template)
            self.assertIn(
                '{% extends "eduassess_django/base.html" %}', source
            )
            self.assertNotIn("<script", source)
        po = read("locale", "en", "LC_MESSAGES", "django.po")
        for msgid in ("Question bank", "Quizzes", "Result SMS"):
            self.assertIn(f'msgid "{msgid}"', po)

    def test_backup_sections_and_rate_limit(self):
        services = read("services.py")
        for section in (
            '"questions"', '"quizzes"', '"quiz_questions"',
            '"quiz_attempts"',
        ):
            self.assertIn(section, services)
        ratelimit = read("ratelimit.py")
        self.assertIn("EDUASSESS_RATE_LIMIT_QUIZ", ratelimit)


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
        "eduassess_v17_test_urls",
        types.ModuleType("eduassess_v17_test_urls"))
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
            SECRET_KEY="v17-test-only",
            ALLOWED_HOSTS=["testserver"],
            ROOT_URLCONF="eduassess_v17_test_urls",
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
        settings.ROOT_URLCONF = "eduassess_v17_test_urls"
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


class LiveV17Tests(unittest.TestCase):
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
        from django.test import Client, override_settings

        from eduassess_django import services
        from eduassess_django.models import (
            AssessmentComponent, AuditLog, ComponentScore,
            GuardianProfile, Question, Quiz, QuizAttempt,
            QuizQuestion, SchoolClass, Score, Student, Subject,
            TeacherAssignment,
        )

        self.services = services
        self.AssessmentComponent = AssessmentComponent
        self.AuditLog = AuditLog
        self.ComponentScore = ComponentScore
        self.Question = Question
        self.Quiz = Quiz
        self.QuizAttempt = QuizAttempt
        self.QuizQuestion = QuizQuestion
        self.Score = Score
        self.override_settings = override_settings
        call_command("flush", verbosity=0, interactive=False)
        cache.clear()
        self.session = "2026/2027"
        self.term = "Term 1"
        self.class_a = SchoolClass.objects.create(
            name="JSS 2", academic_year=self.session)
        self.maths = Subject.objects.create(name="Mathematics")
        self.ada = Student.objects.create(
            student_id="S1", full_name="Ada Synthetic",
            school_class=self.class_a)
        self.bola = Student.objects.create(
            student_id="S2", full_name="Bola Synthetic",
            school_class=self.class_a)
        user_model = get_user_model()
        self.staff = user_model.objects.create_user(
            "staff", is_staff=True)
        self.guardian = user_model.objects.create_user("guardian")
        profile = GuardianProfile.objects.create(user=self.guardian)
        profile.students.set([self.ada])
        self.client = Client()
        self.client.force_login(self.staff)
        self.anon = Client()

    # -- helpers -----------------------------------------------------

    def make_question(self, **overrides):
        defaults = {
            "subject": self.maths, "topic": "Algebra",
            "difficulty": "easy", "qtype": "mcq",
            "text": "What is 2 + 2?",
            "options": ["3", "4", "5"], "answer_key": "B",
            "explanation": "Two plus two is four.",
            "marks": 2,
        }
        defaults.update(overrides)
        return self.Question.objects.create(**defaults)

    def make_quiz(self, questions=None, **overrides):
        defaults = {
            "title": "Algebra Quiz", "subject": self.maths,
            "school_class": self.class_a, "term": self.term,
            "session": self.session, "seed": 7,
            "is_online_enabled": True,
        }
        defaults.update(overrides)
        quiz = self.Quiz.objects.create(**defaults)
        for order, question in enumerate(questions or [], start=1):
            self.QuizQuestion.objects.create(
                quiz=quiz, question=question, order=order,
                qtype=question.qtype, marks=question.marks,
                correct_answer=question.answer_key,
            )
        return quiz

    def issue_code(self, quiz, student=None):
        response = self.client.post(
            f"/eduassess/quizzes/{quiz.pk}/",
            {"action": "issue_code",
             "student_id": str((student or self.ada).pk)},
        )
        self.assertEqual(response.status_code, 200)
        match = re.search(
            r"EAQ-[A-Z2-9]{4}-[A-Z2-9]{4}",
            response.content.decode(),
        )
        self.assertIsNotNone(match, "issued code not shown once")
        return match.group(0)

    # -- question bank ------------------------------------------------

    def test_create_question_and_staff_only(self):
        response = self.client.post("/eduassess/question-bank/", {
            "subject_id": str(self.maths.pk), "topic": "Algebra",
            "difficulty": "easy", "qtype": "mcq",
            "text": "What is 3 + 3?", "options": "5\n6\n7",
            "answer_key": "B", "marks": "2",
            "explanation": "Three plus three.",
        })
        self.assertIn(response.status_code, (200, 302))
        question = self.Question.objects.get(text="What is 3 + 3?")
        self.assertEqual(question.answer_key, "B")
        self.assertEqual(question.options, ["5", "6", "7"])
        # Guardians and anonymous users never see the bank/keys.
        self.client.force_login(self.guardian)
        self.assertEqual(
            self.client.get("/eduassess/question-bank/").status_code,
            403,
        )
        self.assertIn(
            self.anon.get("/eduassess/question-bank/").status_code,
            (302, 403),
        )

    def test_create_invalid_question_saves_nothing(self):
        self.client.post("/eduassess/question-bank/", {
            "subject_id": str(self.maths.pk), "topic": "Algebra",
            "difficulty": "easy", "qtype": "mcq",
            "text": "Broken?", "options": "only one",
            "answer_key": "A", "marks": "1", "explanation": "",
        })
        self.assertEqual(self.Question.objects.count(), 0)

    def test_csv_import_export_round_trip(self):
        csv_text = (
            "subject,topic,difficulty,type,question,options,"
            "answer,marks,explanation\n"
            "Mathematics,Algebra,easy,mcq,2+2?,3|4|5,B,2,adding\n"
            "Mathematics,Algebra,medium,short,Solve x+1=3,,x=2,3,\n"
            "Mathematics,Algebra,easy,mcq,Broken?,only,A,1,\n"
            "Geography,Maps,easy,mcq,Capital?,A|B,A,1,\n"
        )
        upload = io.BytesIO(csv_text.encode())
        upload.name = "questions.csv"
        response = self.client.post(
            "/eduassess/question-bank/",
            {"action": "import", "file": upload},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.Question.objects.count(), 2)
        body = response.content.decode()
        self.assertIn("line 4", body)
        export = self.client.get("/eduassess/question-bank/export.csv")
        self.assertEqual(export.status_code, 200)
        text = export.content.decode()
        self.assertIn("2+2?", text)
        self.assertIn("x=2", text)  # staff export carries keys

    def test_delete_used_question_deactivates(self):
        question = self.make_question()
        self.make_quiz([question])
        self.client.post(
            f"/eduassess/question-bank/{question.pk}/delete/")
        question.refresh_from_db()
        self.assertFalse(question.is_active)
        unused = self.make_question(text="Unused?")
        self.client.post(
            f"/eduassess/question-bank/{unused.pk}/delete/")
        self.assertFalse(
            self.Question.objects.filter(pk=unused.pk).exists())

    # -- quiz assembly + paper/scheme separation ----------------------

    def test_assemble_quiz_deterministic_and_shortfall(self):
        for i in range(4):
            self.make_question(text=f"Algebra question {i}?")
        self.make_question(
            qtype="short", text="Explain algebra.",
            options=[], answer_key="Model answer text.", marks=5,
        )
        data = {
            "title": "Algebra Quiz",
            "subject_id": str(self.maths.pk),
            "class_id": str(self.class_a.pk),
            "term": self.term, "session": self.session,
            "seed": "7", "time_limit_minutes": "30",
            "max_attempts": "1", "component_id": "",
            "spec": "Algebra|easy|2",
        }
        response = self.client.post("/eduassess/quizzes/", data)
        self.assertEqual(response.status_code, 302)
        quiz = self.Quiz.objects.get(title="Algebra Quiz")
        self.assertEqual(quiz.quiz_questions.count(), 2)
        self.assertEqual(quiz.total_marks, 4)
        # Shortfall: nothing saved, error lists the gap.
        data["title"] = "Too Big"
        data["spec"] = "Algebra|hard|3"
        response = self.client.post("/eduassess/quizzes/", data)
        self.assertEqual(response.status_code, 400)
        self.assertFalse(
            self.Quiz.objects.filter(title="Too Big").exists())
        self.assertIn("available 0", response.content.decode())

    def test_paper_has_no_answers_scheme_does(self):
        mcq = self.make_question()
        short = self.make_question(
            qtype="short", text="Solve x + 1 = 3.",
            options=[], answer_key="x = 2 secret model",
            explanation="Subtract one.", marks=3,
        )
        quiz = self.make_quiz([mcq, short])
        paper = self.client.get(f"/eduassess/quizzes/{quiz.pk}/paper/")
        self.assertEqual(paper.status_code, 200)
        body = paper.content.decode()
        self.assertIn("What is 2 + 2?", body)
        self.assertNotIn("x = 2 secret model", body)
        self.assertNotIn("Two plus two is four.", body)
        self.assertNotIn("Answer:", body)
        scheme = self.client.get(
            f"/eduassess/quizzes/{quiz.pk}/scheme/")
        self.assertEqual(scheme.status_code, 200)
        body = scheme.content.decode()
        self.assertIn("STAFF ONLY", body)
        self.assertIn("x = 2 secret model", body)
        for suffix in ("paper.pdf", "scheme.pdf"):
            response = self.client.get(
                f"/eduassess/quizzes/{quiz.pk}/{suffix}")
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.content.startswith(b"%PDF"))
        # Guardian cannot reach paper or scheme.
        self.client.force_login(self.guardian)
        for suffix in ("paper/", "scheme/"):
            self.assertEqual(
                self.client.get(
                    f"/eduassess/quizzes/{quiz.pk}/{suffix}"
                ).status_code,
                403,
            )

    # -- online attempts ------------------------------------------------

    def test_attempt_flow_auto_mark_and_isolation(self):
        mcq = self.make_question()
        short = self.make_question(
            qtype="short", text="Solve x + 1 = 3.",
            options=[], answer_key="x = 2", marks=3,
        )
        quiz = self.make_quiz([mcq, short])
        code = self.issue_code(quiz)
        attempt = self.QuizAttempt.objects.get(quiz=quiz)
        # Only the hash is stored.
        self.assertEqual(
            attempt.access_code_hash,
            hashlib.sha256(code.encode()).hexdigest(),
        )
        self.assertNotIn(code, attempt.access_code_hash)
        # Wrong code and unknown code: generic 404.
        self.assertEqual(
            self.anon.get("/eduassess/quiz/EAQ-XXXX-XXXX/")
            .status_code,
            404,
        )
        start_page = self.anon.get(f"/eduassess/quiz/{code}/")
        self.assertEqual(start_page.status_code, 200)
        self.assertNotIn(
            "Two plus two is four.", start_page.content.decode())
        self.anon.post(
            f"/eduassess/quiz/{code}/", {"action": "start"})
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "in_progress")
        page = self.anon.get(f"/eduassess/quiz/{code}/")
        body = page.content.decode()
        self.assertIn("What is 2 + 2?", body)
        self.assertNotIn("x = 2", body.replace("x + 1 = 3", ""))
        qq_mcq = quiz.quiz_questions.get(question=mcq)
        qq_short = quiz.quiz_questions.get(question=short)
        self.anon.post(f"/eduassess/quiz/{code}/", {
            "action": "submit",
            f"q_{qq_mcq.pk}": "B",
            f"q_{qq_short.pk}": "x is 2",
        })
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "submitted")
        self.assertEqual(attempt.auto_score, 2)
        self.assertIsNone(attempt.total_score)
        # One attempt: cannot restart or resubmit.
        self.anon.post(f"/eduassess/quiz/{code}/", {"action": "start"})
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "submitted")
        # Teacher marks the short answer.
        response = self.client.post(
            f"/eduassess/quizzes/{quiz.pk}/attempts/"
            f"{attempt.pk}/mark/",
            {f"mark_{qq_short.pk}": "2.5"},
        )
        self.assertIn(response.status_code, (200, 302))
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "marked")
        self.assertEqual(attempt.manual_score, 2.5)
        self.assertEqual(attempt.total_score, 4.5)
        self.assertEqual(attempt.max_score, 5)

    def test_attempt_disabled_quiz_and_deadline(self):
        mcq = self.make_question()
        quiz = self.make_quiz(
            [mcq], is_online_enabled=False, time_limit_minutes=30)
        code = self.issue_code(quiz)
        self.assertEqual(
            self.anon.get(f"/eduassess/quiz/{code}/").status_code,
            404,
        )
        quiz.is_online_enabled = True
        quiz.save()
        self.anon.post(f"/eduassess/quiz/{code}/", {"action": "start"})
        attempt = self.QuizAttempt.objects.get(quiz=quiz)
        self.assertIsNotNone(attempt.deadline_at)
        # Force the deadline into the past: submission expires.
        from django.utils import timezone

        attempt.deadline_at = timezone.now() - datetime.timedelta(
            minutes=1)
        attempt.save()
        qq = quiz.quiz_questions.get()
        self.anon.post(f"/eduassess/quiz/{code}/", {
            "action": "submit", f"q_{qq.pk}": "B",
        })
        attempt.refresh_from_db()
        self.assertEqual(attempt.status, "expired")
        self.assertIsNone(attempt.auto_score)

    def test_max_attempts_enforced_on_issue(self):
        quiz = self.make_quiz([self.make_question()])
        self.issue_code(quiz)
        response = self.client.post(
            f"/eduassess/quizzes/{quiz.pk}/",
            {"action": "issue_code",
             "student_id": str(self.ada.pk)},
        )
        self.assertEqual(
            self.QuizAttempt.objects.filter(quiz=quiz).count(), 1)
        self.assertNotRegex(
            response.content.decode(), r"EAQ-[A-Z2-9]{4}-[A-Z2-9]{4}")

    def test_apply_to_component_explicit_and_audited(self):
        component = self.AssessmentComponent.objects.create(
            name="Quiz 1", max_score=10, weight=1)
        mcq = self.make_question()
        quiz = self.make_quiz([mcq], component=component)
        code = self.issue_code(quiz)
        self.anon.post(f"/eduassess/quiz/{code}/", {"action": "start"})
        qq = quiz.quiz_questions.get()
        self.anon.post(f"/eduassess/quiz/{code}/", {
            "action": "submit", f"q_{qq.pk}": "B",
        })
        attempt = self.QuizAttempt.objects.get(quiz=quiz)
        self.assertEqual(attempt.status, "marked")
        # Not applied until staff explicitly act.
        self.assertEqual(self.ComponentScore.objects.count(), 0)
        self.client.post(
            f"/eduassess/quizzes/{quiz.pk}/attempts/"
            f"{attempt.pk}/apply-component/")
        row = self.ComponentScore.objects.get()
        self.assertEqual(row.student, self.ada)
        self.assertEqual(row.component, component)
        self.assertEqual(row.score, 10)  # 2/2 scaled to max 10
        attempt.refresh_from_db()
        self.assertIsNotNone(attempt.component_applied_at)
        self.assertTrue(self.AuditLog.objects.filter(
            action="quiz_score_applied_to_component").exists())

    # -- SMS results ------------------------------------------------------

    def test_sms_results_preview_and_csv(self):
        for student, ca, exam in (
            (self.ada, 32, 48), (self.bola, 20, 30),
        ):
            self.Score.objects.create(
                student=student, subject=self.maths,
                term=self.term, session=self.session,
                ca_score=ca, exam_score=exam,
                ca_max=40, exam_max=60,
            )
        params = {
            "class_id": str(self.class_a.pk),
            "term": self.term, "session": self.session,
            "position": "1",
        }
        page = self.client.get("/eduassess/sms-results/", params)
        self.assertEqual(page.status_code, 200)
        body = page.content.decode()
        self.assertIn("Ada Synthetic", body)
        self.assertIn("average", body)
        csv_response = self.client.get(
            "/eduassess/sms-results.csv", params)
        self.assertEqual(csv_response.status_code, 200)
        text = csv_response.content.decode()
        self.assertIn("student_id,name,phone,message", text)
        self.assertIn("S1", text)
        # Guardian cannot export result SMS.
        self.client.force_login(self.guardian)
        self.assertEqual(
            self.client.get(
                "/eduassess/sms-results.csv", params).status_code,
            403,
        )

    # -- backup -----------------------------------------------------------

    def test_backup_round_trip_questions_quiz_attempt(self):
        mcq = self.make_question()
        quiz = self.make_quiz([mcq])
        code = self.issue_code(quiz)
        backup = self.services.export_backup()
        self.assertIn("questions", backup["data"])
        self.assertIn("quizzes", backup["data"])
        self.assertIn("quiz_attempts", backup["data"])
        import json

        blob = json.dumps(backup)
        self.assertNotIn(code, blob)
        attempt = self.QuizAttempt.objects.get(quiz=quiz)
        self.assertNotIn(attempt.access_code_hash, blob)
        # Dry-run writes nothing; applying is idempotent.
        report = self.services.import_backup(backup, dry_run=True)
        self.assertEqual(report["errors"], [])
        report = self.services.import_backup(backup, dry_run=False)
        self.assertEqual(report["errors"], [])
        self.assertEqual(self.Question.objects.count(), 1)
        self.assertEqual(self.Quiz.objects.count(), 1)
        self.assertEqual(self.QuizAttempt.objects.count(), 1)
        # Old code still works only if hash was not rotated on
        # restore of an existing attempt; either way no crash.
        self.assertIn(
            self.anon.get(f"/eduassess/quiz/{code}/").status_code,
            (200, 404),
        )
