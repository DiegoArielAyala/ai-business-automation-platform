from django.urls import path

from . import views

app_name = "api"

urlpatterns = [
    # Session-authenticated management UI.
    path("keys/", views.api_keys, name="keys"),
    # Public, API-key authenticated surface.
    path("v1/workflows/", views.workflow_list, name="workflows"),
    path("v1/workflows/<int:workflow_id>/", views.workflow_detail, name="workflow_detail"),
    path("v1/workflows/<int:workflow_id>/runs/", views.run_create, name="run_create"),
    path("v1/runs/<int:run_id>/", views.run_detail, name="run_detail"),
]
