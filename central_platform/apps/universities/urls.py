from django.urls import path

from . import views

urlpatterns = [
    path("universities/", views.university_list, name="university_list"),
    path("universities/new/", views.university_create, name="university_create"),
    path("universities/<slug:slug>/", views.university_detail, name="university_detail"),
]
