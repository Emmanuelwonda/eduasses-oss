"""Database models for the EduAssess Django layer.

These rows are storage only. Weighted totals, grade bands, ranking and
AI comment validation all happen in the framework-free ``eduassess``
core (see ``eduassess_django.services`` for the bridge), so the rules
cannot drift between the CLI/core and the web layer.

No student data ships with this app; every row is created by the host
school through the admin, the CSV import view, or its own code.
"""
from datetime import timezone as _dt_timezone

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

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
    # v1.9: optional house name for behaviour-points house totals.
    # Blank (the default) means no house; class totals are used.
    house = models.CharField(max_length=100, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["full_name", "student_id"]
        indexes = [
            # Ranked results filter active students, optionally by class.
            models.Index(
                fields=["school_class", "is_active"],
                name="edu_student_class_active_idx",
            ),
        ]

    def __str__(self):
        return f"{self.full_name} ({self.student_id})"


class Subject(models.Model):
    """A subject taught by the school, e.g. "Mathematics"."""

    name = models.CharField(max_length=100, unique=True)
    code = models.CharField(max_length=20, null=True, blank=True, unique=True)
    # v1.5 tertiary GPA mode: credit units for this subject, or null
    # (the default) for no GPA contribution. With no units anywhere,
    # GPA/CGPA surfaces stay hidden and behaviour is unchanged.
    credit_units = models.FloatField(
        null=True, blank=True, default=None,
        help_text=(
            "Tertiary credit units for GPA/CGPA. Blank = this subject "
            "does not count toward GPA."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(credit_units__isnull=True)
                | Q(credit_units__gt=0),
                name="eduassess_subject_credit_units_positive",
            ),
        ]

    def clean(self):
        super().clean()
        if self.credit_units is not None and self.credit_units <= 0:
            raise ValidationError({
                "credit_units": "Credit units must be positive, or "
                                "blank for no GPA contribution.",
            })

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
    # v1.8: optional learning-objective links; this score then counts
    # as mastery evidence for those objectives.
    objectives = models.ManyToManyField(
        "LearningObjective", blank=True, related_name="scores",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__full_name", "subject__name", "session", "term"]
        unique_together = [("student", "subject", "term", "session")]
        indexes = [
            # One student's scores for a period (report cards); the
            # unique index above leads with subject before term, so it
            # does not serve student+term+session lookups well.
            models.Index(
                fields=["student", "term", "session"],
                name="edu_score_student_period_idx",
            ),
            # Whole-cohort period scans (broadsheet/analytics) and the
            # score grid's subject+period slice.
            models.Index(
                fields=["session", "term", "subject"],
                name="edu_score_period_subject_idx",
            ),
        ]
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
    # v0.5 AI provenance: which prompt/style/language produced this
    # suggestion, and usage exactly as the provider reported it.
    # Null usage means the provider reported none (unknown) -- token
    # counts and cost are never estimated or invented.
    prompt_version = models.CharField(max_length=100, blank=True, default="")
    style = models.CharField(max_length=20, default="encouraging")
    language = models.CharField(max_length=20, default="en")
    prompt_tokens = models.PositiveIntegerField(null=True, blank=True)
    completion_tokens = models.PositiveIntegerField(null=True, blank=True)
    total_tokens = models.PositiveIntegerField(null=True, blank=True)
    cost_usd = models.FloatField(
        null=True, blank=True,
        help_text="Only when the provider itself reports a cost.",
    )
    teacher = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="eduassess_comment_approvals",
        help_text="Teacher who approved, edited or rejected the suggestion.",
    )
    generated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="eduassess_generated_comments",
        help_text=(
            "Staff user who requested the suggestion. Used by the "
            "optional separation-of-duties rule: the generator cannot "
            "approve their own comment."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    decided_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            # Dashboard pending/approved counts per period.
            models.Index(
                fields=["status", "term", "session"],
                name="edu_comment_status_period_idx",
            ),
            # Latest approved comment for one student/period.
            models.Index(
                fields=["student", "term", "session", "status"],
                name="edu_comment_student_period_idx",
            ),
        ]

    @property
    def usage(self):
        """Provider-reported usage dict; values are None when unknown."""
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": self.cost_usd,
        }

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
        indexes = [
            # Audit viewer filters by action, newest first.
            models.Index(
                fields=["action", "-created_at"],
                name="edu_audit_action_created_idx",
            ),
            # Unfiltered newest-first listing (dashboard, viewer).
            models.Index(
                fields=["-created_at", "-id"],
                name="edu_audit_created_idx",
            ),
        ]

    def __str__(self):
        return f"{self.created_at:%Y-%m-%d %H:%M} {self.action} by {self.actor_label or self.actor or 'system'}"


class Attendance(models.Model):
    """Recorded attendance for one student in one term/session.

    Counts are exactly what the school recorded; the percentage is
    computed by the core (``eduassess.domains.AttendanceSummary``),
    never stored, so it cannot drift from the counts.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="attendance_records"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    days_present = models.PositiveIntegerField()
    days_absent = models.PositiveIntegerField()
    total_days = models.PositiveIntegerField(
        help_text="Days school was open; must be >= present + absent."
    )
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_attendance_records",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__full_name", "session", "term"]
        unique_together = [("student", "term", "session")]
        constraints = [
            models.CheckConstraint(
                condition=Q(total_days__gt=0),
                name="eduassess_attendance_total_positive",
            ),
            models.CheckConstraint(
                condition=Q(days_present__lte=F("total_days"))
                & Q(days_absent__lte=F("total_days")),
                name="eduassess_attendance_within_total",
            ),
        ]
        verbose_name_plural = "attendance"

    def clean(self):
        super().clean()
        if None not in (self.days_present, self.days_absent, self.total_days):
            if self.total_days <= 0:
                raise ValidationError({"total_days": "Total days must be positive."})
            if self.days_present + self.days_absent > self.total_days:
                raise ValidationError(
                    "Days present + absent must not exceed total school days."
                )

    @property
    def percentage(self):
        if not self.total_days:
            return None
        return round(self.days_present / self.total_days * 100.0, 2)

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return (
            f"{self.student} attendance ({period}): "
            f"{self.days_present}/{self.total_days} present"
        )


class DomainRating(models.Model):
    """One affective/psychomotor trait rating (1-5) for a term.

    Trait lists are configured by the school (core ``DomainConfig``,
    overridable via the ``EDUASSESS_DOMAIN_TRAITS`` setting); example
    traits in the core are labelled examples, not a national list.
    """

    class Domain(models.TextChoices):
        AFFECTIVE = "affective", "Affective"
        PSYCHOMOTOR = "psychomotor", "Psychomotor"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="domain_ratings"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    domain = models.CharField(max_length=20, choices=Domain.choices)
    trait = models.CharField(max_length=100)
    rating = models.PositiveSmallIntegerField(
        help_text="Whole number from 1 (lowest) to 5 (highest)."
    )
    rated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_domain_ratings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__full_name", "session", "term", "domain", "trait"]
        unique_together = [("student", "term", "session", "domain", "trait")]
        constraints = [
            models.CheckConstraint(
                condition=Q(rating__gte=1) & Q(rating__lte=5),
                name="eduassess_domain_rating_1_to_5",
            ),
        ]

    def clean(self):
        super().clean()
        if self.rating is not None and not 1 <= self.rating <= 5:
            raise ValidationError({"rating": "Rating must be from 1 to 5."})
        if self.trait and not self.trait.strip():
            raise ValidationError({"trait": "Trait must not be empty."})

    def __str__(self):
        return f"{self.student} {self.domain} {self.trait}: {self.rating}/5"


class Remark(models.Model):
    """Class-teacher or principal remark, always attributed to an author."""

    class Role(models.TextChoices):
        CLASS_TEACHER = "class_teacher", "Class teacher"
        PRINCIPAL = "principal", "Principal"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="remarks"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    role = models.CharField(max_length=20, choices=Role.choices)
    text = models.TextField()
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_remarks",
    )
    author_label = models.CharField(
        max_length=200,
        help_text="Display name printed with the remark, e.g. 'Mrs A. Bello'.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__full_name", "session", "term", "role"]
        unique_together = [("student", "term", "session", "role")]

    def clean(self):
        super().clean()
        errors = {}
        if self.text is not None and not self.text.strip():
            errors["text"] = "Remark text must not be empty."
        if self.author_label is not None and not self.author_label.strip():
            errors["author_label"] = "The remark author must be identified."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"{self.get_role_display()} remark for {self.student} by {self.author_label}"


class PromotionDecision(models.Model):
    """Promotion decision for one student/term, engine- or human-made.

    ``decision``/``reasons`` come from the core engine
    (``eduassess.domains.evaluate_promotion``) under the school's
    configured rules, or are recorded by an authorised approver when
    finalising. ``finalized`` decisions are the ones printed; a
    ``review`` decision must be resolved by a human approver.
    """

    class Decision(models.TextChoices):
        PROMOTED = "promoted", "Promoted"
        NOT_PROMOTED = "not_promoted", "Not promoted"
        REVIEW = "review", "Review required"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="promotion_decisions"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    decision = models.CharField(max_length=20, choices=Decision.choices)
    reasons = models.JSONField(default=list, blank=True)
    average = models.FloatField(null=True, blank=True)
    failed_subjects = models.JSONField(default=list, blank=True)
    finalized = models.BooleanField(default=False)
    decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_promotion_decisions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    finalized_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["student__full_name", "session", "term"]
        unique_together = [("student", "term", "session")]

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        state = "finalized" if self.finalized else "draft"
        return f"{self.student} promotion ({period}): {self.decision} ({state})"


# ---------------------------------------------------------------------------
# v0.6: guardian access links, API keys, notification outbox
# ---------------------------------------------------------------------------

def _as_utc_naive(value):
    """Normalise a datetime for comparison (aware -> naive UTC)."""
    if value is not None and value.tzinfo is not None:
        return value.astimezone(_dt_timezone.utc).replace(tzinfo=None)
    return value


class GuardianAccessLink(models.Model):
    """A revocable, expiring link letting a guardian view one report.

    Only the SHA-256 hash of the raw token is stored (``token_hash``);
    the raw token is shown once when the link is issued (see
    ``services.issue_guardian_link``) and can never be recovered from
    the database. A leaked database therefore leaks no usable links.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="guardian_links"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    label = models.CharField(
        max_length=100, blank=True, default="",
        help_text="Who this link was issued to, e.g. 'Mother'.",
    )
    token_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()
    revoked_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_guardian_links",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    last_accessed_at = models.DateTimeField(null=True, blank=True)
    access_count = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ["-created_at", "-id"]
        # token_hash is unique, so token resolution is already indexed.
        indexes = [
            # Staff list of one student's links, newest first.
            models.Index(
                fields=["student", "-created_at"],
                name="edu_guardian_student_idx",
            ),
            # Expiry/revocation sweeps over active links.
            models.Index(
                fields=["expires_at", "revoked_at"],
                name="edu_guardian_expiry_idx",
            ),
        ]

    @property
    def is_active(self, now=None):
        """True while unrevoked and unexpired."""
        if self.revoked_at is not None:
            return False
        if self.expires_at is None:
            return False
        moment = _as_utc_naive(now or timezone.now())
        return _as_utc_naive(self.expires_at) > moment

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        state = "active" if self.is_active else "inactive"
        return f"Guardian link for {self.student} ({period}): {state}"


