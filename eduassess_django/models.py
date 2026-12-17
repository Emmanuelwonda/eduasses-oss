"""Database models for the EduAssess Django layer.

These rows are storage only. Weighted totals, grade bands, ranking and
AI comment validation all happen in the framework-free ``eduassess``
core (see ``eduassess_django.services`` for the bridge), so the rules
cannot drift between the CLI/core and the web layer.

No student data ships with this app; every row is created by the host
school through the admin, the CSV import view, or its own code.
"""
from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q

DEFAULT_TERM = "Term 1"
DEFAULT_SESSION = ""  # e.g. "2026/2027"; blank = unspecified (pre-v0.3 rows)


class SchoolClass(models.Model):
    """A class/arm within an academic year, e.g. "JSS 2" / "2026/2027"."""

    name = models.CharField(max_length=100)
    academic_year = models.CharField(max_length=20, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name", "academic_year"]
        unique_together = [("name", "academic_year")]
        verbose_name = "school class"
        verbose_name_plural = "school classes"

    def __str__(self):
        if self.academic_year:
            return f"{self.name} ({self.academic_year})"
        return self.name


class Student(models.Model):
    """A student. ``student_id`` is the school's own identifier."""

    student_id = models.CharField(max_length=64, unique=True)
    full_name = models.CharField(max_length=200)
    school_class = models.ForeignKey(
        SchoolClass,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="students",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["full_name", "student_id"]

    def __str__(self):
        return f"{self.full_name} ({self.student_id})"


class Subject(models.Model):
    """A subject taught by the school, e.g. "Mathematics"."""

    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=20, null=True, blank=True, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class Score(models.Model):
    """One student's raw CA + exam marks for one subject in one term/session.

    Raw marks are stored alongside their maximums so the core gradebook
    can normalise them; the weighted total itself is never stored, it
    is always recomputed by the core from these inputs.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="scores"
    )
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="scores"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    ca_score = models.FloatField()
    exam_score = models.FloatField()
    ca_max = models.FloatField(default=40.0)
    exam_max = models.FloatField(default=60.0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__full_name", "subject__name", "session", "term"]
        unique_together = [("student", "subject", "term", "session")]
        constraints = [
            models.CheckConstraint(
                condition=Q(ca_max__gt=0) & Q(exam_max__gt=0),
                name="eduassess_score_maximums_positive",
            ),
            models.CheckConstraint(
                condition=Q(ca_score__gte=0) & Q(ca_score__lte=F("ca_max")),
                name="eduassess_ca_score_within_max",
            ),
            models.CheckConstraint(
                condition=Q(exam_score__gte=0) & Q(exam_score__lte=F("exam_max")),
                name="eduassess_exam_score_within_max",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.ca_max is not None and self.ca_max <= 0:
            errors["ca_max"] = "CA maximum must be positive."
        if self.exam_max is not None and self.exam_max <= 0:
            errors["exam_max"] = "Exam maximum must be positive."
        if (
            self.ca_score is not None
            and self.ca_max is not None
            and not 0 <= self.ca_score <= self.ca_max
        ):
            errors["ca_score"] = "CA score must be between 0 and the CA maximum."
        if (
            self.exam_score is not None
            and self.exam_max is not None
            and not 0 <= self.exam_score <= self.exam_max
        ):
            errors["exam_score"] = (
                "Exam score must be between 0 and the exam maximum."
            )
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return (
            f"{self.student} - {self.subject} ({period}): "
            f"CA {self.ca_score}/{self.ca_max}, "
            f"exam {self.exam_score}/{self.exam_max}"
        )


class CommentApproval(models.Model):
    """An AI-suggested report comment and the teacher's decision on it.

    A suggestion starts ``pending``. Only ``approved`` text (approved
    as-is) or ``edited`` text (teacher-edited, then approved) may be
    printed on a report card; ``pending`` and ``rejected`` text must
    never be. That gate is enforced in ``services``/``views``, mirroring
    ``eduassess.ai.CommentWorkflow`` in the core.
    """

    class Status(models.TextChoices):
        PENDING = "pending", "Pending teacher review"
        APPROVED = "approved", "Approved as suggested"
        EDITED = "edited", "Edited and approved"
        REJECTED = "rejected", "Rejected"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="comment_approvals"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    suggestion_text = models.TextField()
    approved_text = models.TextField(blank=True, default="")
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    # Provider label only (e.g. "mock"); never an API key.
    provider = models.CharField(max_length=100, default="mock")
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="eduassess_comment_approvals",
        help_text="Teacher who approved, edited or rejected the suggestion.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    @property
    def is_printable(self):
        """True only when a teacher has approved (possibly edited) text."""
        return self.status in (self.Status.APPROVED, self.Status.EDITED) and bool(
            self.approved_text.strip()
        )

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return f"Comment for {self.student} ({period}): {self.status}"


class AuditLog(models.Model):
    """Append-only record of imports and comment decisions."""

    action = models.CharField(max_length=50)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="eduassess_audit_logs",
    )
    actor_label = models.CharField(max_length=200, blank=True, default="")
    student = models.ForeignKey(
        Student,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_logs",
    )
    comment_approval = models.ForeignKey(
        CommentApproval,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="audit_logs",
    )
    detail = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} by {self.actor_label or self.actor or 'system'}"
