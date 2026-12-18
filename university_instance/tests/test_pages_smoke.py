"""Every page that needs no parameters opens without a server error, for the administrator, in all three languages.

Regression guard: the lesson-requirement and teaching-load screens once shipped without their templates and every click on them
was an HTTP 500. A page that cannot be rendered must fail the suite, not the customer.
"""
import re

import pytest
from django.test import Client
from django.urls import get_resolver

pytestmark = pytest.mark.django_db
SKIP = re.compile(r"^(admin/|logout/|i18n/|support/enter|support/end|health/|internal/|jsi18n/)")


def parameterless_routes():
    def walk(patterns, prefix=""):
        for p in patterns:
            if hasattr(p, "url_patterns"):
                yield from walk(p.url_patterns, prefix + str(p.pattern))
            elif "<" not in prefix + str(p.pattern) and p.name:
                yield prefix + str(p.pattern), p.name
    return sorted(set(walk(get_resolver().url_patterns)))


ROUTES = [(path, name) for path, name in parameterless_routes() if not SKIP.match(path) and "export" not in path and "rebuild" not in path
          and "generate" not in path and "start" not in path and "read-all" not in path and "grant" not in path]


def test_the_route_list_is_not_empty():
    assert len(ROUTES) > 60


@pytest.mark.parametrize("language", ["en", "uz", "ru"])
def test_every_parameterless_page_opens_for_the_administrator(world, admin_user, language):
    admin_user.language = language
    admin_user.save()
    c = Client(raise_request_exception=False)
    c.force_login(admin_user)
    broken = []
    for path, name in ROUTES:
        r = c.get("/" + path)
        if r.status_code >= 500:
            broken.append((name, r.status_code))
    assert broken == []


def test_every_template_a_view_or_include_names_exists():
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    roots = [root / "templates", *root.glob("apps/*/templates")]
    refs = {}
    for f in [*root.glob("apps/**/*.py"), *root.glob("config/*.py")]:
        for m in re.finditer(r"""["']([A-Za-z0-9_/\-]+/[A-Za-z0-9_/\-\.]+\.(?:html|txt))["']""", f.read_text(encoding="utf-8")):
            refs.setdefault(m.group(1), f.name)
    for f in (root / "templates").glob("**/*.html"):
        for m in re.finditer(r"""{%\s*(?:include|extends)\s+["']([^"']+)["']""", f.read_text(encoding="utf-8")):
            refs.setdefault(m.group(1), f.name)
    missing = {name: where for name, where in refs.items() if not any((r / name).exists() for r in roots)}
    assert missing == {}
