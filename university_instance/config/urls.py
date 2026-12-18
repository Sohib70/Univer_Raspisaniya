import importlib

from django.conf import settings
from django.contrib import admin
from django.http import Http404
from django.urls import include, path, re_path
from django.views.i18n import JavaScriptCatalog
from django.views.static import serve

from apps.core import internal as core_internal
from apps.core import views as core_views


def public_media(request, path):
    """Only the university logo is public. Uploaded imports and anything else under MEDIA_ROOT stay private."""
    if not path.startswith("logos/"):
        raise Http404
    return serve(request, path, document_root=settings.MEDIA_ROOT)


# Each app contributes its own urls module; optional ones (added by later phases) are skipped until they exist.
APP_URLS = ["accounts", "faculties", "departments", "buildings", "classrooms", "teachers", "subjects", "groups", "students",
            "curriculum", "academic_years", "audit", "notifications", "workloads", "imports", "scheduling", "optimization", "exports"]


def _include(name):
    try:
        importlib.import_module(f"apps.{name}.urls")
    except ModuleNotFoundError as exc:          # the urls module itself is missing (module not installed yet)
        if exc.name != f"apps.{name}.urls":
            raise
        return None
    return path("", include(f"apps.{name}.urls"))


urlpatterns = [
    path("", core_views.home, name="home"),
    path("health/", core_views.health, name="health"),
    path("internal/stats/", core_internal.internal_stats, name="internal_stats"),
    path("settings/", core_views.settings_page, name="settings_page"),
    path("i18n/setlang/", core_views.choose_language, name="set_language"),
    path("jsi18n/", JavaScriptCatalog.as_view(domain="djangojs", packages=["apps.core"]), name="jsi18n"),
    path("admin/", admin.site.urls),
]
urlpatterns += [p for p in (_include(n) for n in APP_URLS) if p is not None]
if settings.SERVE_MEDIA:
    urlpatterns += [re_path(r"^media/(?P<path>.*)$", public_media)]
