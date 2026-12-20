"""
tests/weather_site/management/commands/test_warm_weather_caches.py — SNOW-1711.

``warm_weather_caches`` fills the weather page's story and its hours, wind
and air bodies for the latest complete run: read-only it builds nothing and
counts what it would build; with ``--commit`` it builds them, and the next
run finds them cached. A JSON cache for a run without hours is skipped, and
with no complete run there is nothing to do.
"""

from __future__ import annotations

import datetime as dt
from io import StringIO

import pytest
from django.core.cache import cache
from django.core.management import call_command

from apps.core.models import CommandRun
from apps.weather.models import GridPoint
from apps.weather_site.services import air, hours, wind
from apps.weather_site.services.json_body import body_key
from apps.weather_site.services.story import story_cache_key
from tests.factories import GridHourlyFactory
from tests.weather_site.conftest import RUN, BuildRun


def _run(*args: str) -> tuple[str, dict[str, int]]:
    """Run the command; return its output and its run's tallies."""
    out = StringIO()
    call_command("warm_weather_caches", *args, stdout=out)
    run = CommandRun.objects.filter(command="warm_weather_caches").order_by("-id")[0]
    return out.getvalue(), run.counts


def _hours_for_every_point() -> None:
    """Give every grid point a week of the run's hours."""
    start = dt.datetime.combine(RUN, dt.time(0), tzinfo=dt.UTC)
    times = [(start + dt.timedelta(hours=n)).isoformat() for n in range(7 * 24)]
    for point in GridPoint.objects.all():
        GridHourlyFactory.create(
            grid_point=point,
            forecast_on=RUN,
            hours={
                "time": times,
                "snowfall": [0.5] * len(times),
                "temperature_850hpa": [-4.0] * len(times),
                "wind_speed_700hpa": [30.0] * len(times),
                "wind_direction_700hpa": [270.0] * len(times),
            },
        )


@pytest.fixture
def run_with_hours(build_run: BuildRun) -> None:
    """A complete run whose points all hold its hours."""
    build_run({0: [2.0, 4.0], 1: [10.0, 20.0], 2: [0.0, 1.0]})
    _hours_for_every_point()


@pytest.mark.django_db
class TestWarmWeatherCaches:
    """Read-only counts, --commit builds, a warm cache is left alone."""

    def test_read_only_builds_nothing(self, run_with_hours: None) -> None:
        """Without --commit every cache is counted to build, and none is."""
        out, counts = _run()
        assert "[READ-ONLY]" in out
        assert counts == {"cached": 0, "to_build": 4, "built": 0, "skipped": 0}
        assert cache.get(story_cache_key(RUN)) is None
        key = hours.cache_key(RUN)
        assert key is not None
        assert cache.get(body_key(key)) is None

    def test_commit_builds_each_cache_once(self, run_with_hours: None) -> None:
        """--commit fills the story and the three bodies; a rerun finds them."""
        out, counts = _run("--commit")
        assert counts == {"cached": 0, "to_build": 0, "built": 4, "skipped": 0}
        assert "hours  built" in out
        assert cache.get(story_cache_key(RUN)) is not None
        for module in (hours, wind, air):
            key = module.cache_key(RUN)
            assert key is not None
            assert cache.get(body_key(key)) is not None
        _out, again = _run("--commit")
        assert again == {"cached": 4, "to_build": 0, "built": 0, "skipped": 0}

    def test_a_run_without_hours_skips_the_json(self, build_run: BuildRun) -> None:
        """No hours: the story is built, the three JSON caches are skipped."""
        build_run({0: [2.0, 4.0], 1: [10.0, 20.0]})
        _out, counts = _run("--commit")
        assert counts == {"cached": 0, "to_build": 0, "built": 1, "skipped": 3}

    def test_no_complete_run_is_nothing_to_do(self) -> None:
        """An empty grid warms nothing, and says so."""
        out, counts = _run("--commit")
        assert "No complete run" in out
        assert counts == {"cached": 0, "to_build": 0, "built": 0, "skipped": 0}
