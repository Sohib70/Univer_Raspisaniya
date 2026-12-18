from django.urls import path

from . import views

urlpatterns = [
    path("universities/<slug:slug>/support/", views.support_page, name="support_page"),
    path("universities/<slug:slug>/support/open/", views.support_open, name="support_open"),
]