class ApiKey(models.Model):
    """An API key for programmatic access, stored only as a hash.

    ``prefix`` (the first characters of the raw key) is kept so staff
    can identify a key in lists/audit logs; it is far too short to
    authenticate with. The raw key is shown once at creation (see
    ``services.create_api_key``) and never stored or logged.
    """

    class Scope(models.TextChoices):
        READ = "read", "Read only"
        GENERATE = "generate", "Read and generate"

    name = models.CharField(max_length=100)
    prefix = models.CharField(max_length=16)
    key_hash = models.CharField(max_length=64, unique=True)
    scope = models.CharField(
        max_length=20, choices=Scope.choices, default=Scope.READ
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_api_keys",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    revoked_at = models.DateTimeField(null=True, blank=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    @property
    def is_active(self):
        """True while the key has not been revoked."""
        return self.revoked_at is None

    def __str__(self):
        state = "active" if self.is_active else "revoked"
        return f"API key {self.name} ({self.prefix}..., {self.scope}, {state})"


class NotificationOutbox(models.Model):
    """A queued report notification. EduAssess itself never sends.

    Rows are created by ``services.queue_report_notification`` with
    status ``pending`` only when the school has marked the channel
    configured (``EDUASSESS_NOTIFICATION_<CHANNEL>_CONFIGURED``);
    otherwise ``not_configured``, honestly recording that no sender
    is wired up. Delivery, if any, is the host school's own sender
    reading this outbox (see the ``list_notification_outbox``
    management command); ``sent``/``failed`` are recorded by that
    sender or an operator, never claimed by EduAssess. v1.6 adds the
    opt-in ``dispatch_outbox`` command: dry-run by default, and with
    ``--send`` it dispatches ``pending`` email rows through the host
    project's own Django email settings (no credentials are stored
    here), recording ``sent_at`` only on backend success and
    ``retry_count``/``last_error`` on failure. Announcement rows
    (channel/status ``announcement``/``recorded``) are never
    dispatched.
    """

    class Channel(models.TextChoices):
        EMAIL = "email", "Email"
        SMS = "sms", "SMS"
        WHATSAPP = "whatsapp", "WhatsApp"

    class Status(models.TextChoices):
        PENDING = "pending", "Pending"
        NOT_CONFIGURED = "not_configured", "Not configured"
        SENT = "sent", "Sent"
        FAILED = "failed", "Failed"

    student = models.ForeignKey(
        Student,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="notification_outbox",
    )
    channel = models.CharField(max_length=20, choices=Channel.choices)
    recipient = models.CharField(max_length=254)
    subject = models.CharField(max_length=200, blank=True, default="")
    body = models.TextField()
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.NOT_CONFIGURED
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    detail = models.TextField(blank=True, default="")
    # v1.6 dispatch bookkeeping (dispatch_outbox command). ``sent_at``
    # is set only when the host email backend reports success;
    # failures keep the row pending and record the truncated error.
    retry_count = models.PositiveIntegerField(default=0)
    last_error = models.TextField(blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_notification_outbox",
    )

    class Meta:
        ordering = ["created_at", "id"]
        indexes = [
            # Sender drains open rows oldest-first by status.
            models.Index(
                fields=["status", "created_at"],
                name="edu_outbox_status_created_idx",
            ),
        ]
        verbose_name = "notification outbox entry"
        verbose_name_plural = "notification outbox"

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return (
            f"{self.channel} notification to {self.recipient or '(no recipient)'} "
            f"({period}): {self.status}"
        )


# ---------------------------------------------------------------------------
# v0.7: school settings singleton
# ---------------------------------------------------------------------------

class SchoolSettings(models.Model):
    """School-wide grading/domain/promotion settings (singleton, pk=1).

    Resolution order lives in ``services.effective_school_settings``:
    this row when it exists, then ``EDUASSESS_*`` Django settings,
    then the core defaults. With no row, behaviour is exactly the
    pre-v0.7 behaviour. The JSON fields are empty by default, meaning
    "fall back" for that piece; weights/maximums always apply once a
    row exists. Validation (weights sum to 100, bands sorted and
    non-overlapping within 0..100, trait names non-empty, promotion
    numbers in range) is ``services.school_settings_errors`` so the
    model, the settings page and backup restore share one rule set.
    v0.8 adds branding (name/motto/address/colour/logo) and report
    layout fields on the same row, resolved by
    ``services.effective_branding`` / ``effective_layout``.
    """

    ca_weight = models.FloatField(default=40.0)
    exam_weight = models.FloatField(default=60.0)
    ca_max = models.FloatField(default=40.0)
    exam_max = models.FloatField(default=60.0)
    grade_bands = models.JSONField(
        default=list, blank=True,
        help_text=(
            '[{"label": "A", "minimum": 70, "maximum": 100}, ...], '
            "highest band first. Empty = core example bands."
        ),
    )
    domain_traits = models.JSONField(
        default=dict, blank=True,
        help_text=(
            '{"affective": [...], "psychomotor": [...]}. '
            "Empty = EDUASSESS_DOMAIN_TRAITS setting / core examples."
        ),
    )
    promotion_rules = models.JSONField(
        default=dict, blank=True,
        help_text=(
            '{"min_average": 40, "max_failed_subjects": 2, '
            '"pass_mark": 40, "core_subjects": [...], '
            '"core_pass_mark": 40}. Empty = EDUASSESS_PROMOTION_RULES '
            "setting / core defaults."
        ),
    )
    # v1.5 tertiary GPA mode + intervention thresholds. Empty means
    # the labelled core examples (an example 5.0 grade-point scale;
    # example intervention thresholds with no core subjects, so the
    # below-pass rule is off until a school names its core subjects).
    gpa_scale = models.JSONField(
        default=list, blank=True,
        help_text=(
            '[{"label": "A", "minimum": 70, "maximum": 100, '
            '"points": 5}, ...]. Empty = core example 5.0 scale '
            "(an example, not any institution's scale)."
        ),
    )
    intervention_rules = models.JSONField(
        default=dict, blank=True,
        help_text=(
            '{"core_subjects": [...], "core_pass_mark": 40, '
            '"decline_points": 10, "attendance_min_percent": 75}. '
            "Empty = core example thresholds (no core subjects)."
        ),
    )
    # v0.8 branding + report layout. Blank text fields fall back to
    # the EDUASSESS_BRANDING / EDUASSESS_REPORT_LAYOUT Django settings
    # dicts, then core defaults (see services.effective_branding /
    # effective_layout). Validation of the colour, logo URL and layout
    # values is the core's (eduassess.branding), via
    # services.branding_layout_errors in clean() below.
    school_name = models.CharField(
        max_length=120, blank=True, default="",
        help_text="Printed on report cards. Blank = EDUASSESS_SCHOOL_NAME "
                  "setting / branding dict / 'School'.",
    )
    motto = models.CharField(max_length=200, blank=True, default="")
    address = models.CharField(max_length=300, blank=True, default="")
    primary_colour = models.CharField(
        max_length=20, default="#1a5276",
        help_text="Hex colour for report/dashboard headers, e.g. #1a5276.",
    )
    logo_url = models.CharField(
        max_length=2048, blank=True, default="",
        help_text="http(s) URL or relative path of the school logo (optional). "
                  "The image is referenced, never fetched or stored.",
    )
    report_layout = models.CharField(
        max_length=20, default="classic",
        choices=[("classic", "Classic"), ("compact", "Compact")],
    )
    show_domains = models.BooleanField(default=True)
    show_attendance = models.BooleanField(default=True)
    show_remarks = models.BooleanField(default=True)
    show_promotion = models.BooleanField(default=True)
    show_position = models.BooleanField(default=True)
    report_footer_text = models.CharField(
        max_length=300, blank=True, default="",
        help_text="Optional line printed at the foot of report cards.",
    )
    # v1.9: school-configured currency label printed on fee
    # invoices/receipts (e.g. a symbol or code the school chooses).
    # It is a label only -- EduAssess never converts amounts.
    # Blank falls back to EDUASSESS_CURRENCY_LABEL, then "".
    currency_label = models.CharField(
        max_length=20, blank=True, default="",
        help_text=(
            "Currency label for fee invoices/receipts, configured "
            "by the school (label only; no conversion). Blank = "
            "EDUASSESS_CURRENCY_LABEL setting."
        ),
    )
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_school_settings",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "school settings"
        verbose_name_plural = "school settings"

    def clean(self):
        super().clean()
        from .services import school_settings_errors

        errors = school_settings_errors({
            "ca_weight": self.ca_weight,
            "exam_weight": self.exam_weight,
            "ca_max": self.ca_max,
            "exam_max": self.exam_max,
            "grade_bands": self.grade_bands,
            "domain_traits": self.domain_traits,
            "promotion_rules": self.promotion_rules,
            "gpa_scale": self.gpa_scale,
            "intervention_rules": self.intervention_rules,
            "school_name": self.school_name,
            "motto": self.motto,
            "address": self.address,
            "primary_colour": self.primary_colour,
            "logo_url": self.logo_url,
            "report_layout": self.report_layout,
            "show_domains": self.show_domains,
            "show_attendance": self.show_attendance,
            "show_remarks": self.show_remarks,
            "show_promotion": self.show_promotion,
            "show_position": self.show_position,
            "report_footer_text": self.report_footer_text,
            "currency_label": self.currency_label,
        })
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        # Singleton: there is only ever one settings row.
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        """The stored row, or an unsaved instance carrying defaults.

        Reading settings never writes: the row is created only when
        staff actually save the school-settings page (or a backup
        restore brings one).
        """
        return cls.objects.order_by("pk").first() or cls()

    def __str__(self):
        return (
            f"School settings (CA {self.ca_weight:g}% / exam "
            f"{self.exam_weight:g}%, maximums {self.ca_max:g}/"
            f"{self.exam_max:g})"
        )


# ---------------------------------------------------------------------------
# v1.1: teacher scope assignments
# ---------------------------------------------------------------------------

class TeacherAssignment(models.Model):
    """One staff user's assignment to a class (optionally one subject).

    ``subject=None`` means the whole class (every subject); a subject
    assignment covers only that subject in that class (score grid and
    imports), while class-level surfaces (results, student pages)
    treat any assignment to the class as access to the class.
    Assignments only restrict anyone when the host enables
    ``EDUASSESS_ENFORCE_TEACHER_SCOPE`` (default off; see
    ``services.teacher_scope_enabled``). Approvers and superusers are
    exempt from enforcement. Manage rows in the Django admin.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="eduassess_teacher_assignments",
    )
    school_class = models.ForeignKey(
        SchoolClass,
        on_delete=models.CASCADE,
        related_name="teacher_assignments",
    )
    subject = models.ForeignKey(
        Subject,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="teacher_assignments",
        help_text="Blank = the whole class (all subjects).",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["user__username", "school_class__name", "subject__name"]
        constraints = [
            # One row per user+class+subject. A plain unique_together
            # would not stop duplicate whole-class rows, because SQL
            # treats NULL subjects as distinct; the conditional
            # constraint below closes that hole.
            models.UniqueConstraint(
                fields=["user", "school_class", "subject"],
                name="edu_teacher_assignment_unique",
            ),
            models.UniqueConstraint(
                fields=["user", "school_class"],
                condition=Q(subject__isnull=True),
                name="edu_teacher_assignment_whole_unique",
            ),
        ]
        indexes = [
            models.Index(
                fields=["user", "school_class"],
                name="edu_teacher_assign_user_idx",
            ),
            models.Index(
                fields=["school_class", "subject"],
                name="edu_teacher_assign_class_idx",
            ),
        ]

    def __str__(self):
        scope = self.subject.name if self.subject_id else "whole class"
        return f"{self.user} -> {self.school_class} ({scope})"


# ---------------------------------------------------------------------------
# v1.2: daily attendance register, subject registration, promotion batch
# ---------------------------------------------------------------------------

class AttendanceRecord(models.Model):
    """One student's attendance status on one school day (v1.2).

    Distinct from :class:`Attendance`, which is the explicit term
    summary a school records by hand. Precedence on report cards: an
    explicit ``Attendance`` summary for the term/session wins; when
    none exists, the summary is derived from these daily records
    whose date falls in the term window the host supplies (see
    ``registers.derived_attendance_summary``). ``term``/``session``
    are stored on each record so derivation needs no date-range
    guessing about the school's calendar.
    """

    class Status(models.TextChoices):
        PRESENT = "present", "Present"
        ABSENT = "absent", "Absent"
        LATE = "late", "Late"
        EXCUSED = "excused", "Excused"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="daily_attendance"
    )
    date = models.DateField()
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    status = models.CharField(
        max_length=10, choices=Status.choices, default=Status.PRESENT
    )
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_attendance_marks",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "student__full_name"]
        unique_together = [("student", "date")]
        indexes = [
            models.Index(
                fields=["student", "term", "session"],
                name="edu_attrec_student_period_idx",
            ),
            models.Index(
                fields=["date", "status"], name="edu_attrec_date_status_idx"
            ),
        ]

    def __str__(self):
        return f"{self.student} {self.date}: {self.status}"


class StudentSubjectRegistration(models.Model):
    """A student's registration for one subject in one term/session.

    When *any* registrations exist for a student in a term/session,
    only registered subjects count toward that student's results,
    broadsheet row, analytics and report card for the period; scores
    in unregistered subjects are kept in the database and flagged as
    import warnings, never silently dropped. When no registrations
    exist for the student/period, behaviour is exactly as before
    v1.2 (every scored subject counts).
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="subject_registrations"
    )
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="student_registrations"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    is_elective = models.BooleanField(
        default=False,
        help_text="True when chosen per-student rather than class-wide.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["student__full_name", "session", "term", "subject__name"]
        unique_together = [("student", "subject", "term", "session")]
        indexes = [
            models.Index(
                fields=["student", "term", "session"],
                name="edu_subreg_student_period_idx",
            ),
            models.Index(
                fields=["term", "session", "subject"],
                name="edu_subreg_period_subject_idx",
            ),
        ]

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return f"{self.student} registered for {self.subject} ({period})"


class PromotionRecord(models.Model):
    """Audit record of one applied promotion-batch move (v1.2).

    Written once per student per term/session when the batch workflow
    applies a finalized decision: who confirmed it, whether it
    overrode the engine (and the mandatory reason), and the class
    move that resulted. The unique constraint makes re-applying the
    batch idempotent — a student already recorded is skipped, never
    moved twice.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="promotion_records"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    decision = models.CharField(
        max_length=20, choices=PromotionDecision.Decision.choices
    )
    engine_decision = models.CharField(
        max_length=20, choices=PromotionDecision.Decision.choices
    )
    overridden = models.BooleanField(default=False)
    override_reason = models.TextField(blank=True, default="")
    from_class = models.ForeignKey(
        SchoolClass, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="promotion_records_from",
    )
    to_class = models.ForeignKey(
        SchoolClass, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="promotion_records_to",
    )
    applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_promotion_records",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at", "student__full_name"]
        unique_together = [("student", "term", "session")]

    def clean(self):
        super().clean()
        if self.overridden and not (self.override_reason or "").strip():
            raise ValidationError(
                {"override_reason": "An override needs a recorded reason."}
            )

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return f"{self.student} promotion applied ({period}): {self.decision}"


# ---------------------------------------------------------------------------
# v1.3: score moderation
# ---------------------------------------------------------------------------

class ModerationRecord(models.Model):
    """One proposed change to a recorded score, with its decision.

    The workflow (``eduassess_django.moderation``) is: a staff member
    proposes new CA/exam marks for an existing ``Score`` with a
    mandatory reason; an approver approves or rejects; approving
    writes the proposed marks onto the ``Score`` row, and an approved
    record can later be reversed, which restores the original marks.
    The original marks (and their maximums, copied from the score at
    proposal time) live on this record forever, so the pre-moderation
    values are never lost even though results/broadsheets read the
    moderated ``Score``. Only ``approved`` records mark a subject as
    moderated in results/broadsheet output; ``reversed`` records no
    longer do. Staff links are nullable with label copies alongside,
    matching the backup/restore convention (backups carry labels, not
    user accounts).
    """

    class Status(models.TextChoices):
        PROPOSED = "proposed", "Proposed"
        APPROVED = "approved", "Approved"
        REJECTED = "rejected", "Rejected"
        REVERSED = "reversed", "Reversed"

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="moderation_records"
    )
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="moderation_records"
    )
    score = models.ForeignKey(
        Score, null=True, blank=True, on_delete=models.SET_NULL,
        related_name="moderation_records",
        help_text="The score row this proposal targets, when it still exists.",
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    original_ca_score = models.FloatField()
    original_exam_score = models.FloatField()
    original_ca_max = models.FloatField(default=40.0)
    original_exam_max = models.FloatField(default=60.0)
    proposed_ca_score = models.FloatField()
    proposed_exam_score = models.FloatField()
    reason = models.TextField(
        help_text="Why the recorded marks should change. Mandatory."
    )
    proposer = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_moderation_proposals",
    )
    proposer_label = models.CharField(max_length=200, blank=True, default="")
    approver = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_moderation_decisions",
        help_text="Staff member who approved or rejected the proposal.",
    )
    approver_label = models.CharField(max_length=200, blank=True, default="")
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PROPOSED
    )
    decision_note = models.TextField(blank=True, default="")
    reversed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_moderation_reversals",
    )
    reversed_by_label = models.CharField(max_length=200, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    decided_at = models.DateTimeField(null=True, blank=True)
    reversed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [
            # Moderation queue per period/status.
            models.Index(
                fields=["status", "term", "session"],
                name="edu_mod_status_period_idx",
            ),
            # Moderated-marker lookup for one student/period.
            models.Index(
                fields=["student", "term", "session", "status"],
                name="edu_mod_student_period_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(original_ca_max__gt=0)
                & Q(original_exam_max__gt=0),
                name="eduassess_moderation_maximums_positive",
            ),
            models.CheckConstraint(
                condition=Q(original_ca_score__gte=0)
                & Q(original_ca_score__lte=F("original_ca_max"))
                & Q(original_exam_score__gte=0)
                & Q(original_exam_score__lte=F("original_exam_max")),
                name="eduassess_moderation_original_within_max",
            ),
            models.CheckConstraint(
                condition=Q(proposed_ca_score__gte=0)
                & Q(proposed_ca_score__lte=F("original_ca_max"))
                & Q(proposed_exam_score__gte=0)
                & Q(proposed_exam_score__lte=F("original_exam_max")),
                name="eduassess_moderation_proposed_within_max",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.reason is not None and not self.reason.strip():
            errors["reason"] = "A moderation reason is mandatory."
        for field, maximum in (
            ("original_ca_score", self.original_ca_max),
            ("proposed_ca_score", self.original_ca_max),
            ("original_exam_score", self.original_exam_max),
            ("proposed_exam_score", self.original_exam_max),
        ):
            value = getattr(self, field)
            if value is not None and maximum is not None:
                if not 0 <= value <= maximum:
                    errors[field] = (
                        f"{field.replace('_', ' ')} must be between 0 "
                        f"and {maximum:g}."
                    )
        if (
            self.proposed_ca_score is not None
            and self.original_ca_score is not None
            and self.proposed_exam_score is not None
            and self.original_exam_score is not None
            and self.proposed_ca_score == self.original_ca_score
            and self.proposed_exam_score == self.original_exam_score
        ):
            errors["proposed_ca_score"] = (
                "The proposed marks are identical to the original "
                "marks; there is nothing to moderate."
            )
        if errors:
            raise ValidationError(errors)

    @property
    def ca_delta(self):
        """Proposed minus original CA mark."""
        return round(self.proposed_ca_score - self.original_ca_score, 2)

    @property
    def exam_delta(self):
        """Proposed minus original exam mark."""
        return round(self.proposed_exam_score - self.original_exam_score, 2)

    @property
    def is_applied(self):
        """True while this record's proposed marks are on the score."""
        return self.status == self.Status.APPROVED

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return (
            f"Moderation for {self.student} {self.subject} ({period}): "
            f"CA {self.original_ca_score:g}->{self.proposed_ca_score:g}, "
            f"exam {self.original_exam_score:g}->"
            f"{self.proposed_exam_score:g} ({self.status})"
        )


# ---------------------------------------------------------------------------
# v1.4: guardian portal profiles, report releases, announcements
# ---------------------------------------------------------------------------

class GuardianProfile(models.Model):
    """Links one existing host user account to their children (v1.4).

    Staff create the link for a user account that already exists in
    the host project (see ``eduassess_django.portal.guardian_admin``);
    EduAssess never creates user accounts and there is no guardian
    self-signup. The host project provides login (``settings.LOGIN_URL``);
    a logged-in user with a profile sees only the students assigned
    here, in the guardian portal. A profile does not grant staff
    access: non-staff guardians are refused by ``views.staff_required``
    exactly like any other non-staff user, and a staff user who also
    has a profile keeps their staff access.
    """

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="eduassess_guardian_profile",
    )
    students = models.ManyToManyField(
        Student,
        blank=True,
        related_name="guardian_profiles",
        help_text="Children this guardian may view in the portal.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["user__username"]

    def __str__(self):
        return f"Guardian profile for {self.user}"


class ReportRelease(models.Model):
    """When one class's reports for a term/session reach guardians.

    Semantics (enforced by ``portal.is_released``):

    * **No row** for the class/term/session: released -- exactly the
      pre-v1.4 behaviour, so existing installations change nothing.
    * Row with ``release_at`` in the future: not yet released;
      guardians (portal and signed links) cannot see the report yet.
    * Row with ``release_at`` in the past (or exactly now): released.
    * Row with ``release_at=None``: explicitly unreleased, until staff
      release it. Deleting the row would revert to released-by-default,
      so unreleasing is this explicit state, never a deletion.

    Staff surfaces are never gated by a release row.
    """

    school_class = models.ForeignKey(
        SchoolClass,
        on_delete=models.CASCADE,
        related_name="report_releases",
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(max_length=20, blank=True, default=DEFAULT_SESSION)
    release_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text=(
            "Guardians may view reports from this moment. Blank means "
            "explicitly unreleased (no row at all means released, as "
            "before v1.4)."
        ),
    )
    released_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_report_releases",
        help_text="Staff member who last set a release time.",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["session", "term", "school_class__name"]
        unique_together = [("school_class", "term", "session")]
        indexes = [
            # Release gate lookup is by class+term+session (the unique
            # index); staff listing scans one period across classes.
            models.Index(
                fields=["term", "session"],
                name="edu_release_period_idx",
            ),
        ]

    def is_released_at(self, now=None):
        """True when this row permits guardian access at ``now``."""
        if self.release_at is None:
            return False
        moment = _as_utc_naive(now or timezone.now())
        return _as_utc_naive(self.release_at) <= moment

    def state_at(self, now=None):
        """``released`` / ``scheduled`` / ``unreleased`` at ``now``."""
        if self.release_at is None:
            return "unreleased"
        return "released" if self.is_released_at(now) else "scheduled"

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return (
            f"Report release for {self.school_class} ({period}): "
            f"{self.state_at()}"
        )


class Announcement(models.Model):
    """A school announcement shown in the portal and on the dashboard.

    Audiences: ``all`` (everyone), ``guardians`` (every guardian in
    the portal), or ``class`` (guardians of students in
    ``school_class``; the class is required for that audience and
    must be blank otherwise). An announcement is *current* from
    ``publish_at`` (inclusive) until ``expires_at`` (exclusive; blank
    means it does not expire). Staff see every current announcement
    on the dashboard, whatever its audience.

    Publishing writes one recorded-only ``NotificationOutbox`` row
    (channel/status ``announcement``/``recorded``) -- EduAssess sends
    nothing. ``outbox_recorded_at`` marks that the current publication
    has been recorded, so edits that stay published and repeated page
    views do not record duplicates; unpublishing (moving the window
    so it is no longer current) clears it, so a later republication
    records a fresh row. See ``portal.record_due_announcements``.
    """

    class Audience(models.TextChoices):
        ALL = "all", "Everyone"
        GUARDIANS = "guardians", "All guardians"
        CLASS = "class", "Guardians of one class"

    title = models.CharField(max_length=200)
    body = models.TextField()
    audience = models.CharField(
        max_length=20, choices=Audience.choices, default=Audience.ALL
    )
    school_class = models.ForeignKey(
        SchoolClass,
        null=True, blank=True, on_delete=models.CASCADE,
        related_name="announcements",
        help_text="Required when the audience is one class; blank otherwise.",
    )
    publish_at = models.DateTimeField(
        help_text="Shown from this moment (inclusive)."
    )
    expires_at = models.DateTimeField(
        null=True, blank=True,
        help_text="Hidden from this moment (exclusive). Blank = no expiry.",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_announcements",
    )
    outbox_recorded_at = models.DateTimeField(
        null=True, blank=True,
        help_text=(
            "When this publication was recorded in the notification "
            "outbox (recorded only; nothing is sent)."
        ),
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-publish_at", "-id"]
        indexes = [
            # Current-window scans for portal/dashboard display.
            models.Index(
                fields=["publish_at", "expires_at"],
                name="edu_announce_window_idx",
            ),
            models.Index(
                fields=["audience", "school_class"],
                name="edu_announce_audience_idx",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.title is not None and not self.title.strip():
            errors["title"] = "Announcement title must not be empty."
        if self.body is not None and not self.body.strip():
            errors["body"] = "Announcement body must not be empty."
        if self.audience == self.Audience.CLASS and not self.school_class_id:
            errors["school_class"] = (
                "Choose the class for a class announcement."
            )
        if self.audience != self.Audience.CLASS and self.school_class_id:
            errors["school_class"] = (
                "A class may only be set for a class announcement."
            )
        if self.publish_at is not None and self.expires_at is not None:
            if _as_utc_naive(self.expires_at) <= _as_utc_naive(
                self.publish_at
            ):
                errors["expires_at"] = (
                    "Expiry must be after the publish time."
                )
        if errors:
            raise ValidationError(errors)

    def is_current_at(self, now=None):
        """True inside the publish window at ``now``.

        ``publish_at`` is inclusive, ``expires_at`` exclusive.
        """
        moment = _as_utc_naive(now or timezone.now())
        if _as_utc_naive(self.publish_at) > moment:
            return False
        if self.expires_at is not None:
            return _as_utc_naive(self.expires_at) > moment
        return True

    def state_at(self, now=None):
        """``current`` / ``scheduled`` / ``expired`` at ``now``."""
        moment = _as_utc_naive(now or timezone.now())
        if _as_utc_naive(self.publish_at) > moment:
            return "scheduled"
        return "current" if self.is_current_at(now) else "expired"

    @property
    def audience_label(self):
        """Human description of who the announcement is for."""
        if self.audience == self.Audience.GUARDIANS:
            return "all guardians"
        if self.audience == self.Audience.CLASS:
            if self.school_class_id:
                return f"guardians of {self.school_class}"
            return "guardians of one class"
        return "everyone"

    def __str__(self):
        return f"Announcement {self.title!r} ({self.audience_label})"


# ---------------------------------------------------------------------------
# v1.5: CA components, tertiary GPA mode, intervention list, class lists
# ---------------------------------------------------------------------------

class AssessmentComponent(models.Model):
    """One configured CA component (v1.5), e.g. "Quiz 1".

    School-wide configuration managed on the school-settings page
    (and the admin): a name, the component's own maximum mark, and
    its weight within CA (relative -- only ratios matter). When a
    student has any recorded :class:`ComponentScore` for a
    subject/term/session, the CA total derived from the components
    (core ``eduassess.components.derive_ca_total``) wins over the
    manually entered CA mark and is labelled as derived; with no
    component scores, manual CA applies exactly as before. Missing
    components are excluded and the remaining weights renormalised
    -- never treated as zero (a recorded zero counts in full).
    """

    name = models.CharField(max_length=100, unique=True)
    max_score = models.FloatField(
        help_text="Highest mark this component accepts.",
    )
    weight = models.FloatField(
        help_text="Weight within CA (relative; ratios matter).",
    )
    sort_order = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["sort_order", "name"]
        constraints = [
            models.CheckConstraint(
                condition=Q(max_score__gt=0) & Q(weight__gt=0),
                name="eduassess_component_positive",
            ),
        ]

    def clean(self):
        super().clean()
        errors = {}
        if self.name is not None and not self.name.strip():
            errors["name"] = "Component name must not be empty."
        if self.max_score is not None and self.max_score <= 0:
            errors["max_score"] = "Component maximum must be positive."
        if self.weight is not None and self.weight <= 0:
            errors["weight"] = "Component weight must be positive."
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return (
            f"{self.name} (max {self.max_score:g}, "
            f"weight {self.weight:g})"
        )


class ComponentScore(models.Model):
    """One student's recorded mark for one CA component (v1.5).

    Keyed by student/subject/term/session like :class:`Score`, plus
    the component. The derived CA total itself is never stored; it
    is recomputed by the core from these rows and the component
    configuration, so editing a component's weight/maximum
    re-derives every affected CA total consistently.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE,
        related_name="component_scores",
    )
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE,
        related_name="component_scores",
    )
    component = models.ForeignKey(
        AssessmentComponent, on_delete=models.CASCADE,
        related_name="scores",
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(
        max_length=20, blank=True, default=DEFAULT_SESSION
    )
    score = models.FloatField()
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = [
            "student__full_name", "subject__name", "session", "term",
            "component__sort_order", "component__name",
        ]
        unique_together = [
            ("student", "subject", "component", "term", "session")
        ]
        indexes = [
            models.Index(
                fields=["student", "term", "session"],
                name="edu_comp_score_student_idx",
            ),
            models.Index(
                fields=["session", "term", "subject"],
                name="edu_comp_score_period_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(score__gte=0),
                name="eduassess_component_score_nonnegative",
            ),
        ]

    def clean(self):
        super().clean()
        if self.score is not None and self.component_id:
            maximum = self.component.max_score
            if not 0 <= self.score <= maximum:
                raise ValidationError({
                    "score": (
                        f"Score must be between 0 and {maximum:g} "
                        f"for {self.component.name}."
                    ),
                })

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return (
            f"{self.student} - {self.subject} ({period}): "
            f"{self.component.name} {self.score:g}"
        )


# ---------------------------------------------------------------------------
# v1.6: exam timetable
# ---------------------------------------------------------------------------

class ExamSlot(models.Model):
    """One scheduled exam sitting for one class/subject (v1.6).

    Clash detection (same class, venue or invigilator overlapping in
    time) lives in the framework-free core
    (``eduassess.timetable.detect_clashes``); this row is storage
    only. The staff page warns about clashes and requires an explicit
    confirmation before saving a clashing slot -- a clash is never
    saved silently, and a confirmed clash is audited. ``invigilator``
    is a free-text label (staff are not modelled as people here).
    """

    school_class = models.ForeignKey(
        SchoolClass, on_delete=models.CASCADE, related_name="exam_slots"
    )
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="exam_slots"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(
        max_length=20, blank=True, default=DEFAULT_SESSION
    )
    exam_date = models.DateField()
    start_time = models.TimeField()
    duration_minutes = models.PositiveIntegerField(default=60)
    venue = models.CharField(max_length=100, blank=True, default="")
    invigilator = models.CharField(max_length=200, blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_exam_slots",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = [
            "exam_date", "start_time", "school_class__name",
            "subject__name", "id",
        ]
        indexes = [
            models.Index(
                fields=["school_class", "term", "session", "exam_date"],
                name="edu_examslot_class_period_idx",
            ),
            models.Index(
                fields=["exam_date", "start_time"],
                name="edu_examslot_date_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(duration_minutes__gt=0)
                & Q(duration_minutes__lte=720),
                name="eduassess_exam_slot_duration_range",
            ),
        ]

    def clean(self):
        super().clean()
        if self.duration_minutes is not None and not (
            1 <= self.duration_minutes <= 720
        ):
            raise ValidationError({
                "duration_minutes": (
                    "Duration must be between 1 and 720 minutes."
                ),
            })

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return (
            f"{self.school_class} {self.subject} exam "
            f"{self.exam_date} {self.start_time:%H:%M} "
            f"({self.duration_minutes} min, {period})"
        )


# ---------------------------------------------------------------------------
# v1.7: question bank, quizzes and online attempts
# ---------------------------------------------------------------------------

class Question(models.Model):
    """One question-bank question (v1.7). Staff-only data.

    The row carries its answer key (MCQ letter, or the model
    answer/marking notes for short/essay), so it must never reach
    guardian/student surfaces except through a quiz attempt, which
    renders text/options only. Validation rules live in the core
    (``eduassess.question_bank.validate_question``) so CSV import,
    the staff page and the admin cannot drift apart. No question
    content ships with the app; every row is the school's own.
    """

    DIFFICULTY_CHOICES = [
        ("easy", "Easy"), ("medium", "Medium"), ("hard", "Hard"),
    ]
    TYPE_CHOICES = [
        ("mcq", "Multiple choice"), ("short", "Short answer"),
        ("essay", "Essay"),
    ]

    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="questions"
    )
    topic = models.CharField(max_length=200)
    difficulty = models.CharField(
        max_length=10, choices=DIFFICULTY_CHOICES, default="medium"
    )
    qtype = models.CharField(
        max_length=10, choices=TYPE_CHOICES, default="mcq"
    )
    text = models.TextField()
    options = models.JSONField(default=list, blank=True)
    answer_key = models.TextField(blank=True, default="")
    explanation = models.TextField(blank=True, default="")
    marks = models.FloatField(default=1.0)
    is_active = models.BooleanField(default=True)
    # v1.8: optional learning-objective links; marked attempts at
    # this question then count as mastery evidence.
    objectives = models.ManyToManyField(
        "LearningObjective", blank=True, related_name="questions",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_questions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["subject__name", "topic", "difficulty", "id"]
        indexes = [
            models.Index(
                fields=["subject", "topic", "difficulty", "is_active"],
                name="edu_question_bucket_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(marks__gt=0),
                name="eduassess_question_marks_positive",
            ),
        ]

    def to_core(self):
        from eduassess.question_bank import BankQuestion

        return BankQuestion(
            subject=self.subject.name, topic=self.topic,
            difficulty=self.difficulty, qtype=self.qtype,
            text=self.text, options=tuple(self.options or ()),
            answer_key=self.answer_key, marks=self.marks,
            explanation=self.explanation, id=self.pk,
        )

    def clean(self):
        super().clean()
        from eduassess.question_bank import (
            normalise_answer_key, validate_question,
        )

        if not self.subject_id:
            return
        core = self.to_core()
        errors = validate_question(core)
        if errors:
            raise ValidationError({"__all__": errors})
        # Store the canonical key (MCQ letter) so marking never
        # depends on how the key was typed.
        self.answer_key = normalise_answer_key(
            self.qtype, self.answer_key, self.options or ()
        )

    def __str__(self):
        return (
            f"{self.subject} / {self.topic} ({self.difficulty}, "
            f"{self.qtype}): {self.text[:60]}"
        )


class Quiz(models.Model):
    """An assembled paper/quiz (v1.7).

    Created by assembling bank questions per a topic/difficulty
    spec with a recorded seed (deterministic selection). The
    printable paper and the staff-only marking scheme render from
    the snapshotted :class:`QuizQuestion` rows. Online attempts
    are off until staff enable them (``is_online_enabled``);
    ``component`` optionally names the CA component an attempt's
    score may be applied to -- only by an explicit, audited staff
    action, never automatically.
    """

    title = models.CharField(max_length=200)
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="quizzes"
    )
    school_class = models.ForeignKey(
        SchoolClass, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="quizzes",
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(
        max_length=20, blank=True, default=DEFAULT_SESSION
    )
    seed = models.IntegerField(default=0)
    time_limit_minutes = models.PositiveIntegerField(
        default=0,
        help_text="0 = no time limit. Enforced server-side.",
    )
    is_online_enabled = models.BooleanField(default=False)
    max_attempts = models.PositiveIntegerField(default=1)
    component = models.ForeignKey(
        AssessmentComponent, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="quizzes",
        help_text=(
            "Optional CA component an attempt score may be "
            "applied to by explicit staff action."
        ),
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_quizzes",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(max_attempts__gte=1),
                name="eduassess_quiz_max_attempts_positive",
            ),
            models.CheckConstraint(
                condition=Q(time_limit_minutes__lte=720),
                name="eduassess_quiz_time_limit_range",
            ),
        ]

    @property
    def total_marks(self):
        return round(
            sum(row.marks for row in self.quiz_questions.all()), 2
        )

    def __str__(self):
        period = f"{self.session} {self.term}".strip()
        return f"{self.title} ({self.subject}, {period})"


class QuizQuestion(models.Model):
    """One question on a quiz, with marking facts snapshotted.

    ``marks``/``correct_answer``/``qtype`` are copied from the bank
    question at assembly time, so later bank edits cannot change
    a paper already printed or an attempt already marked.
    ``correct_answer`` is staff-only, like the bank key.
    """

    quiz = models.ForeignKey(
        Quiz, on_delete=models.CASCADE, related_name="quiz_questions"
    )
    question = models.ForeignKey(
        Question, on_delete=models.PROTECT,
        related_name="quiz_questions",
    )
    order = models.PositiveIntegerField(default=0)
    qtype = models.CharField(max_length=10, default="mcq")
    marks = models.FloatField(default=1.0)
    correct_answer = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["order", "id"]
        unique_together = [("quiz", "question")]

    def __str__(self):
        return f"{self.quiz} Q{self.order}: {self.question_id}"


class QuizAttempt(models.Model):
    """One student's attempt at a quiz (v1.7).

    Students have no accounts: staff issue a one-student access
    code, only its SHA-256 hash is stored (shown once at issue,
    like guardian links), and the code opens exactly this attempt
    and nothing else. MCQ answers auto-mark on submission;
    short/essay answers stay ``pending`` until a teacher records
    marks. The deadline is computed and checked server-side.
    """

    STATUS_CHOICES = [
        ("issued", "Code issued, not started"),
        ("in_progress", "In progress"),
        ("submitted", "Submitted, awaiting teacher marking"),
        ("marked", "Fully marked"),
        ("expired", "Expired (deadline passed)"),
    ]

    quiz = models.ForeignKey(
        Quiz, on_delete=models.CASCADE, related_name="attempts"
    )
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE,
        related_name="quiz_attempts",
    )
    access_code_hash = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="issued"
    )
    started_at = models.DateTimeField(null=True, blank=True)
    deadline_at = models.DateTimeField(null=True, blank=True)
    submitted_at = models.DateTimeField(null=True, blank=True)
    answers = models.JSONField(default=dict, blank=True)
    manual_marks = models.JSONField(default=dict, blank=True)
    auto_score = models.FloatField(null=True, blank=True)
    manual_score = models.FloatField(null=True, blank=True)
    total_score = models.FloatField(null=True, blank=True)
    max_score = models.FloatField(default=0)
    marked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_marked_attempts",
    )
    component_applied_at = models.DateTimeField(null=True, blank=True)
    component_applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_applied_attempts",
    )
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_issued_attempts",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["quiz", "student__full_name", "id"]
        indexes = [
            models.Index(
                fields=["quiz", "student"],
                name="edu_attempt_quiz_student_idx",
            ),
            models.Index(
                fields=["quiz", "status"],
                name="edu_attempt_quiz_status_idx",
            ),
        ]

    def __str__(self):
        return f"{self.student} - {self.quiz} ({self.status})"


# ---------------------------------------------------------------------------
# v1.8: assignments, rubrics, learning objectives, meeting slots
# ---------------------------------------------------------------------------

class Rubric(models.Model):
    """A grading rubric (v1.8): criteria x levels, stored as JSON.

    ``criteria`` is the core storage shape
    (``eduassess.rubrics.rubric_to_dicts``); validation and weighted
    grading live in the core so the builder page, admin and backup
    restore cannot drift apart.
    """

    title = models.CharField(max_length=200)
    subject = models.ForeignKey(
        Subject, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="rubrics",
    )
    criteria = models.JSONField(default=list, blank=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_rubrics",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title", "id"]

    def to_core(self):
        from eduassess.rubrics import rubric_from_dicts

        return rubric_from_dicts(self.title, self.criteria or [])

    def clean(self):
        super().clean()
        from eduassess.rubrics import rubric_from_dicts

        try:
            rubric_from_dicts(self.title, self.criteria or [])
        except ValueError as exc:
            raise ValidationError({"criteria": str(exc)}) from None

    def __str__(self):
        return self.title


class LearningObjective(models.Model):
    """One learning objective for a subject (v1.8).

    Questions, assignments and scores link here optionally; mastery
    is computed from that linked evidence only, with denominators
    and a minimum-evidence rule (``eduassess.mastery``). No
    objective content ships with the app.
    """

    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="objectives"
    )
    code = models.CharField(max_length=50)
    title = models.CharField(max_length=300)
    description = models.TextField(blank=True, default="")
    sort_order = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["subject__name", "sort_order", "code", "id"]
        unique_together = [("subject", "code")]

    def clean(self):
        super().clean()
        if self.code is not None and not self.code.strip():
            raise ValidationError({"code": "Objective code is required."})
        if self.title is not None and not self.title.strip():
            raise ValidationError({"title": "Objective title is required."})

    def __str__(self):
        return f"{self.subject} {self.code}: {self.title}"


class Assignment(models.Model):
    """Homework/assignment for one class + subject (v1.8).

    Guardians (portal + signed link) see published assignments for
    their child's class. Students submit text with a staff-issued
    one-student code (hash only stored, like quiz attempts) or
    staff record a paper submission. Grading is by score and/or
    rubric; applying a grade to a CA component is an explicit,
    audited staff action, never automatic.
    """

    school_class = models.ForeignKey(
        SchoolClass, on_delete=models.CASCADE,
        related_name="assignments",
    )
    subject = models.ForeignKey(
        Subject, on_delete=models.CASCADE, related_name="assignments"
    )
    title = models.CharField(max_length=200)
    instructions = models.TextField(blank=True, default="")
    due_at = models.DateTimeField()
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(
        max_length=20, blank=True, default=DEFAULT_SESSION
    )
    max_marks = models.FloatField(default=10.0)
    is_published = models.BooleanField(default=True)
    component = models.ForeignKey(
        AssessmentComponent, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="assignments",
        help_text=(
            "Optional CA component a grade may be applied to by "
            "explicit staff action."
        ),
    )
    rubric = models.ForeignKey(
        Rubric, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="assignments",
    )
    objectives = models.ManyToManyField(
        LearningObjective, blank=True, related_name="assignments",
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_assignments",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_at", "school_class__name", "subject__name", "id"]
        indexes = [
            models.Index(
                fields=["school_class", "is_published", "due_at"],
                name="edu_assignment_class_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(max_marks__gt=0),
                name="eduassess_assignment_max_positive",
            ),
        ]

    def clean(self):
        super().clean()
        if self.max_marks is not None and self.max_marks <= 0:
            raise ValidationError(
                {"max_marks": "Maximum marks must be positive."}
            )
        if self.title is not None and not self.title.strip():
            raise ValidationError({"title": "Title is required."})

    def __str__(self):
        return f"{self.title} ({self.school_class}, {self.subject})"


class AssignmentSubmission(models.Model):
    """One student's submission for an assignment (v1.8).

    Exactly one row per assignment+student. ``access_code_hash`` is
    set only for code submissions (raw code shown once at issue);
    staff-recorded paper submissions have no code. ``is_late`` is
    computed at submission time from the due moment and stored, so
    later due-date edits do not rewrite history.
    """

    STATUS_CHOICES = [
        ("issued", "Code issued, not submitted"),
        ("submitted", "Submitted, awaiting grading"),
        ("graded", "Graded"),
    ]
    SOURCE_CHOICES = [
        ("code", "Student code submission"),
        ("paper", "Staff-recorded paper submission"),
    ]

    assignment = models.ForeignKey(
        Assignment, on_delete=models.CASCADE,
        related_name="submissions",
    )
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE,
        related_name="assignment_submissions",
    )
    access_code_hash = models.CharField(
        max_length=64, null=True, blank=True, unique=True,
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="issued"
    )
    source = models.CharField(
        max_length=10, choices=SOURCE_CHOICES, default="code"
    )
    submission_text = models.TextField(blank=True, default="")
    submitted_at = models.DateTimeField(null=True, blank=True)
    is_late = models.BooleanField(default=False)
    grade_score = models.FloatField(null=True, blank=True)
    feedback = models.TextField(blank=True, default="")
    rubric_selections = models.JSONField(default=dict, blank=True)
    graded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_graded_submissions",
    )
    graded_at = models.DateTimeField(null=True, blank=True)
    component_applied_at = models.DateTimeField(null=True, blank=True)
    component_applied_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_applied_submissions",
    )
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_issued_submissions",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["assignment", "student__full_name", "id"]
        unique_together = [("assignment", "student")]
        indexes = [
            models.Index(
                fields=["assignment", "status"],
                name="edu_submission_status_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(grade_score__isnull=True)
                | Q(grade_score__gte=0),
                name="eduassess_submission_grade_nonnegative",
            ),
        ]

    def clean(self):
        super().clean()
        if (
            self.grade_score is not None
            and self.assignment_id
            and not 0 <= self.grade_score <= self.assignment.max_marks
        ):
            raise ValidationError({
                "grade_score": (
                    "Grade must be between 0 and "
                    f"{self.assignment.max_marks:g}."
                ),
            })

    def __str__(self):
        return f"{self.student} - {self.assignment} ({self.status})"


class MeetingEvent(models.Model):
    """A parent-teacher meeting event (v1.8), e.g. an open evening.

    Staff publish slots; a guardian books one slot per child per
    event from the portal. No external calendar is involved.
    """

    title = models.CharField(max_length=200)
    description = models.TextField(blank=True, default="")
    school_class = models.ForeignKey(
        SchoolClass, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="meeting_events",
        help_text="Blank = whole school.",
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(
        max_length=20, blank=True, default=DEFAULT_SESSION
    )
    is_published = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_meeting_events",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at", "-id"]

    def __str__(self):
        return self.title


class MeetingSlot(models.Model):
    """One bookable meeting slot within an event (v1.8)."""

    event = models.ForeignKey(
        MeetingEvent, on_delete=models.CASCADE, related_name="slots"
    )
    starts_at = models.DateTimeField()
    ends_at = models.DateTimeField()
    location = models.CharField(max_length=200, blank=True, default="")
    teacher_label = models.CharField(
        max_length=200, blank=True, default=""
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["starts_at", "teacher_label", "id"]
        indexes = [
            models.Index(
                fields=["event", "starts_at"],
                name="edu_meeting_slot_event_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(ends_at__gt=F("starts_at")),
                name="eduassess_meeting_slot_time_order",
            ),
        ]

    def clean(self):
        super().clean()
        if (
            self.starts_at is not None
            and self.ends_at is not None
            and self.ends_at <= self.starts_at
        ):
            raise ValidationError(
                {"ends_at": "Slot must end after it starts."}
            )

    @property
    def active_booking(self):
        return self.bookings.filter(status="booked").first()

    def __str__(self):
        return f"{self.event} {self.starts_at:%Y-%m-%d %H:%M}"


class MeetingBooking(models.Model):
    """A guardian's booking of one slot for one child (v1.8).

    Clash-proof at the database level: conditional unique
    constraints allow at most one active (``booked``) booking per
    slot and per event+child, so two guardians racing for the same
    slot cannot both succeed. Cancellation keeps the row (audited)
    and frees the slot for rebooking.
    """

    STATUS_CHOICES = [
        ("booked", "Booked"),
        ("cancelled", "Cancelled"),
    ]

    slot = models.ForeignKey(
        MeetingSlot, on_delete=models.CASCADE, related_name="bookings"
    )
    event = models.ForeignKey(
        MeetingEvent, on_delete=models.CASCADE,
        related_name="bookings",
    )
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE,
        related_name="meeting_bookings",
    )
    guardian = models.ForeignKey(
        GuardianProfile, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="meeting_bookings",
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="booked"
    )
    cancelled_at = models.DateTimeField(null=True, blank=True)
    cancelled_by_label = models.CharField(
        max_length=200, blank=True, default=""
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["slot__starts_at", "student__full_name", "id"]
        constraints = [
            models.UniqueConstraint(
                fields=["slot"],
                condition=Q(status="booked"),
                name="eduassess_one_active_booking_per_slot",
            ),
            models.UniqueConstraint(
                fields=["event", "student"],
                condition=Q(status="booked"),
                name="eduassess_one_active_booking_per_child_event",
            ),
        ]

    def __str__(self):
        return f"{self.student} - {self.slot} ({self.status})"


# ---------------------------------------------------------------------------
# v1.9: fees, library, behaviour points, clinic visits
# ---------------------------------------------------------------------------

def _behaviour_category_choices():
    """Core behaviour categories (+ "other") as Django choices.

    The core tuple may hold plain strings or (value, label) pairs;
    both are accepted. If the core module is unavailable the field
    still offers "other" so the app imports -- validation of a
    specific category then happens only against these choices.
    """
    try:
        from eduassess.behaviour import BEHAVIOUR_CATEGORIES
    except Exception:
        BEHAVIOUR_CATEGORIES = ()
    choices = []
    for entry in BEHAVIOUR_CATEGORIES or ():
        if isinstance(entry, (list, tuple)) and len(entry) == 2:
            value, label = str(entry[0]), str(entry[1])
        else:
            value = str(entry)
            label = value.replace("_", " ").replace("-", " ").title()
        if value and value not in dict(choices):
            choices.append((value, label))
    if "other" not in dict(choices):
        choices.append(("other", "Other"))
    return choices


class FeeInvoice(models.Model):
    """One student's fee invoice for a term/session (v1.9).

    Amounts are ``Decimal`` throughout and totals are always
    recomputed by the core (``eduassess.fees.invoice_summary``),
    never stored. ``currency_label`` is a snapshot of the school's
    configured label at creation time (label only, no conversion).
    Payments are recorded by staff after the fact -- there is no
    payment gateway, and overpayment is shown as overpaid/credit,
    never silently capped.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="fee_invoices"
    )
    term = models.CharField(max_length=50, default=DEFAULT_TERM)
    session = models.CharField(
        max_length=20, blank=True, default=DEFAULT_SESSION
    )
    currency_label = models.CharField(
        max_length=20, blank=True, default=""
    )
    due_date = models.DateField(null=True, blank=True)
    notes = models.TextField(blank=True, default="")
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_fee_invoices",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["session", "term", "student__full_name", "id"]
        unique_together = [("student", "term", "session")]
        indexes = [
            models.Index(
                fields=["term", "session"],
                name="edu_fee_invoice_term_idx",
            ),
        ]

    @property
    def invoice_ref(self):
        return f"INV-{self.pk}" if self.pk else "INV-new"

    def core_lines(self):
        from eduassess.fees import FeeLineInfo

        return [
            FeeLineInfo(description=row.description, amount=row.amount)
            for row in self.line_items.all()
        ]

    def core_payments(self):
        from eduassess.fees import FeePaymentInfo

        return [
            FeePaymentInfo(
                amount=row.amount,
                method_label=row.method_label,
                reference=row.reference,
                paid_on=row.paid_on,
            )
            for row in self.payments.all()
        ]

    @property
    def summary(self):
        """Core ``InvoiceSummary`` over this invoice's lines/payments."""
        from eduassess.fees import invoice_summary

        return invoice_summary(self.core_lines(), self.core_payments())

    def __str__(self):
        return (
            f"{self.invoice_ref} {self.student} "
            f"({self.term} {self.session})".strip()
        )


class FeeLineItem(models.Model):
    """One charge line on a fee invoice; amount must be positive."""

    invoice = models.ForeignKey(
        FeeInvoice, on_delete=models.CASCADE, related_name="line_items"
    )
    description = models.CharField(max_length=300)
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["id"]

    def clean(self):
        super().clean()
        if self.amount is not None:
            from eduassess.fees import validate_fee_amount

            errors = validate_fee_amount(self.amount)
            if errors:
                raise ValidationError({"amount": errors})
        if self.description is not None and not self.description.strip():
            raise ValidationError(
                {"description": "Description is required."}
            )

    def __str__(self):
        return f"{self.description}: {self.amount}"


class FeePayment(models.Model):
    """A payment recorded against an invoice (v1.9).

    Recorded only: ``method_label`` is a free label staff type
    (e.g. "cash" or "transfer"); there are deliberately no gateway,
    card or account fields, and EduAssess never takes payment.
    """

    invoice = models.ForeignKey(
        FeeInvoice, on_delete=models.CASCADE, related_name="payments"
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    method_label = models.CharField(
        max_length=100, blank=True, default=""
    )
    reference = models.CharField(max_length=100, blank=True, default="")
    paid_on = models.DateField()
    notes = models.TextField(blank=True, default="")
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_fee_payments",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["paid_on", "id"]
        indexes = [
            models.Index(
                fields=["invoice", "paid_on"],
                name="edu_fee_payment_invoice_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gt=0),
                name="eduassess_fee_payment_positive",
            ),
        ]

    def clean(self):
        super().clean()
        if self.amount is not None:
            from eduassess.fees import validate_fee_amount

            errors = validate_fee_amount(self.amount)
            if errors:
                raise ValidationError({"amount": errors})

    def to_core(self):
        from eduassess.fees import FeePaymentInfo

        return FeePaymentInfo(
            amount=self.amount,
            method_label=self.method_label,
            reference=self.reference,
            paid_on=self.paid_on,
        )

    def __str__(self):
        return f"{self.amount} on {self.paid_on} ({self.invoice})"


class LibraryBook(models.Model):
    """A library title (v1.9); physical copies are ``BookCopy`` rows."""

    title = models.CharField(max_length=300)
    author = models.CharField(max_length=200, blank=True, default="")
    isbn = models.CharField(max_length=32, blank=True, default="")
    subject = models.ForeignKey(
        Subject, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="library_books",
    )
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title", "author", "id"]

    def clean(self):
        super().clean()
        if self.title is not None and not self.title.strip():
            raise ValidationError({"title": "Title is required."})

    def __str__(self):
        return self.title


class BookCopy(models.Model):
    """One physical copy, identified by its unique ``copy_code``."""

    STATUS_CHOICES = [
        ("available", "Available"),
        ("on_loan", "On loan"),
        ("lost", "Lost"),
        ("damaged", "Damaged"),
        ("withdrawn", "Withdrawn"),
    ]

    book = models.ForeignKey(
        LibraryBook, on_delete=models.CASCADE, related_name="copies"
    )
    copy_code = models.CharField(max_length=64, unique=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="available"
    )
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["book__title", "copy_code", "id"]
        indexes = [
            models.Index(
                fields=["status"], name="edu_book_copy_status_idx"
            ),
        ]

    def clean(self):
        super().clean()
        if self.copy_code is not None and not self.copy_code.strip():
            raise ValidationError(
                {"copy_code": "Copy code is required."}
            )

    def __str__(self):
        return f"{self.copy_code} ({self.book.title})"


class LibraryLoan(models.Model):
    """One copy lent to one student (v1.9).

    At most one active (unreturned) loan per copy, enforced by a
    conditional unique constraint so racing issues cannot both
    succeed. Overdue state is computed by the core from the dates.
    """

    copy = models.ForeignKey(
        BookCopy, on_delete=models.CASCADE, related_name="loans"
    )
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="library_loans"
    )
    borrowed_on = models.DateField()
    due_on = models.DateField()
    returned_on = models.DateField(null=True, blank=True)
    issued_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_library_loans",
    )
    notes = models.TextField(blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_on", "student__full_name", "id"]
        indexes = [
            models.Index(
                fields=["student", "returned_on"],
                name="edu_library_loan_student_idx",
            ),
            models.Index(
                fields=["due_on", "returned_on"],
                name="edu_library_loan_due_idx",
            ),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["copy"],
                condition=Q(returned_on__isnull=True),
                name="eduassess_one_active_loan_per_copy",
            ),
        ]

    def clean(self):
        super().clean()
        if self.borrowed_on is not None and self.due_on is not None:
            from eduassess.library import validate_loan_dates

            errors = validate_loan_dates(
                self.borrowed_on, self.due_on, self.returned_on
            )
            if errors:
                raise ValidationError(errors)

    def to_core(self):
        from eduassess.library import LoanInfo

        return LoanInfo(
            copy_code=self.copy.copy_code if self.copy_id else "",
            student_id=(
                self.student.student_id if self.student_id else ""
            ),
            borrowed_on=self.borrowed_on,
            due_on=self.due_on,
            returned_on=self.returned_on,
        )

    @property
    def is_active(self):
        return self.returned_on is None

    def __str__(self):
        return f"{self.copy} -> {self.student} (due {self.due_on})"


class LibraryReservation(models.Model):
    """A student's place in the queue for a book title (v1.9)."""

    STATUS_CHOICES = [
        ("waiting", "Waiting"),
        ("ready", "Ready to collect"),
        ("fulfilled", "Fulfilled"),
        ("cancelled", "Cancelled"),
    ]

    book = models.ForeignKey(
        LibraryBook, on_delete=models.CASCADE,
        related_name="reservations",
    )
    student = models.ForeignKey(
        Student, on_delete=models.CASCADE,
        related_name="library_reservations",
    )
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="waiting"
    )
    reserved_at = models.DateTimeField(auto_now_add=True)
    ready_until = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["reserved_at", "id"]
        indexes = [
            models.Index(
                fields=["book", "status", "reserved_at"],
                name="edu_library_reservation_idx",
            ),
        ]

    def __str__(self):
        return f"{self.book.title} reserved for {self.student} ({self.status})"


class BehaviourRecord(models.Model):
    """One behaviour-points record (v1.9), positive or negative.

    ``summary`` is guardian-visible. ``detail_notes`` are staff-only
    unless ``detail_notes_staff_only`` is explicitly turned off.
    Points are never zero (core validation + check constraint).
    There is deliberately no negative leaderboard anywhere: totals
    are shown per house/class and per student to that student's
    own guardian only.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE,
        related_name="behaviour_records",
    )
    category = models.CharField(
        max_length=50, choices=_behaviour_category_choices(),
        default="other",
    )
    points = models.IntegerField()
    occurred_on = models.DateField()
    summary = models.CharField(max_length=300)
    detail_notes = models.TextField(blank=True, default="")
    detail_notes_staff_only = models.BooleanField(default=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_behaviour_records",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-occurred_on", "-id"]
        indexes = [
            models.Index(
                fields=["student", "occurred_on"],
                name="edu_behaviour_student_idx",
            ),
        ]
        constraints = [
            models.CheckConstraint(
                condition=~Q(points=0),
                name="eduassess_behaviour_points_nonzero",
            ),
        ]

    def clean(self):
        super().clean()
        if self.points is not None:
            from eduassess.behaviour import validate_behaviour_points

            errors = validate_behaviour_points(self.points)
            if errors:
                raise ValidationError({"points": errors})
        if self.summary is not None and not self.summary.strip():
            raise ValidationError({"summary": "Summary is required."})

    def to_core(self):
        from eduassess.behaviour import BehaviourRecordInfo

        student = self.student if self.student_id else None
        return BehaviourRecordInfo(
            student_id=student.student_id if student else "",
            points=self.points,
            category=self.category,
            class_name=(
                student.school_class.name
                if student is not None and student.school_class_id
                else ""
            ),
            house=student.house if student is not None else "",
        )

    def __str__(self):
        return f"{self.student} {self.points:+d} ({self.category})"


class ClinicVisit(models.Model):
    """One school-clinic visit (v1.9), health-role staff only.

    There is deliberately **no diagnosis field**. ``guardian_summary``
    is the only text a guardian ever sees; ``staff_notes`` are
    visible only to health-role staff (see
    ``services.is_health_staff``) and are excluded from backups
    unless explicitly opted in. Every staff/guardian view of clinic
    data is audited without copying note text into the audit log.
    """

    student = models.ForeignKey(
        Student, on_delete=models.CASCADE, related_name="clinic_visits"
    )
    visited_on = models.DateField()
    reason_category = models.CharField(
        max_length=100, blank=True, default=""
    )
    guardian_summary = models.TextField(blank=True, default="")
    staff_notes = models.TextField(blank=True, default="")
    follow_up_on = models.DateField(null=True, blank=True)
    recorded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True, on_delete=models.SET_NULL,
        related_name="eduassess_clinic_visits",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-visited_on", "-id"]
        indexes = [
            models.Index(
                fields=["student", "visited_on"],
                name="edu_clinic_student_idx",
            ),
        ]

    def clean(self):
        super().clean()
        if (
            self.follow_up_on is not None
            and self.visited_on is not None
            and self.follow_up_on < self.visited_on
        ):
            raise ValidationError({
                "follow_up_on": (
                    "Follow-up date cannot be before the visit date."
                ),
            })

    def to_core(self):
        from eduassess.clinic import ClinicVisitInfo

        return ClinicVisitInfo(
            visited_on=self.visited_on,
            reason_category=self.reason_category,
            guardian_summary=self.guardian_summary,
            follow_up_on=self.follow_up_on,
        )

    def __str__(self):
        return f"Clinic visit {self.student} on {self.visited_on}"
