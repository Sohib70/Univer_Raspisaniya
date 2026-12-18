from django.urls import path

from . import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("health/check-all/", views.check_all, name="check_all"),
    path("universities/<slug:slug>/health/", views.check_health, name="check_health"),
]
