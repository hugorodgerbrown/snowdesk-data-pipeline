"""
tests/weather/services/test_forecast_history_tasks.py — the forecast history task (SNOW-1646).

``backfill_forecast_history_task`` asks the Previous Runs host once for its
owner's window and writes ``source=BACKFILL`` records in one transaction;
a unit already done or an owner gone makes no call; a 429 opens the
Open-Meteo breaker so the next task returns without asking; a failed write
leaves nothing behind.
"""

from __future__ import annotations

import datetime
from typing import Any
from unittest import mock

import pytest
import requests

from apps.core.command_tasks import backing_off, is_outside
from apps.locations.models import Location
from apps.locations.services.elevation import OPEN_METEO
from apps.weather.models import ForecastRecord
from apps.weather.services.forecast_history_backfill import GRID, LOCATION
from apps.weather.services.forecast_history_tasks import (
    backfill_forecast_history_task,
)
from apps.weather.services.station_tasks import OpenMeteoThrottled
from tests.factories import (
    ForecastRecordFactory,
    GridPointFactory,
    LocationFactory,
    ResortLocationFactory,
)

GET = "apps.ingest.sources.open_meteo.requests.get"
START = "2025-01-10"
END = "2025-01-11"
PREVIOUS = "https://previous.example/v1"


def _payload() -> dict[str, Any]:
    """Return two days of hours: lead 0's plain set and lead 1's surface set."""
    times = [f"2025-01-{d}T{h:02d}:00" for d in (10, 11) for h in range(24)]
    count = len(times)
    return {
        "hourly": {
            "time": times,
            "snowfall": [0.5] * count,
            "temperature_2m": [-4.0] * count,
            "freezing_level_height": [1600.0] * count,
            "wind_speed_700hPa": [55.0] * count,
            "wind_direction_700hPa": [250.0] * count,
            "snowfall_previous_day1": [0.25] * count,
            "temperature_2m_previous_day1": [-5.0] * count,
        }
    }


def _response(payload: dict[str, Any]) -> mock.Mock:
    """Return a mock response yielding ``payload``."""
    response = mock.Mock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _active_location(**kwargs: Any) -> Location:
    """Return a location ``Location.objects.active()`` reaches."""
    location = LocationFactory.create(**kwargs)
    ResortLocationFactory.create(location=location)
    return location


def test_it_is_registered_as_calling_out() -> None:
    """enqueue_each refuses it unpaced."""
    assert is_outside(backfill_forecast_history_task)


@pytest.fixture(autouse=True)
def _previous_runs_host(settings: Any) -> None:
    """Point the Previous Runs host at a test double."""
    settings.OPEN_METEO_PREVIOUS_RUNS_BASE_URL = PREVIOUS


