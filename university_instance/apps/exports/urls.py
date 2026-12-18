from django.urls import path

from . import views

urlpatterns = [
    path("timetable/export/<slug:fmt>/", views.timetable_export, name="timetable_export"),
]
