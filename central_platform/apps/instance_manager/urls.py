from django.urls import path

from . import views

urlpatterns = [
    path("universities/<slug:slug>/status/", views.toggle_status, name="toggle_status"),
    path("releases/", views.release_list, name="release_list"),
    path("releases/new/", views.release_create, name="release_create"),
    path("releases/<int:pk>/default/", views.release_default, name="release_default"),
    path("universities/<slug:slug>/versions/", views.version_page, name="version_page"),
    path("universities/<slug:slug>/versions/upgrade/", views.upgrade_start, name="upgrade_start"),
    path("universities/<slug:slug>/versions/<int:pk>/rollback/", views.rollback_start, name="rollback_start"),
]
