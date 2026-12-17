"""Django admin registrations for EduAssess.

The admin is a staff data-entry/inspection surface. Comment decisions
made here still go through the same status field the views use; the
audit log is read-only so its history cannot be rewritten casually.
"""
from django.contrib import admin

from .models import (
    Attendance, AuditLog, CommentApproval, DomainRating,
    PromotionDecision, Remark, SchoolClass, Score, Student, Subject,
)


@admin.register(SchoolClass)
class SchoolClassAdmin(admin.ModelAdmin):
    list_display = ("name", "academic_year", "created_at", "updated_at")
    search_fields = ("name", "academic_year")
    ordering = ("name", "academic_year")


@admin.register(Student)
class StudentAdmin(admin.ModelAdmin):
    list_display = ("student_id", "full_name", "school_class", "is_active", "updated_at")
    list_filter = ("is_active", "school_class")
    search_fields = ("student_id", "full_name")
    ordering = ("full_name", "student_id")


@admin.register(Subject)
class SubjectAdmin(admin.ModelAdmin):
    list_display = ("name", "code", "created_at")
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
