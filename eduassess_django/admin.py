"""Django admin registrations for EduAssess.

The admin is a staff data-entry/inspection surface. Comment decisions
made here still go through the same status field the views use; the
audit log is read-only so its history cannot be rewritten casually.
"""
from django.contrib import admin

from . import services
from .models import (
    Announcement, ApiKey, AssessmentComponent, Assignment,
    AssignmentSubmission, Attendance, ExamSlot,
    AttendanceRecord, AuditLog, BehaviourRecord, BookCopy,
    ClinicVisit, CommentApproval, ComponentScore,
    DomainRating, FeeInvoice, FeeLineItem, FeePayment,
    GuardianAccessLink, GuardianProfile,
    LearningObjective, LibraryBook, LibraryLoan,
    LibraryReservation, MeetingBooking, MeetingEvent, MeetingSlot,
    ModerationRecord, NotificationOutbox, PromotionDecision,
    PromotionRecord, Question, Quiz, QuizAttempt, QuizQuestion,
    Remark, ReportRelease, Rubric, SchoolClass,
    SchoolSettings, Score, Student, StudentSubjectRegistration,
    Subject, TeacherAssignment,
)


@admin.register(SchoolClass)
class SchoolClassAdmin(admin.ModelAdmin):
    list_display = ("name", "academic_year", "created_at", "updated_at")
    search_fields = ("name", "academic_year")
    ordering = ("name", "academic_year")


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ("student_id", "full_name", "school_class", "house", "is_active", "updated_at")
    list_filter = ("is_active", "school_class")
    search_fields = ("student_id", "full_name", "house")
    ordering = ("full_name", "student_id")


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "credit_units", "created_at")
    search_fields = ("name", "code")
    ordering = ("name",)


@admin.register(Score)
class ScoreAdmin(admin.ModelAdmin):
    list_display = (
        "student", "subject", "session", "term", "ca_score", "ca_max",
        "exam_score", "exam_max", "updated_at",
    )
    list_filter = ("session", "term", "subject", "student__school_class")
    search_fields = ("student__student_id", "student__full_name", "subject__name", "session", "term")
    autocomplete_fields = ("student", "subject")
    ordering = ("student__full_name", "subject__name", "session", "term")


@admin.register(CommentApproval)
class CommentApprovalAdmin(admin.ModelAdmin):
    list_display = (
        "student", "session", "term", "status", "provider",
        "prompt_version", "style", "language", "total_tokens",
        "teacher", "created_at", "decided_at",
    )
    list_filter = ("status", "provider", "style", "language", "session", "term")
    search_fields = (
        "student__student_id", "student__full_name",
        "suggestion_text", "approved_text", "session", "term",
    )
    autocomplete_fields = ("student", "teacher")
    readonly_fields = (
        "prompt_version", "style", "language", "prompt_tokens",
        "completion_tokens", "total_tokens", "cost_usd",
        "created_at", "updated_at",
    )
    ordering = ("-created_at",)


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("created_at", "action", "actor_label", "student", "comment_approval")
    list_filter = ("action",)
    search_fields = ("action", "actor_label", "detail")
    readonly_fields = (
        "action", "actor", "actor_label", "student",
        "comment_approval", "detail", "created_at",
    )
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(Attendance)
class AttendanceAdmin(admin.ModelAdmin):
    list_display = (
        "student", "session", "term", "days_present", "days_absent",
        "total_days", "percentage", "updated_at",
    )
    list_filter = ("session", "term", "student__school_class")
    search_fields = ("student__student_id", "student__full_name", "session", "term")
    autocomplete_fields = ("student", "recorded_by")
    ordering = ("student__full_name", "session", "term")


@admin.register(DomainRating)
class DomainRatingAdmin(admin.ModelAdmin):
    list_display = (
        "student", "session", "term", "domain", "trait", "rating",
        "rated_by", "updated_at",
    )
    list_filter = ("domain", "rating", "session", "term")
    search_fields = ("student__student_id", "student__full_name", "trait")
    autocomplete_fields = ("student", "rated_by")
    ordering = ("student__full_name", "session", "term", "domain", "trait")


@admin.register(Remark)
class RemarkAdmin(admin.ModelAdmin):
    list_display = (
        "student", "session", "term", "role", "author_label", "updated_at",
    )
    list_filter = ("role", "session", "term")
    search_fields = (
        "student__student_id", "student__full_name", "text", "author_label",
    )
    autocomplete_fields = ("student", "author")
    ordering = ("student__full_name", "session", "term", "role")