@pytest.mark.django_db
class TestBackfillForecastHistoryTask:
    """One owner's window, written together."""

    def test_writes_a_grid_points_window_in_utc(self) -> None:
        """Two days at leads 0 and 1: four records, the upper wind at lead 0."""
        point = GridPointFactory.create()
        with mock.patch(GET, return_value=_response(_payload())) as get:
            assert backfill_forecast_history_task.call(GRID, point.pk, START, END) == 4
        assert get.call_args.args[0] == f"{PREVIOUS}/forecast"
        params = get.call_args.kwargs["params"]
        assert params["timezone"] == "UTC"
        assert "elevation" not in params
        records = ForecastRecord.objects.filter(grid_point=point)
        assert {r.source for r in records} == {ForecastRecord.Source.BACKFILL}
        lead_one = records.get(observed_on=datetime.date(2025, 1, 11), lead_days=1)
        assert lead_one.forecast_on == datetime.date(2025, 1, 10)
        assert lead_one.snowfall_cm == 6.0
        assert lead_one.wind_speed_700_kmh is None
        assert (
            records.get(
                observed_on=lead_one.observed_on, lead_days=0
            ).wind_speed_700_kmh
            == 55.0
        )

    def test_a_location_asks_in_its_own_zone_at_its_height(self) -> None:
        """A location sends timezone=auto and its elevation."""
        location = _active_location(elevation_m=2100.0)
        with mock.patch(GET, return_value=_response(_payload())) as get:
            backfill_forecast_history_task.call(LOCATION, location.pk, START, END)
        params = get.call_args.kwargs["params"]
        assert params["timezone"] == "auto"
        assert params["elevation"] == "2100.0"
        assert ForecastRecord.objects.filter(location=location).count() == 4

    def test_a_unit_already_done_makes_no_call(self) -> None:
        """Lead-0 records on both ends: the task returns 0 and asks nothing."""
        point = GridPointFactory.create()
        for day in (datetime.date(2025, 1, 10), datetime.date(2025, 1, 11)):
            ForecastRecordFactory.create(
                location=None,
                grid_point=point,
                forecast_on=day,
                observed_on=day,
                source=ForecastRecord.Source.BACKFILL,
            )
        with mock.patch(GET) as get:
            assert backfill_forecast_history_task.call(GRID, point.pk, START, END) == 0
        get.assert_not_called()

    def test_an_owner_gone_or_no_longer_fetched_asks_nothing(self) -> None:
        """A deleted grid point or an inactive location: no call."""
        point = GridPointFactory.create()
        pk = point.pk
        point.delete()
        bare = LocationFactory.create()
        with mock.patch(GET) as get:
            assert backfill_forecast_history_task.call(GRID, pk, START, END) is None
            assert (
                backfill_forecast_history_task.call(LOCATION, bare.pk, START, END)
                is None
            )
        get.assert_not_called()

    def test_a_429_opens_the_breaker_and_the_next_task_asks_nothing(self) -> None:
        """The task fails, writes nothing; the next returns without asking."""
        point = GridPointFactory.create()
        other = GridPointFactory.create()
        refused = requests.HTTPError("429", response=mock.Mock(status_code=429))
        with mock.patch(GET, side_effect=refused) as get:
            with pytest.raises(OpenMeteoThrottled, match="throttled"):
                backfill_forecast_history_task.call(GRID, point.pk, START, END)
            assert (
                backfill_forecast_history_task.call(GRID, other.pk, START, END) is None
            )
        assert get.call_count == 1
        assert backing_off(OPEN_METEO)
        assert not ForecastRecord.objects.exists()

    @pytest.mark.parametrize("status", [401, 403])
    def test_a_key_refusal_opens_the_breaker(self, status: int) -> None:
        """A refused key fails every unit alike: one try, then the rest wait."""
        point = GridPointFactory.create()
        other = GridPointFactory.create()
        refused = requests.HTTPError(
            str(status), response=mock.Mock(status_code=status)
        )
        with mock.patch(GET, side_effect=refused) as get:
            with pytest.raises(OpenMeteoThrottled, match="refused"):
                backfill_forecast_history_task.call(GRID, point.pk, START, END)
            assert (
                backfill_forecast_history_task.call(GRID, other.pk, START, END) is None
            )
        assert get.call_count == 1
        assert backing_off(OPEN_METEO)

    def test_an_outage_opens_the_breaker(self) -> None:
        """A timeout is Open-Meteo's, not the unit's."""
        point = GridPointFactory.create()
        with (
            mock.patch(GET, side_effect=requests.Timeout("slow")),
            pytest.raises(OpenMeteoThrottled, match="unavailable"),
        ):
            backfill_forecast_history_task.call(GRID, point.pk, START, END)
        assert backing_off(OPEN_METEO)

    def test_a_bad_request_fails_the_unit_alone(self) -> None:
        """A 4xx raises as it is and leaves the breaker shut."""
        point = GridPointFactory.create()
        refused = requests.HTTPError("400", response=mock.Mock(status_code=400))
        with mock.patch(GET, side_effect=refused), pytest.raises(requests.HTTPError):
            backfill_forecast_history_task.call(GRID, point.pk, START, END)
        assert not backing_off(OPEN_METEO)

    def test_a_failed_write_leaves_nothing_behind(self) -> None:
        """The records go in one transaction: a failure keeps none."""
        point = GridPointFactory.create()
        real = ForecastRecord.objects.bulk_create

        def _write_then_fail(*args: Any, **kwargs: Any) -> Any:
            """Insert the records, then fail."""
            real(*args, **kwargs)
            raise RuntimeError("boom")

        with (
            mock.patch(GET, return_value=_response(_payload())),
            mock.patch.object(
                ForecastRecord.objects, "bulk_create", side_effect=_write_then_fail
            ),
            pytest.raises(RuntimeError),
        ):
            backfill_forecast_history_task.call(GRID, point.pk, START, END)
        assert not ForecastRecord.objects.exists()

    def test_a_unit_waits_for_its_slot(self) -> None:
        """The task takes its turn on the shared Open-Meteo slot."""
        point = GridPointFactory.create()
        with (
            mock.patch(
                "apps.weather.services.forecast_history_tasks.wait_for_slot"
            ) as wait,
            mock.patch(GET, return_value=_response(_payload())),
        ):
            backfill_forecast_history_task.call(GRID, point.pk, START, END, 5.0)
        wait.assert_called_once_with(OPEN_METEO, 5.0)
