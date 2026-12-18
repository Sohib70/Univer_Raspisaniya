from django.urls import path

from .crud import TEACHER, availability_view

urlpatterns = TEACHER.urlpatterns() + [
    path("teachers/<int:pk>/availability/", availability_view, name="teacher_availability"),
]
