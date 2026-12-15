from django.urls import path

from . import views

app_name = "workflows"

urlpatterns = [
    path("", views.workflow_list, name="list"),
    path("new/", views.workflow_create, name="create"),
    path("<int:workflow_id>/", views.workflow_detail, name="detail"),
    path("<int:workflow_id>/canvas/", views.workflow_canvas, name="canvas"),
    path("<int:workflow_id>/run/", views.workflow_run, name="run"),
    path("<int:workflow_id>/schedule/", views.workflow_schedule, name="schedule"),
    path("<int:workflow_id>/webhook/", views.workflow_webhook, name="webhook"),
]
