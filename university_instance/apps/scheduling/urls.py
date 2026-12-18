from django.urls import path

from . import edit_views, version_views, views

urlpatterns = [
    path("timetable/", views.timetable, name="timetable"),
    path("versions/", version_views.version_list, name="version_list"),
    path("versions/<int:pk>/", version_views.version_detail, name="version_detail"),
    path("versions/<int:pk>/compare/", version_views.version_compare, name="version_compare"),
    path("versions/<int:pk>/validate/", version_views.version_validate, name="version_validate"),
    path("versions/<int:pk>/approve/", version_views.version_approve, name="version_approve"),
    path("versions/<int:pk>/revoke/", version_views.version_revoke, name="version_revoke"),
    path("versions/<int:pk>/publish/", version_views.version_publish, name="version_publish"),
    path("versions/<int:pk>/archive/", version_views.version_archive, name="version_archive"),
    path("versions/<int:pk>/clone/", version_views.version_clone, name="version_clone"),
    path("versions/<int:pk>/sessions/add/", edit_views.session_add, name="session_add"),
    path("versions/<int:pk>/sessions/<int:sid>/form/", edit_views.session_form, name="session_form"),
    path("versions/<int:pk>/sessions/<int:sid>/edit/", edit_views.session_edit, name="session_edit"),
    path("versions/<int:pk>/sessions/<int:sid>/delete/", edit_views.session_delete, name="session_delete"),
]
