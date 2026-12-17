"""EduAssess OSS: open-source AI assessment and gradebook toolkit."""

__version__ = "0.4.0"

from .ai import CommentWorkflow, MockProvider, OpenAICompatibleProvider
from .broadsheet import (
    broadsheet,
    export_broadsheet_csv,
    render_broadsheet_html,
    student_progress,
    subject_analytics,
)
from .bulk import BulkEntry, build_bulk_report_zip
from .domains import (
    AttendanceSummary, DomainConfig, DomainRating, PromotionDecision,
    PromotionRules, Remark, ReportCardExtras, evaluate_promotion,
)
from .gradebook import class_summary, grade_for, rank_students, weighted_total
from .transcript import build_transcript
from .pdf_report import render_report_card_pdf
from .models import EXAMPLE_BANDS, GradeBand, GradingConfig, Student, SubjectScore

__all__ = [
    "__version__", "CommentWorkflow", "MockProvider", "OpenAICompatibleProvider",
    "broadsheet", "export_broadsheet_csv", "render_broadsheet_html",
    "student_progress", "subject_analytics",
    "BulkEntry", "build_bulk_report_zip",
    "class_summary", "grade_for", "rank_students", "weighted_total",
    "render_report_card_pdf", "EXAMPLE_BANDS", "GradeBand", "GradingConfig", "Student", "SubjectScore",
    "AttendanceSummary", "DomainConfig", "DomainRating", "PromotionDecision",
    "PromotionRules", "Remark", "ReportCardExtras", "evaluate_promotion",
    "build_transcript",
]
