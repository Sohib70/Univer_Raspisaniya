import pytest
from django.test import override_settings

from config import celery_app

from . import helpers


@pytest.fixture(scope="session", autouse=True)
def _field_encryption_key():
    """Tests run with DEBUG=False, where crypto.py (correctly) refuses to invent a key."""
    from cryptography.fernet import Fernet

    with override_settings(FIELD_ENCRYPTION_KEY=Fernet.generate_key().decode()):
        yield


@pytest.fixture(autouse=True)
def _default_language():
    """A request leaves its language active in the thread (the next request sets its own); code that runs outside a request must not inherit it."""
    from django.utils import translation

    translation.deactivate()
    yield
    translation.deactivate()


@pytest.fixture(autouse=True)
def _eager_celery():
    celery_app.conf.task_always_eager = True
    celery_app.conf.task_eager_propagates = True


@pytest.fixture(autouse=True)
def _provisioning_sandbox(settings, tmp_path):
    """Every test provisions into its own temp dir, on a port range that cannot clash with dev instances."""
    settings.INSTANCES_ROOT = tmp_path / "instances"
    settings.INSTANCE_PORT_START = helpers.TEST_PORT_START
    settings.INSTANCE_PORT_END = helpers.TEST_PORT_END
    settings.PLATFORM_PUBLIC_URL = "http://testserver"


@pytest.fixture(scope="session", autouse=True)
def _sweep_leftovers():
    helpers.sweep()  # leftovers from an earlier crashed run
    yield
    helpers.sweep()


@pytest.fixture
def e2e_cleanup():
    """Use in tests that start real instances: guarantees no process / database survives the test."""
    yield
    helpers.sweep()


@pytest.fixture
def platform_admin(db):
    from apps.accounts.models import PlatformAdmin

    return PlatformAdmin.objects.create_user("root", "root@unischedule.uz", "Str0ng-Platform-Pass!")


@pytest.fixture
def admin_client(client, platform_admin):
    client.force_login(platform_admin)
    return client


@pytest.fixture(scope="module")
def module_sandbox(tmp_path_factory):
    with override_settings(INSTANCES_ROOT=tmp_path_factory.mktemp("instances"), INSTANCE_PORT_START=helpers.TEST_PORT_START,
                           INSTANCE_PORT_END=helpers.TEST_PORT_END, PLATFORM_PUBLIC_URL="http://testserver"):
        celery_app.conf.task_always_eager = True
        celery_app.conf.task_eager_propagates = True
        yield
