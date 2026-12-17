"""URL routes for the EduAssess Django layer.

Include from a host project, e.g.::

    path("eduassess/", include("eduassess_django.urls"))

All views are staff-only; see ``views.staff_required`` (HTML) and
``views.api_staff_required`` (JSON API, 403 JSON instead of a redirect).
"""
from django.urls import path

from . import views

app_name = "eduassess"

urlpatterns = [
    path("", views.results_list, name="results"),
    path("import/", views.csv_import, name="csv_import"),
    path("broadsheet/", views.broadsheet_page, name="broadsheet"),
    path("analytics/", views.analytics_page, name="analytics"),
    path("broadsheet/bulk-reports.zip", views.bulk_report_zip, name="bulk_report_zip"),
    path("api/results/", views.api_results, name="api_results"),
    path("api/broadsheet/", views.api_broadsheet, name="api_broadsheet"),
    path("api/analytics/", views.api_analytics, name="api_analytics"),
    path("students/<int:pk>/", views.student_detail, name="student_detail"),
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
