from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("", include("apps.core.urls")),
    path("accounts/", include("apps.accounts.urls")),
    path("api/", include("apps.api.urls")),
    path("documents/", include("apps.documents.urls")),
    path("workflows/", include("apps.workflows.urls")),
    path("executions/", include("apps.executions.urls")),
]
