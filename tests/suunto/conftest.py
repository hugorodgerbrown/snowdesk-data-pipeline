"""
tests/suunto/conftest.py — fixtures shared by the Suunto tests (SNOW-1652).

``_unpaced_suunto`` sets the workout import's pace to nothing and closes
the Suunto breaker, so a test that imports two workouts never sleeps for
the shared slot and never inherits another test's back-off.

``_empty_cache`` starts each test with nothing cached (SNOW-1717): a
workout's drawing is keyed by the reader's pk, which a rolled-back test
hands to the next one's reader.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from django.core.cache import cache

from apps.core.command_tasks import clear_back_off
from apps.suunto import workout_import
from apps.suunto.management.commands import import_suunto_workouts


@pytest.fixture(autouse=True)
def _empty_cache() -> None:
    """Forget every cached drawing and rate-limit count."""
    cache.clear()


@pytest.fixture(autouse=True)
def _unpaced_suunto(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Import without pacing, with the breaker closed."""
    monkeypatch.setattr(workout_import, "SUUNTO_PACE_S", 0.0)
    monkeypatch.setattr(import_suunto_workouts, "SUUNTO_PACE_S", 0.0)
    clear_back_off(workout_import.SUUNTO)
    yield
    clear_back_off(workout_import.SUUNTO)
