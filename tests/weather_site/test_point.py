"""
tests/weather_site/test_point.py — one weather-map dot's weather (SNOW-1709).

``services/point.py``: a covered point's series aligned to its own hours,
its elevation and rounded location; a point whose row is another run's
keeps its location and elevation with no series; a series the row lacks
is null; an hour that is not a time is dropped with its values; unknown
coordinates are None.
"""

from __future__ import annotations

import datetime as dt

import pytest

from apps.weather_site.services.point import point_payload
from tests.factories import GridHourlyFactory, GridPointFactory

RUN = dt.date(2026, 12, 10)


def _hours(count: int = 3) -> dict[str, list]:
    """Return ``count`` hours of the series the sheet reads, from the run."""
    start = dt.datetime.combine(RUN, dt.time(0), tzinfo=dt.UTC)
    return {
        "time": [(start + dt.timedelta(hours=n)).isoformat() for n in range(count)],
        "temperature_2m": [-6.0 - n for n in range(count)],
        "freezing_level_height": [1450.0 + 10 * n for n in range(count)],
        "wind_speed_700hpa": [35.0] * count,
        "wind_direction_700hpa": [315.0] * count,
        "snowfall": [0.5] * count,
    }


@pytest.mark.django_db
class TestPointPayload:
    """``point_payload``: the run's hours for one grid point."""

    def test_a_covered_point(self) -> None:
        """Every series aligned to the row's hours, with the place."""
        point = GridPointFactory.create(
            longitude=7.5212, latitude=46.1534, elevation_m=2140.0
        )
        GridHourlyFactory.create(grid_point=point, forecast_on=RUN, hours=_hours())
        payload = point_payload(RUN, 7.5212, 46.1534)
        assert payload == {
            "lon": 7.5212,
            "lat": 46.1534,
            "elevation_m": 2140.0,
            "times": [
                "2026-12-10T00:00:00+00:00",
                "2026-12-10T01:00:00+00:00",
                "2026-12-10T02:00:00+00:00",
            ],
            "temperature_c": [-6.0, -7.0, -8.0],
            "freezing_level_m": [1450.0, 1460.0, 1470.0],
            "wind_kmh": [35.0, 35.0, 35.0],
            "wind_from_deg": [315.0, 315.0, 315.0],
        }

    def test_found_by_its_rounded_coordinates(self) -> None:
        """A longer coordinate finds the point the dot rounds it to."""
        GridPointFactory.create(longitude=7.5212, latitude=46.1534)
        payload = point_payload(RUN, 7.52120001, 46.15339999)
        assert payload is not None
        assert [payload["lon"], payload["lat"]] == [7.5212, 46.1534]

    def test_another_runs_row(self) -> None:
        """Location and elevation, no hours and no series."""
        point = GridPointFactory.create(
            longitude=7.6, latitude=46.2, elevation_m=2300.0
        )
        GridHourlyFactory.create(
            grid_point=point, forecast_on=RUN - dt.timedelta(days=1), hours=_hours()
        )
        payload = point_payload(RUN, 7.6, 46.2)
        assert payload == {
            "lon": 7.6,
            "lat": 46.2,
            "elevation_m": 2300.0,
            "times": [],
            "temperature_c": None,
            "freezing_level_m": None,
            "wind_kmh": None,
            "wind_from_deg": None,
        }

    def test_no_row_at_all(self) -> None:
        """A point with no hours still has its place."""
        GridPointFactory.create(longitude=7.7, latitude=46.3, elevation_m=2000.0)
        payload = point_payload(RUN, 7.7, 46.3)
        assert payload is not None
        assert payload["elevation_m"] == 2000.0
        assert payload["times"] == []
        assert payload["wind_kmh"] is None

    def test_a_missing_series_is_null(self) -> None:
        """Staging before temperature_2m was sent: no temperature."""
        point = GridPointFactory.create(longitude=7.8, latitude=46.4)
        hours = _hours()
        del hours["temperature_2m"]
        hours["wind_speed_700hpa"] = [35.0, None, "calm"]
        GridHourlyFactory.create(grid_point=point, forecast_on=RUN, hours=hours)
        payload = point_payload(RUN, 7.8, 46.4)
        assert payload is not None
        assert payload["temperature_c"] is None
        assert payload["wind_kmh"] == [35.0, None, None]
        assert payload["freezing_level_m"] == [1450.0, 1460.0, 1470.0]

    def test_an_hour_that_is_not_a_time_is_dropped(self) -> None:
        """Its values go with it, so the series stay aligned."""
        point = GridPointFactory.create(longitude=7.9, latitude=46.5)
        hours = _hours()
        hours["time"][1] = "soon"
        hours["time"][2] = "2026-12-10T02:00:00"
        GridHourlyFactory.create(grid_point=point, forecast_on=RUN, hours=hours)
        payload = point_payload(RUN, 7.9, 46.5)
        assert payload is not None
        assert payload["times"] == [
            "2026-12-10T00:00:00+00:00",
            "2026-12-10T02:00:00+00:00",
        ]
        assert payload["temperature_c"] == [-6.0, -8.0]

    def test_unknown_coordinates(self) -> None:
        """No point there: None."""
        GridPointFactory.create(longitude=7.5, latitude=46.1)
        assert point_payload(RUN, 7.5001, 46.1) is None
