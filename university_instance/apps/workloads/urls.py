from django.urls import path

from . import views

urlpatterns = [
    path("requirements/", views.requirement_list, name="requirement_list"),
    path("requirements/semester/<int:semester_id>/table/", views.requirement_table, name="requirement_table"),
    path("requirements/semester/<int:semester_id>/generate/", views.requirement_generate, name="requirement_generate"),
    path("requirements/semester/<int:semester_id>/bulk/", views.requirement_bulk, name="requirement_bulk"),
    path("requirements/semester/<int:semester_id>/new/", views.requirement_form, name="requirement_new"),
    path("requirements/<int:pk>/edit/", views.requirement_form, name="requirement_edit"),
    path("requirements/<int:pk>/delete/", views.requirement_delete, name="requirement_delete"),
    path("requirements/<int:pk>/assign/", views.requirement_assign, name="requirement_assign"),
    path("requirements/<int:pk>/clear/", views.requirement_clear, name="requirement_clear"),
    path("workloads/report/", views.workload_report, name="workload_report"),
    path("workloads/report/export/", views.workload_export, name="workload_export"),
]
