"""Settings used by pytest. Supplies test defaults BEFORE the real settings are imported, so ``pytest`` works without a .env.

Override ``DB_NAME`` to run several test sessions in parallel: Django derives the throw-away database
``test_<DB_NAME>`` from it (the instance never touches a production database in tests).
"""
import os

os.environ.setdefault("DJANGO_TESTING", "1")
os.environ.setdefault("DB_NAME", "uni_dev")
os.environ.setdefault("DB_USER", os.environ.get("TEST_DB_USER", "unischedule"))
os.environ.setdefault("DB_PASSWORD", os.environ.get("TEST_DB_PASSWORD", "devpass"))
os.environ.setdefault("DB_HOST", "127.0.0.1")

from config.settings import *  # noqa: E402,F401,F403
