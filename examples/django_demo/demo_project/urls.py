"""Demo URLconf: EduAssess staff pages/API, admin, and auth pages."""
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    path("", RedirectView.as_view(url="/eduassess/", permanent=False)),
    path("eduassess/", include("eduassess_django.urls")),
    path("admin/", admin.site.urls),
    path("accounts/", include("django.contrib.auth.urls")),
]