@admin.register(PromotionDecision)
class PromotionDecisionAdmin(admin.ModelAdmin):
    list_display = (
        "student", "session", "term", "decision", "average",
        "finalized", "decided_by", "updated_at",
    )
    list_filter = ("decision", "finalized", "session", "term")
    search_fields = ("student__student_id", "student__full_name")
    autocomplete_fields = ("student", "decided_by")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("student__full_name", "session", "term")


@admin.register(GuardianAccessLink)
class GuardianAccessLinkAdmin(admin.ModelAdmin):
    # Links are issued via services.issue_guardian_link so the raw
    # token is shown once; the admin only inspects/revokes. Only the
    # hash exists here, and it is read-only.
    list_display = (
        "student", "session", "term", "label", "is_active",
        "expires_at", "revoked_at", "access_count", "last_accessed_at",
        "created_by", "created_at",
    )
    list_filter = ("session", "term")
    search_fields = ("student__student_id", "student__full_name", "label")
    autocomplete_fields = ("student", "created_by")
    readonly_fields = (
        "token_hash", "created_at", "last_accessed_at", "access_count",
    )
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False


@admin.register(ApiKey)
class ApiKeyAdmin(admin.ModelAdmin):
    # Keys are created via services.create_api_key so the raw key is
    # shown once; the admin only inspects/revokes by prefix.
    list_display = (
        "name", "prefix", "scope", "is_active", "created_by",
        "created_at", "last_used_at", "revoked_at",
    )
    list_filter = ("scope",)
    search_fields = ("name", "prefix")
    autocomplete_fields = ("created_by",)
    readonly_fields = ("prefix", "key_hash", "created_at", "last_used_at")
    ordering = ("-created_at",)

    def has_add_permission(self, request):
        return False


@admin.register(NotificationOutbox)
class NotificationOutboxAdmin(admin.ModelAdmin):
    # Rows are queued via services.queue_report_notification. An
    # operator whose own sender delivered a row may mark it
    # sent/failed here; EduAssess itself never sends.
    list_display = (
        "id", "student", "channel", "recipient", "status",
        "session", "term", "retry_count", "sent_at", "created_at",
        "created_by",
    )
    list_filter = ("channel", "status", "session", "term")
    search_fields = (
        "recipient", "subject",
        "student__student_id", "student__full_name",
    )
    autocomplete_fields = ("student", "created_by")
    readonly_fields = (
        "created_at", "retry_count", "last_error", "sent_at",
    )
    ordering = ("created_at", "id")

    def has_add_permission(self, request):
        return False


@admin.register(SchoolSettings)
class SchoolSettingsAdmin(admin.ModelAdmin):
    # Singleton: staff normally edit via the school-settings page,
    # which prefills effective values; the admin inspects/edits the
    # same single row. Validation is the model's clean().
    list_display = (
        "school_name", "primary_colour", "report_layout",
        "ca_weight", "exam_weight", "ca_max", "exam_max",
        "updated_by", "updated_at",
    )
    readonly_fields = ("created_at", "updated_at")

    def has_add_permission(self, request):
        return not SchoolSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        # Deleting reverts to Django settings/defaults; allow it.
        return True


@admin.register(TeacherAssignment)
class TeacherAssignmentAdmin(admin.ModelAdmin):
    # Assignments restrict staff only when the host enables
    # EDUASSESS_ENFORCE_TEACHER_SCOPE; approvers/superusers are exempt.
    list_display = ("user", "school_class", "subject", "created_at", "updated_at")
    list_filter = ("school_class", "subject")
    search_fields = ("user__username", "school_class__name", "subject__name")
    autocomplete_fields = ("user", "school_class", "subject")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("user__username", "school_class__name", "subject__name")



@admin.register(AttendanceRecord)
class AttendanceRecordAdmin(admin.ModelAdmin):
    # Daily register rows (v1.2). An explicit Attendance term summary
    # still wins over the register-derived summary on report cards.
    list_display = ("student", "date", "status", "session", "term", "marked_by")
    list_filter = ("status", "session", "term", "date")
    search_fields = ("student__student_id", "student__full_name")
    autocomplete_fields = ("student", "marked_by")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("-date", "student__full_name")


