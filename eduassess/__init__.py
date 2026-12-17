"""EduAssess OSS: open-source AI assessment and gradebook toolkit."""

__version__ = "1.9.0"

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
from .comment_templates import (
    DEFAULT_COMMENT_TEMPLATES, TEMPLATE_PROVIDER, TEMPLATE_VERSION,
    CommentTemplates, TemplateComment, generate_template_comment,
)
from .verification import (
    normalize_verification_code, verification_code_for_result,
    verify_report_code,
)
# Added in 1.3.0 (additive; see docs/api-stability.md).
from .awards import (
    AWARD_KINDS, AttendanceRecord, Award, StudentAverage,
    SubjectAwardEntry, most_improved, overall_top, perfect_attendance,
    subject_best,
)
from .certificates import render_certificate_html, render_certificate_pdf
# Added in 1.4.0 (additive; see docs/api-stability.md).
from .comment_analytics import edit_similarity, summarise_comment_quality
# Added in 1.5.0 (additive; see docs/api-stability.md).
from .class_lists import (
    CLASS_LIST_KINDS, CLASS_LIST_ORDERS, ClassListStudent,
    order_class_list, render_class_list_html, render_class_list_pdf,
)
from .components import (
    AssessmentComponent, DerivedCA, components_from_dicts,
    derive_ca_total, validate_components,
)
from .gpa import (
    EXAMPLE_GRADE_POINT_SCALE, CoursePoints, CourseResult, GpaResult,
    GradePointBand, class_gpa_summary, cumulative_gpa,
    grade_point_scale_from_dicts, grade_points_for, semester_gpa,
    validate_grade_point_scale,
)
from .intervention import (
    EXAMPLE_INTERVENTION_RULES, INTERVENTION_REASON_CODES,
    InterventionFlag, InterventionReason, InterventionRules,
    InterventionStudent, TermAverage, flag_interventions,
    intervention_rules_from_dict,
)
from .simulator import (
    AssessmentWeights, SimulationResult, simulate_grade_boundaries,
    simulate_weights,
)
# Added in 1.6.0 (additive; see docs/api-stability.md).
from .id_cards import (
    IdCard, id_card_code, render_id_card_sheet_html,
    render_id_cards_pdf,
)
from .timetable import (
    CLASH_KINDS, ExamSlotInfo, TimetableClash, detect_clashes,
    render_timetable_html, render_timetable_pdf, slot_end_time,
)
# Added in 1.7.0 (additive; see docs/api-stability.md).
from .question_bank import (
    QUESTION_DIFFICULTIES, QUESTION_TYPES, BankQuestion,
    InsufficientQuestionsError, Paper, PaperSection, assemble_paper,
    export_questions_csv, mark_mcq, normalise_answer_key,
    parse_questions_csv, render_marking_scheme_html,
    render_marking_scheme_pdf, render_question_paper_html,
    render_question_paper_pdf, validate_question,
)
from .sms_text import (
    SmsText, format_result_sms, gsm_septets, result_sms_csv,
    sms_segments,
)
# Added in 1.8.0 (additive; see docs/api-stability.md).
from .assignments import scale_to_max, submission_is_late
from .mastery import (
    DEFAULT_MIN_EVIDENCE, MASTERY_STATUSES, Evidence, MasteryResult,
    compute_mastery,
)
from .rubrics import (
    CriterionGrade, Rubric, RubricCriterion, RubricGrade,
    RubricLevel, grade_rubric, parse_rubric_spec, render_rubric_html,
    rubric_from_dicts, rubric_to_dicts, validate_rubric,
)
# Added in 1.9.0 (additive; see docs/api-stability.md).
from .behaviour import (
    BEHAVIOUR_CATEGORIES, BehaviourRecordInfo, PointsSummary,
    points_by_group, points_by_student, summarise_points,
    validate_behaviour_points,
)
from .clinic import (
    ClinicVisitInfo, clinic_visit_counts, guardian_clinic_summary,
)
from .fees import (
    FEE_STATUSES, DefaulterSummary, FeeLineInfo, FeePaymentInfo,
    InvoiceSummary, defaulter_summary, format_money, invoice_summary,
    render_invoice_html, render_invoice_pdf, render_receipt_html,
    render_receipt_pdf, to_decimal, validate_fee_amount,
)
from .library import (
    LOAN_STATUSES, RESERVATION_STATUSES, LoanInfo, ReservationInfo,
    is_overdue, loan_status, next_reservation, overdue_days,
    reservation_queue, validate_loan_dates,
)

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
    # Added in 1.1.0 (additive; see docs/api-stability.md).
    "TEMPLATE_PROVIDER", "TEMPLATE_VERSION", "CommentTemplates",
    "DEFAULT_COMMENT_TEMPLATES", "TemplateComment",
    "generate_template_comment", "verification_code_for_result",
    "normalize_verification_code", "verify_report_code",
    # Added in 1.3.0 (additive; see docs/api-stability.md).
    "AWARD_KINDS", "Award", "StudentAverage", "SubjectAwardEntry",
    "AttendanceRecord", "overall_top", "subject_best", "most_improved",
    "perfect_attendance", "AssessmentWeights", "SimulationResult",
    "simulate_grade_boundaries", "simulate_weights",
    "render_certificate_html", "render_certificate_pdf",
    # Added in 1.4.0 (additive; see docs/api-stability.md).
    "edit_similarity", "summarise_comment_quality",
    # Added in 1.5.0 (additive; see docs/api-stability.md).
    "AssessmentComponent", "DerivedCA", "components_from_dicts",
    "derive_ca_total", "validate_components",
    "EXAMPLE_GRADE_POINT_SCALE", "GradePointBand", "CourseResult",
    "CoursePoints", "GpaResult", "grade_points_for", "semester_gpa",
    "cumulative_gpa", "class_gpa_summary",
    "grade_point_scale_from_dicts", "validate_grade_point_scale",
    "EXAMPLE_INTERVENTION_RULES", "INTERVENTION_REASON_CODES",
    "InterventionRules", "InterventionStudent", "InterventionFlag",
    "InterventionReason", "TermAverage", "flag_interventions",
    "intervention_rules_from_dict",
    "CLASS_LIST_KINDS", "CLASS_LIST_ORDERS", "ClassListStudent",
    "order_class_list", "render_class_list_html",
    "render_class_list_pdf",
    # Added in 1.6.0 (additive; see docs/api-stability.md).
    "CLASH_KINDS", "ExamSlotInfo", "TimetableClash",
    "detect_clashes", "slot_end_time", "render_timetable_html",
    "render_timetable_pdf",
    "IdCard", "id_card_code", "render_id_card_sheet_html",
    "render_id_cards_pdf",
    # Added in 1.7.0 (additive; see docs/api-stability.md).
    "QUESTION_TYPES", "QUESTION_DIFFICULTIES", "BankQuestion",
    "Paper", "PaperSection", "InsufficientQuestionsError",
    "validate_question", "normalise_answer_key",
    "parse_questions_csv", "export_questions_csv",
    "assemble_paper", "mark_mcq",
    "render_question_paper_html", "render_question_paper_pdf",
    "render_marking_scheme_html", "render_marking_scheme_pdf",
    "SmsText", "gsm_septets", "sms_segments",
    "format_result_sms", "result_sms_csv",
    # Added in 1.8.0 (additive; see docs/api-stability.md).
    "submission_is_late", "scale_to_max",
    "DEFAULT_MIN_EVIDENCE", "MASTERY_STATUSES", "Evidence",
    "MasteryResult", "compute_mastery",
    "Rubric", "RubricCriterion", "RubricLevel", "CriterionGrade",
    "RubricGrade", "validate_rubric", "rubric_from_dicts",
    "rubric_to_dicts", "parse_rubric_spec", "grade_rubric",
    "render_rubric_html",
    # Added in 1.9.0 (additive; see docs/api-stability.md).
    "FEE_STATUSES", "FeeLineInfo", "FeePaymentInfo",
    "InvoiceSummary", "DefaulterSummary", "to_decimal",
    "validate_fee_amount", "invoice_summary", "format_money",
    "defaulter_summary", "render_invoice_html",
    "render_invoice_pdf", "render_receipt_html",
    "render_receipt_pdf",
    "LOAN_STATUSES", "RESERVATION_STATUSES", "LoanInfo",
    "ReservationInfo", "loan_status", "is_overdue",
    "overdue_days", "validate_loan_dates", "next_reservation",
    "reservation_queue",
    "BEHAVIOUR_CATEGORIES", "BehaviourRecordInfo",
    "PointsSummary", "validate_behaviour_points",
    "summarise_points", "points_by_student", "points_by_group",
    "ClinicVisitInfo", "guardian_clinic_summary",
    "clinic_visit_counts",
]
