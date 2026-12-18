from django.contrib.auth import views as auth_views
from django.urls import path

from . import support_views, views
from .crud import USER

urlpatterns = [
    path("login/", views.LoginView.as_view(), name="login"),
    path("logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("account/password/", views.PasswordChangeView.as_view(), name="password_change"),
    path("users/<int:pk>/reset-password/", views.reset_password, name="user_reset_password"),
    path("permissions/", views.permission_matrix, name="permission_matrix"),
    path("support/", support_views.support_manage, name="support_manage"),
    path("support/grant/", support_views.grant_create, name="support_grant_create"),
    path("support/grant/<int:pk>/revoke/", support_views.grant_revoke, name="support_grant_revoke"),
    path("support/enter/", support_views.support_enter, name="support_enter"),
    path("support/end/", support_views.support_end, name="support_end"),
] + USER.urlpatterns()