@admin.register(StudentSubjectRegistration)
class StudentSubjectRegistrationAdmin(admin.ModelAdmin):
    # When registrations exist for a student/period, only registered
    # subjects count toward results; none = pre-v1.2 behaviour.
    list_display = ("student", "subject", "session", "term", "is_elective")
    list_filter = ("session", "term", "subject", "is_elective")
    search_fields = ("student__student_id", "student__full_name", "subject__name")
    autocomplete_fields = ("student", "subject")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("student__full_name", "session", "term", "subject__name")


@admin.register(PromotionRecord)
class PromotionRecordAdmin(admin.ModelAdmin):
    # Append-only audit of applied promotion-batch moves (v1.2);
    # read-only so batch history cannot be rewritten casually.
    list_display = (
        "student", "session", "term", "decision", "engine_decision",
        "overridden", "from_class", "to_class", "applied_by", "created_at",
    )
    list_filter = ("decision", "overridden", "session", "term")
    search_fields = ("student__student_id", "student__full_name", "override_reason")
    readonly_fields = (
        "student", "term", "session", "decision", "engine_decision",
        "overridden", "override_reason", "from_class", "to_class",
        "applied_by", "created_at",
    )
    ordering = ("-created_at", "student__full_name")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(ModerationRecord)
class ModerationRecordAdmin(admin.ModelAdmin):
    # Score-moderation history (v1.3). Read-only: proposals and
    # decisions go through the moderation page/API so the approver
    # gate, separation of duties, stale-proposal checks and audit
    # trail cannot be bypassed here.
    list_display = (
        "student", "subject", "session", "term", "status",
        "original_ca_score", "proposed_ca_score",
        "original_exam_score", "proposed_exam_score",
        "proposer_label", "approver_label", "created_at", "decided_at",
    )
    list_filter = ("status", "session", "term", "subject")
    search_fields = (
        "student__student_id", "student__full_name", "subject__name",
        "reason", "proposer_label", "approver_label",
    )
    readonly_fields = (
        "student", "subject", "score", "term", "session",
        "original_ca_score", "original_exam_score", "original_ca_max",
        "original_exam_max", "proposed_ca_score", "proposed_exam_score",
        "reason", "proposer", "proposer_label", "approver",
        "approver_label", "status", "decision_note", "reversed_by",
        "reversed_by_label", "created_at", "updated_at", "decided_at",
        "reversed_at",
    )
    ordering = ("-created_at", "-id")

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(GuardianProfile)
class GuardianProfileAdmin(admin.ModelAdmin):
    # Staff normally link guardians via the guardian-admin page,
    # which only links existing user accounts (no self-signup, no
    # account creation). The admin inspects/edits the same rows.
    list_display = ("user", "created_at", "updated_at")
    search_fields = ("user__username", "students__student_id",
                     "students__full_name")
    autocomplete_fields = ("user", "students")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("user__username",)


@admin.register(ReportRelease)
class ReportReleaseAdmin(admin.ModelAdmin):
    # No row = released (pre-v1.4); release_at blank = explicitly
    # unreleased. Staff normally use the report-releases page, which
    # audits every transition; direct admin edits are not audited.
    list_display = (
        "school_class", "session", "term", "release_at",
        "released_by", "updated_at",
    )
    list_filter = ("session", "term", "school_class")
    search_fields = ("school_class__name", "session", "term")
    autocomplete_fields = ("school_class", "released_by")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("session", "term", "school_class__name")


@admin.register(Announcement)
class AnnouncementAdmin(admin.ModelAdmin):
    # Staff normally use the announcements page, which records the
    # recorded-only outbox row on publication and audits changes.
    # outbox_recorded_at is read-only here so that bookkeeping cannot
    # be rewritten casually; announcements created directly in the
    # admin get their outbox record on the next portal/dashboard view
    # once current.
    list_display = (
        "title", "audience", "school_class", "publish_at",
        "expires_at", "created_by", "outbox_recorded_at",
    )
    list_filter = ("audience", "school_class")
    search_fields = ("title", "body")
    autocomplete_fields = ("school_class", "created_by")
    readonly_fields = ("outbox_recorded_at", "created_at", "updated_at")
    ordering = ("-publish_at", "-id")


@admin.register(AssessmentComponent)
class AssessmentComponentAdmin(admin.ModelAdmin):
    # CA component configuration (v1.5); staff normally manage these
    # on the school-settings page. Recorded component scores derive
    # the CA total and win over manual CA.
    list_display = ("name", "max_score", "weight", "sort_order",
                    "updated_at")
    search_fields = ("name",)
    ordering = ("sort_order", "name")


