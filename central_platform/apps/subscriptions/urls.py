from django.urls import path

from . import views

urlpatterns = [
    path("subscriptions/", views.subscription_list, name="subscription_list"),
    path("universities/<slug:slug>/subscription/", views.subscription_change, name="subscription_change"),
    path("universities/<slug:slug>/subscription/extend/", views.subscription_extend, name="subscription_extend"),
]
