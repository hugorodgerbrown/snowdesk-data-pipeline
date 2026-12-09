"""
tests/weather/services/test_forecast_record.py — the slim record of each run (SNOW-1640).

Each scalar derives from a Weather row, with the null rules the scope
states; a second fetch the same day refines rather than adds; a fetch the
next day adds a lead and keeps the last; the prune is global and by run
date; a resort is counted at its Mid, else the resort itself (Base, else
its pin), never its Top.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from apps.locations.models import ResortLocation
from apps.weather.models import ForecastRecord
from apps.weather.services.forecast_record import (
    prune_forecast_records,
    record_forecast,
    resort_count_points,
    summarise_day,
)
from tests.factories import (
    ForecastRecordFactory,
    LocationFactory,
    ResortFactory,
    ResortLocationFactory,
    WeatherFactory,
)

DAY = datetime.date(2026, 12, 9)


def hours(**columns: list[Any]) -> list[dict[str, Any]]:
    """Return hourly entries built from equal-length columns."""
    count = len(next(iter(columns.values())))
    return [
        {
            "time": f"2026-12-09T{n:02d}:00+01:00",
            **{k: v[n] for k, v in columns.items()},
        }
        for n in range(count)
    ]


class Row:
    """A stand-in for a Weather row: the fields summarise_day reads."""

    def __init__(self, hourly: Any = None, **fields: Any) -> None:
        """Hold the fields, defaulting each daily scalar to None."""
        self.hourly = hourly
        self.snowfall_sum = fields.get("snowfall_sum")
        self.temperature_2m_min = fields.get("temperature_2m_min")
        self.wind_gusts_10m_max = fields.get("wind_gusts_10m_max")


class TestSummariseDay:
    """The pure derivation."""

    def test_daily_fields_carry_across(self) -> None:
        """Snow, minimum temperature and the strongest gust come from the day."""
        summary = summarise_day(
            Row(snowfall_sum=31.0, temperature_2m_min=-7.5, wind_gusts_10m_max=62.0)  # type: ignore[arg-type]
        )
        assert summary.snowfall_cm == 31.0
        assert summary.temperature_min_c == -7.5
        assert summary.gust_max_kmh == 62.0

    def test_vector_mean_of_350_and_10_is_north(self) -> None:
        """Directions either side of north average to north, not south."""
        row = Row(hours(wind_direction_10m=[350.0, 10.0], wind_speed_10m=[10.0, 10.0]))
        direction = summarise_day(row).wind_direction_deg  # type: ignore[arg-type]
        assert direction is not None
        assert min(direction, 360 - direction) < 0.5

    def test_vector_mean_is_weighted_by_speed(self) -> None:
        """A strong west wind outweighs a light south one."""
        row = Row(hours(wind_direction_10m=[270.0, 180.0], wind_speed_10m=[30.0, 1.0]))
        direction = summarise_day(row).wind_direction_deg  # type: ignore[arg-type]
        assert direction is not None
        assert 265 < direction < 270

    def test_rain_is_precipitation_less_the_snows_water(self) -> None:
        """An hour of 7 cm snow from 10 mm leaves none; a wet hour is all rain."""
        row = Row(hours(precipitation=[10.0, 4.0, 5.0], snowfall=[7.0, 0.0, 1.4]))
        # 10 − 7/0.7 = 0; 4 − 0 = 4; 5 − 1.4/0.7 = 3.
        assert summarise_day(row).rain_mm == 7.0  # type: ignore[arg-type]

    def test_an_hour_without_a_snow_figure_is_all_rain(self) -> None:
        """Precipitation with no snowfall figure counts as rain."""
        row = Row(hours(precipitation=[2.0], snowfall=[None]))
        assert summarise_day(row).rain_mm == 2.0  # type: ignore[arg-type]

    def test_freezing_level_is_the_days_lowest(self) -> None:
        """The lowest hourly freezing level, skipping missing hours."""
        row = Row(hours(freezing_level_height=[1900.0, None, 1340.0]))
        assert summarise_day(row).freezing_level_min_m == 1340.0  # type: ignore[arg-type]

    def test_null_hourly_gives_null_hourly_scalars(self) -> None:
        """No hourly block: rain, freezing level and wind are unknown."""
        summary = summarise_day(Row(None))  # type: ignore[arg-type]
        assert summary.rain_mm is None
        assert summary.freezing_level_min_m is None
        assert summary.wind_direction_deg is None
        assert summary.snowfall_cm is None
        assert summary.temperature_min_c is None
        assert summary.gust_max_kmh is None

    def test_hours_without_the_inputs_give_null(self) -> None:
        """No precipitation figure, no freezing level, no usable wind."""
        row = Row(
            hours(
                precipitation=[None, None],
                freezing_level_height=[None, None],
                wind_direction_10m=[None, 90.0],
                wind_speed_10m=[10.0, 0.0],
            )
        )
        summary = summarise_day(row)  # type: ignore[arg-type]
        assert summary.rain_mm is None
        assert summary.freezing_level_min_m is None
        assert summary.wind_direction_deg is None

    def test_winds_that_cancel_have_no_direction(self) -> None:
        """Equal and opposite winds sum to nothing."""
        row = Row(hours(wind_direction_10m=[90.0, 270.0], wind_speed_10m=[10.0, 10.0]))
        assert summarise_day(row).wind_direction_deg is None  # type: ignore[arg-type]


@pytest.mark.django_db
class TestRecordForecast:
    """Writing and refining records."""

    def test_one_record_per_applied_day_with_its_lead(self) -> None:
        """A record per day, its lead the gap from the run."""
        location = LocationFactory.create()
        rows = [
            WeatherFactory.create(
                location=location,
                observed_on=DAY + datetime.timedelta(days=n),
                forecast_on=DAY,
                snowfall_sum=float(n),
            )
            for n in range(3)
        ]
        record_forecast(location, rows)
        records = ForecastRecord.objects.order_by("observed_on")
        assert [(r.lead_days, r.snowfall_cm) for r in records] == [
            (0, 0.0),
            (1, 1.0),
            (2, 2.0),
        ]

    def test_a_second_fetch_the_same_day_refines(self) -> None:
        """Four fetches a day leave one record per day ahead."""
        location = LocationFactory.create()
        row = WeatherFactory.create(
            location=location, observed_on=DAY, forecast_on=DAY, snowfall_sum=5.0
        )
        record_forecast(location, [row])
        row.snowfall_sum = 12.0
        record_forecast(location, [row])
        assert ForecastRecord.objects.get().snowfall_cm == 12.0

    def test_the_next_days_run_adds_a_lead_and_keeps_the_last(self) -> None:
        """Yesterday's view of a day stays beside today's."""
        location = LocationFactory.create()
        target = DAY + datetime.timedelta(days=3)
        row = WeatherFactory.create(
            location=location, observed_on=target, forecast_on=DAY, snowfall_sum=8.0
        )
        record_forecast(location, [row])
        row.forecast_on = DAY + datetime.timedelta(days=1)
        row.snowfall_sum = 20.0
        record_forecast(location, [row])
        assert list(
            ForecastRecord.objects.order_by("-lead_days").values_list(
                "lead_days", "snowfall_cm"
            )
        ) == [(3, 8.0), (2, 20.0)]

    def test_a_day_before_its_run_is_not_a_forecast(self) -> None:
        """A backfilled past day writes no record."""
        location = LocationFactory.create()
        row = WeatherFactory.create(
            location=location,
            observed_on=DAY - datetime.timedelta(days=1),
            forecast_on=DAY,
        )
        assert record_forecast(location, [row]) == []
        assert not ForecastRecord.objects.exists()


@pytest.mark.django_db
class TestPruneForecastRecords:
    """The global prune, by run date."""

    def test_deletes_runs_older_than_a_year_for_every_location(self) -> None:
        """Expired records go, a fetched point's and an unfetched one's alike."""
        old = DAY - datetime.timedelta(days=366)
        kept = ForecastRecordFactory.create(
            forecast_on=DAY - datetime.timedelta(days=365)
        )
        ForecastRecordFactory.create(forecast_on=old)
        # A bare location no resort or region reaches: not fetched.
        unfetched = LocationFactory.create()
        ForecastRecordFactory.create(location=unfetched, forecast_on=old)
        assert prune_forecast_records(commit=False, today=DAY) == 2
        assert ForecastRecord.objects.count() == 3
        assert prune_forecast_records(commit=True, today=DAY) == 2
        assert list(ForecastRecord.objects.all()) == [kept]
        assert prune_forecast_records(commit=True, today=DAY) == 0

    def test_age_is_the_run_not_the_forecast_day(self) -> None:
        """A run a year and a day ago goes, even for a day after it."""
        run = DAY - datetime.timedelta(days=366)
        ForecastRecordFactory.create(
            forecast_on=run, observed_on=run + datetime.timedelta(days=6)
        )
        assert prune_forecast_records(commit=True, today=DAY) == 1


@pytest.mark.django_db
class TestResortCountPoints:
    """Mid, else the resort itself: its Base, else its pin."""

    def test_mid_beats_base_and_top(self) -> None:
        """A resort with all three is read at its Mid."""
        resort = ResortFactory.create(curated=True)
        mid = ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.MID)
        ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.TOP)
        ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.BASE)
        assert resort_count_points([resort.pk]) == {resort.pk: mid.location_id}

    def test_base_when_there_is_no_mid(self) -> None:
        """No Mid: the Base link, never the Top."""
        resort = ResortFactory.create(curated=True)
        ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.TOP)
        base = ResortLocationFactory.create(
            resort=resort, role=ResortLocation.ROLE.BASE
        )
        assert resort_count_points([resort.pk]) == {resort.pk: base.location_id}

    def test_pin_when_there_is_only_a_top(self) -> None:
        """Only a Top link: the resort's pin, not the Top."""
        resort = ResortFactory.create(geocoded=True, curated=True)
        ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.TOP)
        assert resort.location_id is not None
        assert resort_count_points([resort.pk]) == {resort.pk: resort.location_id}

    def test_an_unfetched_resort_has_no_point(self) -> None:
        """An uncurated resort's points are not fetched, so it is absent."""
        resort = ResortFactory.create(geocoded=True, curated=False)
        ResortLocationFactory.create(resort=resort, role=ResortLocation.ROLE.MID)
        assert resort_count_points([resort.pk]) == {}

    def test_no_resorts_no_queries(self) -> None:
        """An empty list returns an empty map."""
        assert resort_count_points([]) == {}
