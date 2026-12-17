"""Seed the demo database with clearly synthetic data.

Creates one synthetic class, three synthetic students, three subjects,
scores across two terms of one session, one teacher-approved comment
and one pending comment (so the bulk ZIP includes one PDF and lists
the rest in its manifest). Safe to run repeatedly: every row is
``update_or_create``d on its natural key, so re-running changes no
counts. All names/IDs are labelled synthetic; no real student data.
"""
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.utils import timezone

from eduassess_django import services
from eduassess_django.models import (
    Attendance,
    CommentApproval,
    DomainRating,
    Remark,
    SchoolClass,
    Score,
    Student,
    Subject,
)

SESSION = "2026/2027"
TERMS = ("Term 1", "Term 2")
SUBJECTS = ("Mathematics", "English Language", "Basic Science")
# (student_id, synthetic name, {term: {subject: (ca, exam)}}) -- ca /40, exam /60.
STUDENTS = (
    (
        "SYNTH-001",
        "Synthetic Student One",
        {
            "Term 1": {"Mathematics": (34, 48), "English Language": (30, 44),
                       "Basic Science": (32, 45)},
            "Term 2": {"Mathematics": (36, 50), "English Language": (32, 46),
                       "Basic Science": (34, 48)},
        },
    ),
    (
        "SYNTH-002",
        "Synthetic Student Two",
        {
            "Term 1": {"Mathematics": (24, 33), "English Language": (27, 38),
                       "Basic Science": (22, 30)},
            "Term 2": {"Mathematics": (27, 37), "English Language": (29, 40),
                       "Basic Science": (25, 34)},
        },
    ),
    (
        "SYNTH-003",
        "Synthetic Student Three",
        {
            "Term 1": {"Mathematics": (16, 22), "English Language": (19, 26),
                       "Basic Science": (15, 21)},
            "Term 2": {"Mathematics": (19, 26), "English Language": (21, 29),
                       "Basic Science": (18, 24)},
        },
    ),
)
APPROVED_TEXT = (
    "Synthetic demo comment: steady progress across subjects this term; "
    "keep up the consistent effort."
)
PENDING_TEXT = (
    "Synthetic demo suggestion awaiting teacher review; this text must "
    "not print on any report card until a teacher approves it."
)


class Command(BaseCommand):
    help = "Seed synthetic demo data (idempotent; no real student data)."

    def handle(self, *args, **options):
        school_class, _ = SchoolClass.objects.update_or_create(
            name="Synthetic Demo Class",
            academic_year=SESSION,
            defaults={},
        )
        subjects = {
            name: Subject.objects.update_or_create(name=name, defaults={})[0]
            for name in SUBJECTS
        }
        students = {}
        score_count = 0
        for student_id, name, by_term in STUDENTS:
            student, _ = Student.objects.update_or_create(
                student_id=student_id,
                defaults={"full_name": name, "school_class": school_class,
                          "is_active": True},
            )
            students[student_id] = student
            for term in TERMS:
                for subject_name, (ca, exam) in by_term[term].items():
                    Score.objects.update_or_create(
                        student=student,
                        subject=subjects[subject_name],
                        term=term,
                        session=SESSION,
                        defaults={"ca_score": ca, "exam_score": exam,
                                  "ca_max": 40.0, "exam_max": 60.0},
                    )
                    score_count += 1

        # Synthetic teacher who "approved" the demo comment. Unusable
        # password: this account exists for attribution only, not login.
        teacher, created = get_user_model().objects.get_or_create(
            username="synthetic_demo_teacher",
            defaults={"is_staff": True, "first_name": "Synthetic",
                      "last_name": "Demo Teacher"},
        )
        if created:
            teacher.set_unusable_password()
            teacher.save(update_fields=["password"])

        CommentApproval.objects.update_or_create(
            student=students["SYNTH-001"],
            term="Term 1",
            session=SESSION,
            status=CommentApproval.Status.APPROVED,
            defaults={
                "suggestion_text": APPROVED_TEXT,
                "approved_text": APPROVED_TEXT,
                "provider": "mock",
                "teacher": teacher,
                "decided_at": timezone.now(),
            },
        )
        CommentApproval.objects.update_or_create(
            student=students["SYNTH-002"],
            term="Term 1",
            session=SESSION,
            status=CommentApproval.Status.PENDING,
            defaults={
                "suggestion_text": PENDING_TEXT,
                "approved_text": "",
                "provider": "mock",
                "teacher": None,
                "decided_at": None,
            },
        )

        # v0.4 report-card completeness for SYNTH-001, Term 2 (synthetic).
        demo_student = students["SYNTH-001"]
        Attendance.objects.update_or_create(
            student=demo_student, term="Term 2", session=SESSION,
            defaults={"days_present": 57, "days_absent": 3,
                      "total_days": 60, "recorded_by": teacher},
        )
        for domain, trait, rating in (
            ("affective", "Punctuality", 5),
            ("affective", "Cooperation", 4),
            ("psychomotor", "Handwriting", 4),
            ("psychomotor", "Sports and games", 3),
        ):
            DomainRating.objects.update_or_create(
                student=demo_student, term="Term 2", session=SESSION,
                domain=domain, trait=trait,
                defaults={"rating": rating, "rated_by": teacher},
            )
        Remark.objects.update_or_create(
            student=demo_student, term="Term 2", session=SESSION,
            role=Remark.Role.CLASS_TEACHER,
            defaults={
                "text": "Synthetic demo remark: focused and kind this term.",
                "author": teacher,
                "author_label": "Synthetic Demo Teacher",
            },
        )
        Remark.objects.update_or_create(
            student=demo_student, term="Term 2", session=SESSION,
            role=Remark.Role.PRINCIPAL,
            defaults={
                "text": "Synthetic demo remark: keep up the good work.",
                "author": teacher,
                "author_label": "Synthetic Demo Principal",
            },
        )
        services.ensure_role_groups()
        promotion = services.compute_promotion(
            demo_student, "Term 2", session=SESSION, actor=teacher
        )
        if not promotion.finalized:
            services.finalize_promotion(promotion, teacher)

        self.stdout.write(self.style.SUCCESS(
            "Synthetic demo data seeded (safe to re-run): "
            f"1 class, {len(students)} synthetic students, "
            f"{len(subjects)} subjects, {score_count} scores across "
            f"{' + '.join(TERMS)} of session {SESSION}, "
            "1 approved + 1 pending synthetic comment, attendance/domains/"
            "remarks/finalized promotion for SYNTH-001 Term 2."
        ))
        self.stdout.write(
            "Create your own staff login with: "
            "python manage.py createsuperuser"
        )
