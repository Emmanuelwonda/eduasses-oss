"""URL routes for the EduAssess Django layer.

Include from a host project, e.g.::

    path("eduassess/", include("eduassess_django.urls"))

Staff views are gated by ``views.staff_required`` (HTML) and
``views.api_staff_required`` / ``views.api_auth_required`` (JSON API,
403 JSON instead of a redirect; staff session or scoped API key).
v1.9 adds ``fees/`` (+ detail, printable invoice/receipt
HTML+PDF, ``fees/defaulters/``; whole-school sensitive, recorded
payments only -- no gateway), ``library/`` (+ loans/return,
reservations), ``behaviour/`` (house/class totals, no negative
leaderboard), ``clinic/`` (health-role staff only, audited) and
guardian-portal fees/library/behaviour/clinic for the guardian's
own child. v1.8 adds ``assignments/`` (+ detail, CA-component apply, public
``assignment-submit/<code>/``), ``rubrics/`` (+ printable sheet),
``objectives/`` (+ class mastery heatmap, student mastery),
``meetings/`` (+ roster), guardian-portal assignments/mastery/
meetings for the guardian's own child, and signed-link
``guardian/<token>/assignments/``. v1.7 adds ``question-bank/`` (+ CSV export/delete, staff only --
answer keys on show), ``quizzes/`` (assemble from the bank;
``quizzes/<pk>/`` detail with printable paper, staff-only marking
scheme, access-code issuing, teacher marking and CA-component
application), the public ``quiz/<code>/`` online attempt (code
resolves one attempt by hash, generic 404s, rate-limited) and
``sms-results/`` (+ CSV; message text only, nothing is sent).
v1.6 adds ``exam-timetable/`` (staff add/delete with core clash
warnings + explicit confirmation, printable HTML/PDF per class),
``id-cards/`` (bulk student ID cards, HTML sheet + PDF),
``data-quality/`` (+ CSV, checks with denominators) and the guardian
portal's own-child ``portal/students/<pk>/timetable/``. v1.5 adds
``interventions/`` (+ CSV/API, staff only -- never
guardian-visible), ``gpa-summary/`` (+ CSV/API) and printable
``class-lists/`` (register/score-sheet/seating HTML + PDF).
The only public routes are ``guardian/<token>/`` and its PDF: the
signed token is the sole identifier and every failure is a generic
404 (see ``views.guardian_report``). v1.4 adds the guardian portal
(``portal/``; host-provided login, linked guardians only),
``guardian-admin/``, ``report-releases/`` (the release gate also
covers signed guardian links), ``announcements/`` and
``comment-analytics/``. v1.3 adds ``moderation/``,
``awards/`` (+ certificate HTML/PDF/ZIP), ``simulator/`` (preview
only, writes nothing) and ``class-comparison/`` (+ CSV), with
``api/moderations/`` and ``api/simulator/``. v1.2 adds ``attendance-register/``, ``subject-registration/``,
``promotion-batch/``, ``term-rollover/`` and
``api/subject-registrations/``. v1.1 added ``bulk-generate/``,
``verify-report/`` and their API counterparts; with
``EDUASSESS_ENFORCE_TEACHER_SCOPE`` on, staff-session requests are
limited to assigned classes (API-key requests are unaffected).
"""
from django.urls import path

from . import (
    class_tools, comment_analytics_views, exam_tools, insights,
    learning_tools, moderation, portal, promotion_batch, quiz_tools,
    registers, school_tools, views,
)

app_name = "eduassess"