@admin.register(ComponentScore)
class ComponentScoreAdmin(admin.ModelAdmin):
    # Recorded CA component marks (v1.5). The derived CA total is
    # recomputed by the core, never stored.
    list_display = (
        "student", "subject", "component", "session", "term",
        "score", "updated_at",
    )
    list_filter = ("session", "term", "component", "subject")
    search_fields = (
        "student__student_id", "student__full_name", "subject__name",
        "component__name", "session", "term",
    )
    autocomplete_fields = ("student", "subject", "component")
    ordering = (
        "student__full_name", "subject__name", "session", "term",
    )


@admin.register(ExamSlot)
class ExamSlotAdmin(admin.ModelAdmin):
    # Exam timetable slots (v1.6); staff normally manage these on the
    # exam-timetable page, which runs core clash detection and audits
    # confirmed clashes. The admin is an inspection/correction surface.
    list_display = (
        "school_class", "subject", "session", "term", "exam_date",
        "start_time", "duration_minutes", "venue", "invigilator",
    )
    list_filter = ("session", "term", "school_class", "subject")
    search_fields = (
        "school_class__name", "subject__name", "venue", "invigilator",
    )
    autocomplete_fields = ("school_class", "subject", "created_by")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("exam_date", "start_time", "school_class__name")


@admin.register(Question)
class QuestionAdmin(admin.ModelAdmin):
    # Question-bank rows (v1.7). STAFF ONLY: answer_key is the MCQ
    # letter or model answer, so this admin (like the question-bank
    # page) must never be exposed to students/guardians. Validation
    # is the model's clean(), which runs the core validator.
    list_display = (
        "subject", "topic", "difficulty", "qtype", "marks",
        "is_active", "updated_at",
    )
    list_filter = ("subject", "difficulty", "qtype", "is_active")
    search_fields = ("text", "topic", "subject__name")
    autocomplete_fields = ("subject", "created_by")
    readonly_fields = ("created_at", "updated_at")
    ordering = ("subject__name", "topic", "difficulty", "id")


@admin.register(Quiz)
class QuizAdmin(admin.ModelAdmin):
    # Assembled quizzes (v1.7); staff normally assemble these on
    # the quizzes page so selection stays seed-deterministic and
    # audited. The admin is an inspection/correction surface.
    list_display = (
        "title", "subject", "school_class", "session", "term",
        "is_online_enabled", "max_attempts", "time_limit_minutes",
        "created_at",
    )
    list_filter = ("session", "term", "subject", "is_online_enabled")
    search_fields = ("title", "subject__name", "school_class__name")
    autocomplete_fields = (
        "subject", "school_class", "component", "created_by",
    )
    readonly_fields = ("created_at", "updated_at")
    ordering = ("-created_at", "-id")


@admin.register(QuizQuestion)
class QuizQuestionAdmin(admin.ModelAdmin):
    # Snapshotted quiz questions (v1.7), read-only: marks and
    # correct_answer were copied at assembly time so later bank
    # edits cannot change a paper or a marked attempt, and editing
    # them here would break that guarantee. correct_answer is
    # staff-only, like the bank answer key.
    list_display = ("quiz", "order", "question", "qtype", "marks")
    list_filter = ("qtype",)
    search_fields = ("quiz__title", "question__text", "question__topic")
    autocomplete_fields = ("quiz", "question")
    readonly_fields = (
        "quiz", "question", "order", "qtype", "marks",
        "correct_answer",
    )
    ordering = ("quiz", "order", "id")

    def has_add_permission(self, request):
        return False


@admin.register(QuizAttempt)
class QuizAttemptAdmin(admin.ModelAdmin):
    # Online attempts (v1.7). Codes are issued on the quiz page so
    # the raw code is shown once; only its hash exists here and it
    # is read-only, as are the recorded answers and scores (teacher
    # marking goes through the quiz page so it stays audited).
    list_display = (
        "student", "quiz", "status", "auto_score", "manual_score",
        "total_score", "max_score", "submitted_at",
        "component_applied_at", "created_at",
    )
    list_filter = ("status", "quiz__subject", "quiz__term")
    search_fields = (
        "student__student_id", "student__full_name", "quiz__title",
    )
    autocomplete_fields = (
        "quiz", "student", "marked_by", "component_applied_by",
        "issued_by",
    )
    readonly_fields = (
        "access_code_hash", "answers", "manual_marks", "auto_score",
        "manual_score", "total_score", "max_score", "started_at",
        "deadline_at", "submitted_at", "component_applied_at",
        "created_at", "updated_at",
    )
    ordering = ("quiz", "student__full_name", "id")

    def has_add_permission(self, request):
        return False


