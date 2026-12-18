from django.urls import path

from . import views

urlpatterns = [
    path("import/", views.import_home, name="import_home"),
    path("import/history/", views.import_history, name="import_history"),
    path("import/jobs/<int:pk>/", views.import_job, name="import_job"),
    path("import/jobs/<int:pk>/rows/", views.import_rows, name="import_rows"),
    path("import/jobs/<int:pk>/commit/", views.import_commit, name="import_commit"),
    path("import/jobs/<int:pk>/delete/", views.import_delete, name="import_delete"),
    path("import/jobs/<int:pk>/errors.xlsx", views.import_errors, name="import_errors"),
    path("import/<slug:key>/", views.import_entity, name="import_entity"),
    path("import/<slug:key>/template/", views.import_template, name="import_template"),
    path("import/<slug:key>/upload/", views.import_upload, name="import_upload"),
]
