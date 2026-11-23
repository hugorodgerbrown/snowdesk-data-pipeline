"""
tests/config/test_staging_settings.py — what config/settings/staging.py pins.

Staging's cookies are covered in test_cookie_settings.py; this covers the
GPX Explorer at /gpx/, which staging turns on because it has no explorer
host, and production leaves off.
"""

from __future__ import annotations

import pytest

from tests.config.test_cookie_settings import _load, env  # noqa: F401 — env is a fixture


def test_staging_serves_the_explorer_at_gpx(env: pytest.MonkeyPatch) -> None:  # noqa: F811 — the imported fixture
    """Staging turns EXPLORER_AT_PATH on."""
    module = _load("config.settings.staging", env)

    assert module.EXPLORER_AT_PATH is True


def test_production_leaves_it_off(env: pytest.MonkeyPatch) -> None:  # noqa: F811 — the imported fixture
    """Production serves the explorer on its host only."""
    module = _load("config.settings.production", env)

    assert module.EXPLORER_AT_PATH is False
