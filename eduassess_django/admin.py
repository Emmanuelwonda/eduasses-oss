"""Django admin registrations for EduAssess.

The admin is a staff data-entry/inspection surface. Comment decisions
made here still go through the same status field the views use; the
audit log is read-only so its history cannot be rewritten casually.
"""
from django.contrib import admin

from .models import AuditLog, CommentApproval, SchoolClass, Score, Student, Subject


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
        "student", "session", "term", "status", "provider", "teacher",
        "created_at", "decided_at",
    )
    list_filter = ("status", "provider", "session", "term")
    search_fields = (
        "student__student_id", "student__full_name",
        "suggestion_text", "approved_text", "session", "term",
    )
    autocomplete_fields = ("student", "teacher")
    readonly_fields = ("created_at", "updated_at")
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
