"""
tests/core/test_database_cache.py — Rate-limit counters in the database cache.

SNOW-1790. Production counts requests in a table; the test settings do not,
so these tests make the table themselves.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest
from django.core.cache import caches
from django.core.management import call_command
from django.test import override_settings
from freezegun import freeze_time

from apps.core.database_cache import CountingDatabaseCache

_CACHES = {
    "default": {
        "BACKEND": "apps.core.database_cache.CountingDatabaseCache",
        "LOCATION": "test_counting_cache",
    }
}


@pytest.fixture
def counter(db: None) -> Any:
    """Return the counting cache over a table of its own."""
    with override_settings(CACHES=_CACHES):
        call_command("createcachetable", verbosity=0)
        yield caches["default"]


def test_it_adds_to_a_stored_number(counter: CountingDatabaseCache) -> None:
    """Each call returns the number it wrote."""
    counter.add("hits", 1, 60)
    assert counter.incr("hits") == 2
    assert counter.incr("hits", 3) == 5
    assert counter.get("hits") == 5


def test_a_missing_entry_is_an_error(counter: CountingDatabaseCache) -> None:
    """As every other backend answers, and as ``django_ratelimit`` expects."""
    with pytest.raises(ValueError, match="not found"):
        counter.incr("hits")


def test_a_count_made_meanwhile_is_kept(
    counter: CountingDatabaseCache, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Another request counting between the read and the write is not lost."""
    counter.add("hits", 1, 60)
    read = counter.get
    raced: list[int] = []

    def get_then_lose_the_race(*args: Any, **kwargs: Any) -> Any:
        """Read, then let another request count before the caller writes."""
        value = read(*args, **kwargs)
        if not raced:
            raced.append(1)
            counter._replace(counter.make_key("hits"), value, value + 1)
        return value

    monkeypatch.setattr(counter, "get", get_then_lose_the_race)
    assert counter.incr("hits") == 3


def test_an_hourly_count_lasts_the_hour(counter: CountingDatabaseCache) -> None:
    """Counting does not shorten the entry to the cache's five minutes."""
    with freeze_time("2026-01-15 10:00:00") as clock:
        counter.add("hits", 1, 3600)
        counter.incr("hits")
        clock.tick(datetime.timedelta(minutes=50))
        assert counter.incr("hits") == 3
        clock.tick(datetime.timedelta(minutes=11))
        assert counter.get("hits") is None


def test_production_counts_with_it() -> None:
    """The backend named in production's settings is this one."""
    from config.settings import base

    source = (base.BASE_DIR / "config" / "settings" / "production.py").read_text()
    assert _CACHES["default"]["BACKEND"] in source
