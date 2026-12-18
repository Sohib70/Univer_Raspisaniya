from django.urls import path

from .crud import CLASSROOM, ROOMTYPE, availability_view

urlpatterns = ROOMTYPE.urlpatterns() + CLASSROOM.urlpatterns() + [
    path("classrooms/<int:pk>/availability/", availability_view, name="classroom_availability"),
]
