"""
tests/scheduler_child_settings.py — Settings for a scheduled child in a test.

``tests/test_schedule.py`` runs one real command through
``schedule.run_command_in_child`` (SNOW-1565). The test database is in
memory, which a child process cannot open, so the test copies it to a file
and points the child here, at that file, through ``SNOWDESK_TEST_CHILD_DB``.
Nothing else imports this module.
"""

from __future__ import annotations

import os

from config.settings.development import *  # noqa: F403 — an overlay of the test settings, like config/settings/*.py

DATABASES["default"]["NAME"] = os.environ["SNOWDESK_TEST_CHILD_DB"]  # noqa: F405 — from the star import above
