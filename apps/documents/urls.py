from django.urls import path

from . import views

app_name = "documents"

urlpatterns = [
    path("", views.document_list, name="list"),
    path("<int:document_id>/delete/", views.document_delete, name="delete"),
    path("<int:document_id>/download/", views.document_download, name="download"),
]