@admin.register(Rubric)
class RubricAdmin(admin.ModelAdmin):
    # Rubrics (v1.8); staff normally use the builder page, which
    # parses the core line format. clean() runs core validation.
    list_display = ("title", "subject", "updated_at")
    list_filter = ("subject",)
    search_fields = ("title", "subject__name")
    autocomplete_fields = ("subject", "created_by")
    readonly_fields = ("created_at", "updated_at")


@admin.register(LearningObjective)
class LearningObjectiveAdmin(admin.ModelAdmin):
    list_display = ("subject", "code", "title", "sort_order",
                    "is_active")
    list_filter = ("subject", "is_active")
    search_fields = ("code", "title", "subject__name")
    autocomplete_fields = ("subject",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(Assignment)
class AssignmentAdmin(admin.ModelAdmin):
    list_display = ("title", "school_class", "subject", "due_at",
                    "max_marks", "is_published")
    list_filter = ("session", "term", "subject", "is_published")
    search_fields = ("title", "subject__name", "school_class__name")
    autocomplete_fields = (
        "school_class", "subject", "component", "rubric",
        "created_by",
    )
    filter_horizontal = ("objectives",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(AssignmentSubmission)
class AssignmentSubmissionAdmin(admin.ModelAdmin):
    # Code hashes are read-only and raw codes never exist here;
    # grading goes through the assignment page so it stays audited.
    list_display = ("student", "assignment", "status", "source",
                    "is_late", "grade_score", "submitted_at")
    list_filter = ("status", "source", "is_late")
    search_fields = (
        "student__student_id", "student__full_name",
        "assignment__title",
    )
    autocomplete_fields = (
        "assignment", "student", "graded_by",
        "component_applied_by", "issued_by",
    )
    readonly_fields = (
        "access_code_hash", "submitted_at", "is_late", "graded_at",
        "component_applied_at", "created_at", "updated_at",
    )

    def has_add_permission(self, request):
        return False


@admin.register(MeetingEvent)
class MeetingEventAdmin(admin.ModelAdmin):
    list_display = ("title", "school_class", "session", "term",
                    "is_published")
    list_filter = ("session", "term", "is_published")
    search_fields = ("title", "school_class__name")
    autocomplete_fields = ("school_class", "created_by")
    readonly_fields = ("created_at", "updated_at")


@admin.register(MeetingSlot)
class MeetingSlotAdmin(admin.ModelAdmin):
    list_display = ("event", "starts_at", "ends_at", "teacher_label",
                    "location")
    list_filter = ("event",)
    search_fields = ("event__title", "teacher_label", "location")
    autocomplete_fields = ("event",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(MeetingBooking)
class MeetingBookingAdmin(admin.ModelAdmin):
    # Bookings/cancellations go through portal/staff pages so they
    # stay audited; conditional unique constraints prevent clashes.
    list_display = ("student", "event", "slot", "status",
                    "cancelled_at", "cancelled_by_label")
    list_filter = ("status", "event")
    search_fields = (
        "student__student_id", "student__full_name", "event__title",
    )
    autocomplete_fields = ("slot", "event", "student", "guardian")
    readonly_fields = ("created_at", "updated_at")

    def has_add_permission(self, request):
        return False


# ---------------------------------------------------------------------------
# v1.9: fees, library, behaviour points, clinic visits
# ---------------------------------------------------------------------------

class FeeLineItemInline(admin.TabularInline):
    model = FeeLineItem
    extra = 0
    readonly_fields = ("created_at", "updated_at")


class FeePaymentInline(admin.TabularInline):
    model = FeePayment
    extra = 0
    readonly_fields = ("created_at", "updated_at")


@admin.register(FeeInvoice)
class FeeInvoiceAdmin(admin.ModelAdmin):
    # Recorded payments only -- there is no gateway to configure.
    list_display = (
        "invoice_ref", "student", "session", "term",
        "currency_label", "due_date", "created_at",
    )
    list_filter = ("session", "term")
    search_fields = (
        "student__student_id", "student__full_name", "session",
        "term",
    )
    autocomplete_fields = ("student", "created_by")
    readonly_fields = ("created_at", "updated_at")
    inlines = (FeeLineItemInline, FeePaymentInline)
    ordering = ("session", "term", "student__full_name", "id")


@admin.register(FeeLineItem)
class FeeLineItemAdmin(admin.ModelAdmin):
    list_display = ("invoice", "description", "amount")
    search_fields = ("description", "invoice__student__student_id")
    autocomplete_fields = ("invoice",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(FeePayment)
class FeePaymentAdmin(admin.ModelAdmin):
    list_display = (
        "invoice", "amount", "method_label", "reference",
        "paid_on", "recorded_by",
    )
    list_filter = ("paid_on", "method_label")
    search_fields = (
        "reference", "method_label",
        "invoice__student__student_id",
    )
    autocomplete_fields = ("invoice", "recorded_by")
    readonly_fields = ("created_at", "updated_at")


@admin.register(LibraryBook)
class LibraryBookAdmin(admin.ModelAdmin):
    list_display = ("title", "author", "isbn", "subject", "is_active")
    list_filter = ("is_active", "subject")
    search_fields = ("title", "author", "isbn")
    autocomplete_fields = ("subject",)
    readonly_fields = ("created_at", "updated_at")
    ordering = ("title", "author", "id")


@admin.register(BookCopy)
class BookCopyAdmin(admin.ModelAdmin):
    list_display = ("copy_code", "book", "status", "updated_at")
    list_filter = ("status",)
    search_fields = ("copy_code", "book__title")
    autocomplete_fields = ("book",)
    readonly_fields = ("created_at", "updated_at")


@admin.register(LibraryLoan)
class LibraryLoanAdmin(admin.ModelAdmin):
    list_display = (
        "copy", "student", "borrowed_on", "due_on", "returned_on",
        "issued_by",
    )
    list_filter = ("due_on", "returned_on")
    search_fields = (
        "copy__copy_code", "copy__book__title",
        "student__student_id", "student__full_name",
    )
    autocomplete_fields = ("copy", "student", "issued_by")
    readonly_fields = ("created_at", "updated_at")


@admin.register(LibraryReservation)
class LibraryReservationAdmin(admin.ModelAdmin):
    list_display = (
        "book", "student", "status", "reserved_at", "ready_until",
    )
    list_filter = ("status",)
    search_fields = (
        "book__title", "student__student_id", "student__full_name",
    )
    autocomplete_fields = ("book", "student")
    readonly_fields = ("reserved_at", "created_at", "updated_at")


@admin.register(BehaviourRecord)
class BehaviourRecordAdmin(admin.ModelAdmin):
    list_display = (
        "student", "category", "points", "occurred_on",
        "detail_notes_staff_only", "recorded_by",
    )
    list_filter = ("category", "detail_notes_staff_only")
    search_fields = (
        "student__student_id", "student__full_name", "summary",
    )
    autocomplete_fields = ("student", "recorded_by")
    readonly_fields = ("created_at", "updated_at")


@admin.register(ClinicVisit)
class ClinicVisitAdmin(admin.ModelAdmin):
    """Clinic visits: health-role staff/superusers only (v1.9).

    Staff status alone grants nothing here -- view/add/change/
    delete all require ``services.is_health_staff`` and the
    queryset is empty for everyone else, so staff notes cannot be
    reached through the admin by non-health staff. There is no
    diagnosis field to show.
    """

    list_display = (
        "student", "visited_on", "reason_category", "follow_up_on",
        "recorded_by",
    )
    list_filter = ("visited_on", "reason_category")
    search_fields = (
        "student__student_id", "student__full_name",
        "reason_category", "guardian_summary",
    )
    autocomplete_fields = ("student", "recorded_by")
    readonly_fields = ("created_at", "updated_at")

    def _health(self, request):
        return services.is_health_staff(
            getattr(request, "user", None)
        )

    def has_view_permission(self, request, obj=None):
        return self._health(request)

    def has_add_permission(self, request):
        return self._health(request)

    def has_change_permission(self, request, obj=None):
        return self._health(request)

    def has_delete_permission(self, request, obj=None):
        return self._health(request)

    def has_module_permission(self, request):
        return self._health(request)

    def get_queryset(self, request):
        queryset = super().get_queryset(request)
        if not self._health(request):
            return queryset.none()
        return queryset
