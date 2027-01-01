"""
tests/weather/services/test_forecast_check.py — a station's forecast, read as forecast_check reads it.

SNOW-1794 moved the reading out of the ops MCP server's ``forecast_check``
so ``get_forecast_accuracy`` can share it: where a station's forecast is
read (its weather point, else the nearest grid point), and the live records
for several sources over several days in one query.
"""

from __future__ import annotations

import datetime as dt

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.weather.models import ForecastRecord
from apps.weather.services.forecast_check import (
    equirectangular_km,
    forecast_source,
    nearest_grid_point,
    read_forecasts,
)
from tests.factories import (
    ForecastRecordFactory,
    GridPointFactory,
    LocationFactory,
    SnowStationFactory,
)

DAY = dt.date(2026, 12, 25)


def test_equirectangular_distance_is_about_right() -> None:
    """A tenth of a degree of latitude is about 11 km."""
    assert equirectangular_km(46.0, 7.0, 46.1, 7.0) == pytest.approx(11.1, abs=0.1)


@pytest.mark.django_db
class TestForecastSource:
    """A station reads its weather point, else the nearest grid point."""

    def test_a_linked_station_reads_its_point(self) -> None:
        """The station's weather point is its source, named."""
        point = LocationFactory.create(name="Mont Fort")
        station = SnowStationFactory.create(location=point)
        key, described = forecast_source(station, []) or ((), {})
        assert key == ("location", point.pk)
        assert described == {
            "kind": "location",
            "location_id": point.pk,
            "label": "Mont Fort",
        }

    def test_an_unlinked_station_reads_the_nearest_grid_point(self) -> None:
        """The nearest grid point, with its distance."""
        station = SnowStationFactory.create(latitude=46.08, longitude=7.25)
        far = GridPointFactory.create(latitude=46.5, longitude=7.25)
        near = GridPointFactory.create(latitude=46.09, longitude=7.25)
        assert nearest_grid_point(station, [far, near]) == (
            near,
            pytest.approx(1.11, abs=0.01),
        )
        key, described = forecast_source(station, [far, near]) or ((), {})
        assert key == ("grid_point", near.pk)
        assert described["distance_km"] == pytest.approx(1.1)

    def test_no_point_and_no_grid_is_none(self) -> None:
        """With nothing to read from, there is no source."""
        assert forecast_source(SnowStationFactory.create(), []) is None
        assert nearest_grid_point(SnowStationFactory.create(), []) is None


@pytest.mark.django_db
class TestReadForecasts:
    """Live records for several sources, days and leads, in one query."""

    def test_reads_several_days_and_sources_at_once(self) -> None:
        """Each record lands under its source, day and lead."""
        point = LocationFactory.create()
        grid = GridPointFactory.create()
        for lead, cm in ((1, 10.0), (3, 20.0)):
            ForecastRecordFactory.create(
                location=point,
                forecast_on=DAY - dt.timedelta(days=lead),
                observed_on=DAY,
                snowfall_cm=cm,
            )
        ForecastRecordFactory.create(
            location=None,
            grid_point=grid,
            forecast_on=DAY,
            observed_on=DAY + dt.timedelta(days=1),
            snowfall_cm=None,
        )
        with CaptureQueriesContext(connection) as queries:
            forecasts = read_forecasts(
                [DAY, DAY + dt.timedelta(days=1)],
                [("location", point.pk), ("grid_point", grid.pk)],
            )
        assert len(queries) == 1
        assert forecasts == {
            ("location", point.pk, DAY, 1): 10.0,
            ("location", point.pk, DAY, 3): 20.0,
            ("grid_point", grid.pk, DAY + dt.timedelta(days=1), 1): None,
        }

    def test_backfill_and_other_leads_are_left_out(self) -> None:
        """A backfilled record is never the forecast; a lead not asked for is absent."""
        point = LocationFactory.create()
        ForecastRecordFactory.create(
            location=point,
            forecast_on=DAY - dt.timedelta(days=2),
            observed_on=DAY,
            source=ForecastRecord.Source.BACKFILL,
        )
        ForecastRecordFactory.create(
            location=point, forecast_on=DAY - dt.timedelta(days=4), observed_on=DAY
        )
        assert read_forecasts([DAY], [("location", point.pk)], leads=(1, 2, 3)) == {}

    def test_nothing_asked_reads_nothing(self) -> None:
        """No days or no sources make no query."""
        with CaptureQueriesContext(connection) as queries:
            assert read_forecasts([], [("location", 1)]) == {}
            assert read_forecasts([DAY], []) == {}
        assert len(queries) == 0
