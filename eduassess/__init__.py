"""EduAssess OSS: open-source AI assessment and gradebook toolkit."""

__version__ = "1.0.0"

from .ai import (
    PROMPT_VERSION, AIError, CommentWorkflow, MockProvider,
    MonthlyCallCap, OpenAICompatibleProvider, ProviderUsage,
)
from .broadsheet import (
    broadsheet,
    export_broadsheet_csv,
    render_broadsheet_html,
    student_progress,
    subject_analytics,
)
from .branding import (
    ReportLayout, SchoolBranding, best_text_colour, contrast_ratio,
    contrast_warning,
)
from .bulk import BulkEntry, build_bulk_report_zip
from .domains import (
    AttendanceSummary, DomainConfig, DomainRating, PromotionDecision,
    PromotionRules, Remark, ReportCardExtras, evaluate_promotion,
)
from .gradebook import class_summary, grade_for, rank_students, weighted_total
from .transcript import build_transcript
from .xlsx_io import (
    export_broadsheet_xlsx, export_results_xlsx, export_students_xlsx,
    import_students_xlsx, read_xlsx, validate_students_xlsx, write_xlsx,
)
from .pdf_report import render_report_card_pdf
from .security import (
    FixedWindowRateLimiter, RateLimitResult, RedactingFilter,
    check_upload_size, escape_csv_cell, escape_csv_row, redact_text,
    retention_cutoff, safe_filename, validate_zip_entries,
)
from .models import EXAMPLE_BANDS, GradeBand, GradingConfig, Student, SubjectScore

__all__ = [
    "__version__", "PROMPT_VERSION", "AIError", "CommentWorkflow",
    "MockProvider", "MonthlyCallCap", "OpenAICompatibleProvider",
    "ProviderUsage",
    "broadsheet", "export_broadsheet_csv", "render_broadsheet_html",
    "student_progress", "subject_analytics",
    "BulkEntry", "build_bulk_report_zip",
    "SchoolBranding", "ReportLayout", "contrast_ratio",
    "best_text_colour", "contrast_warning",
    "class_summary", "grade_for", "rank_students", "weighted_total",
    "render_report_card_pdf", "EXAMPLE_BANDS", "GradeBand", "GradingConfig", "Student", "SubjectScore",
    "AttendanceSummary", "DomainConfig", "DomainRating", "PromotionDecision",
    "PromotionRules", "Remark", "ReportCardExtras", "evaluate_promotion",
    "build_transcript",
    "write_xlsx", "read_xlsx", "import_students_xlsx",
    "validate_students_xlsx", "export_students_xlsx",
    "export_results_xlsx", "export_broadsheet_xlsx",
    "FixedWindowRateLimiter", "RateLimitResult", "RedactingFilter",
    "check_upload_size", "escape_csv_cell", "escape_csv_row",
    "redact_text", "retention_cutoff", "safe_filename",
    "validate_zip_entries",
]
