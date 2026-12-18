from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView
from django.views.i18n import set_language

urlpatterns = [
    # The admin's own login form would let anybody guess passwords without the lockout of our login view: send it there instead.
    path("django-admin/login/", RedirectView.as_view(pattern_name="login", query_string=True)),
    path("django-admin/", admin.site.urls),
    path("i18n/setlang/", set_language, name="set_language"),
    path("", include("apps.accounts.urls")),
    path("", include("apps.universities.urls")),
    path("", include("apps.provisioning.urls")),
    path("", include("apps.instance_manager.urls")),
    path("", include("apps.monitoring.urls")),
    path("", include("apps.subscriptions.urls")),
    path("", include("apps.backups.urls")),
    path("", include("apps.support.urls")),
    path("", include("apps.audit.urls")),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
