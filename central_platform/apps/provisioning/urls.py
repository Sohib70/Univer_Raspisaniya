from django.urls import path

from . import views

urlpatterns = [
    path("provisioning/<int:pk>/retry/", views.retry, name="provisioning_retry"),
    path("credentials/<str:token>/", views.credentials, name="credentials"),
]
