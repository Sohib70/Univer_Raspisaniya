from django.urls import path

from . import views

urlpatterns = [
    path("generator/", views.generator_home, name="generator"),
    path("generator/preflight/", views.generator_preflight, name="generator_preflight"),
    path("generator/start/", views.generator_start, name="generator_start"),
    path("generator/runs/", views.run_list, name="run_list"),
    path("generator/runs/<int:pk>/", views.run_detail, name="run_detail"),
    path("generator/runs/<int:pk>/status/", views.run_status, name="generator_status"),
    path("generator/runs/<int:pk>/cancel/", views.run_cancel, name="generator_cancel"),
]