urlpatterns = [
    path("", views.results_list, name="results"),
    path("dashboard/", views.dashboard, name="dashboard"),
    path("api-keys/", views.api_keys, name="api_keys"),
    path("outbox/", views.outbox, name="outbox"),
    path("import/", views.csv_import, name="csv_import"),
    path("score-grid/", views.score_grid, name="score_grid"),
    path("bulk-generate/", views.bulk_generate, name="bulk_generate"),
    path("attendance-register/", registers.attendance_register, name="attendance_register"),
    path("attendance-register.csv", registers.attendance_csv, name="attendance_csv"),
    path("subject-registration/", registers.subject_registration, name="subject_registration"),
    path("promotion-batch/", promotion_batch.promotion_batch_page, name="promotion_batch"),
    path("term-rollover/", promotion_batch.term_rollover_page, name="term_rollover"),
    path("verify-report/", views.verify_report, name="verify_report"),
    path("guardian-admin/", portal.guardian_admin, name="guardian_admin"),
    path("report-releases/", portal.report_releases, name="report_releases"),
    path("announcements/", portal.announcements_page, name="announcements"),
    path(
        "comment-analytics/",
        comment_analytics_views.comment_quality_page,
        name="comment_analytics",
    ),
    path("portal/", portal.portal_home, name="portal_home"),
    path("portal/logout/", portal.portal_logout, name="portal_logout"),
    path(
        "portal/students/<int:pk>/",
        portal.portal_student,
        name="portal_student",
    ),
    path(
        "portal/students/<int:pk>/report/",
        portal.portal_report,
        name="portal_report",
    ),
    path(
        "portal/students/<int:pk>/transcript/",
        portal.portal_transcript,
        name="portal_transcript",
    ),
    path(
        "portal/students/<int:pk>/attendance/",
        portal.portal_attendance,
        name="portal_attendance",
    ),
    path(
        "portal/students/<int:pk>/timetable/",
        exam_tools.portal_timetable,
        name="portal_timetable",
    ),
    path("moderation/", moderation.moderation_page, name="moderation"),
    path("awards/", insights.awards_page, name="awards"),
    path(
        "awards/certificate/",
        insights.award_certificate,
        name="award_certificate",
    ),
    path(
        "awards/certificate.pdf",
        insights.award_certificate_pdf,
        name="award_certificate_pdf",
    ),
    path(
        "awards/certificates.zip",
        insights.award_certificates_zip,
        name="award_certificates_zip",
    ),
    path("simulator/", insights.grade_simulator_page, name="grade_simulator"),
    path(
        "class-comparison/",
        insights.class_comparison_page,
        name="class_comparison",
    ),
    path(
        "class-comparison.csv",
        insights.class_comparison_csv,
        name="class_comparison_csv",
    ),
    # v1.5: intervention list (staff only), GPA summary, printable
    # class lists.
    path("interventions/", class_tools.interventions_page,
         name="interventions"),
    path("interventions.csv", class_tools.interventions_csv,
         name="interventions_csv"),
    path("gpa-summary/", class_tools.gpa_summary_page,
         name="gpa_summary"),
    path("gpa-summary.csv", class_tools.gpa_summary_csv,
         name="gpa_summary_csv"),
    path("class-lists/", class_tools.class_lists_page,
         name="class_lists"),
    path("class-lists/print/", class_tools.class_list_print,
         name="class_list_print"),
    path("class-lists/print.pdf", class_tools.class_list_pdf,
         name="class_list_pdf"),
    # v1.6: exam timetable, student ID cards, data-quality checks.
    path("exam-timetable/", exam_tools.exam_timetable_page,
         name="exam_timetable"),
    path("exam-timetable/print/", exam_tools.exam_timetable_print,
         name="exam_timetable_print"),
    path("exam-timetable/print.pdf", exam_tools.exam_timetable_pdf,
         name="exam_timetable_pdf"),
    path("id-cards/", exam_tools.id_cards_page, name="id_cards"),
    path("id-cards/print/", exam_tools.id_cards_print,
         name="id_cards_print"),
    path("id-cards/print.pdf", exam_tools.id_cards_pdf,
         name="id_cards_pdf"),
    path("data-quality/", exam_tools.data_quality_page,
         name="data_quality"),
    path("data-quality.csv", exam_tools.data_quality_csv,
         name="data_quality_csv"),
    # v1.7: question bank, quizzes, public attempt, result SMS.
    path("question-bank/", quiz_tools.question_bank,
         name="question_bank"),
    path("question-bank/export.csv", quiz_tools.question_bank_export,
         name="question_bank_export"),
    path("question-bank/<int:pk>/delete/", quiz_tools.question_delete,
         name="question_delete"),
    path("quizzes/", quiz_tools.quiz_list, name="quiz_list"),
    path("quizzes/<int:pk>/", quiz_tools.quiz_detail,
         name="quiz_detail"),
    path("quizzes/<int:pk>/paper/", quiz_tools.quiz_paper,
         name="quiz_paper"),
    path("quizzes/<int:pk>/paper.pdf", quiz_tools.quiz_paper_pdf,
         name="quiz_paper_pdf"),
    path("quizzes/<int:pk>/scheme/", quiz_tools.quiz_scheme,
         name="quiz_scheme"),
    path("quizzes/<int:pk>/scheme.pdf", quiz_tools.quiz_scheme_pdf,
         name="quiz_scheme_pdf"),
    path(
        "quizzes/<int:pk>/attempts/<int:attempt_id>/mark/",
        quiz_tools.quiz_attempt_mark,
        name="quiz_attempt_mark",
    ),
    path(
        "quizzes/<int:pk>/attempts/<int:attempt_id>/apply-component/",
        quiz_tools.quiz_attempt_apply,
        name="quiz_attempt_apply",
    ),
    path("quiz/<str:code>/", quiz_tools.quiz_attempt,
         name="quiz_attempt"),
    path("sms-results/", quiz_tools.sms_results, name="sms_results"),
    path("sms-results.csv", quiz_tools.sms_results_csv,
         name="sms_results_csv"),
    # v1.8: assignments, rubrics, objectives/mastery, meetings.
    path("assignments/", learning_tools.assignments_page,
         name="assignments"),
    path("assignments/<int:pk>/", learning_tools.assignment_detail,
         name="assignment_detail"),
    path(
        "assignments/<int:pk>/submissions/<int:submission_id>/"
        "apply-component/",
        learning_tools.assignment_apply,
        name="assignment_apply",
    ),
    path("assignment-submit/<str:code>/",
         learning_tools.assignment_submit, name="assignment_submit"),
    path("rubrics/", learning_tools.rubrics_page, name="rubrics"),
    path("rubrics/<int:pk>/print/", learning_tools.rubric_print,
         name="rubric_print"),
    path("objectives/", learning_tools.objectives_page,
         name="objectives"),
    path("objectives/mastery/", learning_tools.mastery_page,
         name="mastery"),
    path("objectives/student/<int:pk>/",
         learning_tools.student_mastery_page, name="student_mastery"),
    path("meetings/", learning_tools.meetings_page, name="meetings"),
    path("meetings/<int:pk>/", learning_tools.meeting_detail,
         name="meeting_detail"),
    path(
        "portal/students/<int:pk>/assignments/",
        learning_tools.portal_assignments,
        name="portal_assignments",
    ),
    path(
        "portal/students/<int:pk>/mastery/",
        learning_tools.portal_mastery,
        name="portal_mastery",
    ),
    path(
        "portal/students/<int:pk>/meetings/",
        learning_tools.portal_meetings,
        name="portal_meetings",
    ),
    # v1.9: fees, library, behaviour points, clinic visits.
    path("fees/", school_tools.fees_page, name="fees"),
    path("fees/defaulters/", school_tools.fee_defaulters,
         name="fee_defaulters"),
    path("fees/<int:pk>/", school_tools.fee_detail,
         name="fee_detail"),
    path("fees/<int:pk>/invoice/", school_tools.fee_invoice_html,
         name="fee_invoice"),
    path("fees/<int:pk>/invoice.pdf", school_tools.fee_invoice_pdf,
         name="fee_invoice_pdf"),
    path(
        "fees/<int:pk>/payments/<int:payment_id>/receipt/",
        school_tools.fee_receipt_html, name="fee_receipt",
    ),
    path(
        "fees/<int:pk>/payments/<int:payment_id>/receipt.pdf",
        school_tools.fee_receipt_pdf, name="fee_receipt_pdf",
    ),
    path("library/", school_tools.library_page, name="library"),
    path("library/loans/", school_tools.library_loans,
         name="library_loans"),
    path(
        "library/loans/<int:pk>/return/",
        school_tools.library_loan_return, name="library_loan_return",
    ),
    path("library/reservations/",
         school_tools.library_reservations,
         name="library_reservations"),
    path("behaviour/", school_tools.behaviour_page,
         name="behaviour"),
    path("clinic/", school_tools.clinic_page, name="clinic"),
    path("clinic/<int:pk>/", school_tools.clinic_detail,
         name="clinic_detail"),
    path(
        "portal/students/<int:pk>/fees/",
        school_tools.portal_fees, name="portal_fees",
    ),
    path(
        "portal/students/<int:pk>/library/",
        school_tools.portal_library, name="portal_library",
    ),
    path(
        "portal/students/<int:pk>/behaviour/",
        school_tools.portal_behaviour, name="portal_behaviour",
    ),
    path(
        "portal/students/<int:pk>/clinic/",
        school_tools.portal_clinic, name="portal_clinic",
    ),
    path("broadsheet/", views.broadsheet_page, name="broadsheet"),
    path("broadsheet.xlsx", views.broadsheet_xlsx, name="broadsheet_xlsx"),
    path("results.xlsx", views.results_xlsx, name="results_xlsx"),
    path("analytics/", views.analytics_page, name="analytics"),
    path("broadsheet/bulk-reports.zip", views.bulk_report_zip, name="bulk_report_zip"),
    path("backup/", views.backup_page, name="backup"),
    path("backup/download/", views.backup_download, name="backup_download"),
    path("audit/", views.audit_log_page, name="audit_log"),
    path("audit.csv", views.audit_csv, name="audit_csv"),
    path("school-settings/", views.school_settings_page, name="school_settings"),
    path("api/health/", views.api_health, name="api_health"),
    path("api/results/", views.api_results, name="api_results"),
    path("api/broadsheet/", views.api_broadsheet, name="api_broadsheet"),
    path("api/analytics/", views.api_analytics, name="api_analytics"),
    path("api/promotions/", views.api_promotions, name="api_promotions"),
    path("api/ai-usage/", views.api_ai_usage, name="api_ai_usage"),
    path(
        "api/bulk-generate-comments/",
        views.api_bulk_generate_comments,
        name="api_bulk_generate_comments",
    ),
    path("api/verify-report/", views.api_verify_report, name="api_verify_report"),
    path(
        "api/subject-registrations/",
        registers.api_subject_registrations,
        name="api_subject_registrations",
    ),
    path("api/moderations/", moderation.api_moderations, name="api_moderations"),
    path(
        "api/moderations/<int:record_id>/decide/",
        moderation.api_moderation_decide,
        name="api_moderation_decide",
    ),
    path(
        "api/simulator/",
        insights.api_grade_simulator,
        name="api_grade_simulator",
    ),
    path(
        "api/interventions/",
        class_tools.api_interventions,
        name="api_interventions",
    ),
    path(
        "api/gpa-summary/",
        class_tools.api_gpa_summary,
        name="api_gpa_summary",
    ),
    path(
        "api/students/<int:pk>/generate-comment/",
        views.api_generate_comment,
        name="api_generate_comment",
    ),
    path("api/transcript/<int:pk>/", views.api_transcript, name="api_transcript"),
    path(
        "api/students/<int:pk>/guardian-links/",
        views.api_issue_guardian_link,
        name="api_issue_guardian_link",
    ),
    path(
        "api/guardian-links/<int:link_id>/revoke/",
        views.api_revoke_guardian_link,
        name="api_revoke_guardian_link",
    ),
    path(
        "guardian/<str:token>/",
        views.guardian_report,
        name="guardian_report",
    ),
    path(
        "guardian/<str:token>/assignments/",
        learning_tools.guardian_assignments,
        name="guardian_assignments",
    ),
    path(
        "guardian/<str:token>/report.pdf",
        views.guardian_report_pdf,
        name="guardian_report_pdf",
    ),
    path("students/<int:pk>/", views.student_detail, name="student_detail"),
    path(
        "students/<int:pk>/guardian-links/",
        views.guardian_links,
        name="guardian_links",
    ),
    path(
        "students/<int:pk>/report-data/",
        views.report_data,
        name="report_data",
    ),
    path(
        "students/<int:pk>/transcript/",
        views.transcript_page,
        name="transcript",
    ),
    path(
        "students/<int:pk>/transcript.pdf",
        views.transcript_pdf,
        name="transcript_pdf",
    ),
    path(
        "students/<int:pk>/transcript.csv",
        views.transcript_csv,
        name="transcript_csv",
    ),
    path(
        "students/<int:pk>/generate-comment/",
        views.generate_comment,
        name="generate_comment",
    ),
    path(
        "students/<int:pk>/report/",
        views.report_card_html,
        name="report_card_html",
    ),
    path(
        "students/<int:pk>/report.pdf",
        views.report_card_pdf,
        name="report_card_pdf",
    ),
    path(
        "comments/<int:approval_id>/approve/",
        views.approve_comment,
        name="approve_comment",
    ),
    path(
        "comments/<int:approval_id>/edit/",
        views.edit_comment,
        name="edit_comment",
    ),
    path(
        "comments/<int:approval_id>/reject/",
        views.reject_comment,
        name="reject_comment",
    ),
]
