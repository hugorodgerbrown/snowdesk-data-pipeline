"""
tests/weather/services/test_forecast_record.py — the slim record of each run (SNOW-1640).

Each scalar derives from a Weather row, with the null rules the scope
states; a second fetch the same day refines rather than adds; a fetch the
next day adds a lead and keeps the last; the prune is global and by run
date; a resort is counted at its Mid, else the resort itself (Base, else
its pin), never its Top.

SNOW-1641: ``summarise_hours`` derives every scalar, the 700 and 250 hPa
winds included, from one day's hours; the resort path keeps its daily
snowfall, minimum temperature and gust; a grid point's week is split on
UTC days, an empty day writing no record; the prune covers grid records.

SNOW-1646: a backfilled record's run is its day less its lead and its
source is ``BACKFILL``; leads 1–6 carry no freezing level or pressure-level
wind; a live record is never overwritten; a re-run writes nothing; and the
prune spares backfilled records while still pruning old live ones.

SNOW-1691: ``record_grid_hours`` keeps one row of a grid point's latest
usable run, every variable aligned to ``time``; a newer or same-day run
replaces it, an older one never does, a partial reply never replaces a
complete week but is stored with nothing better held, and an empty reply
writes nothing. The daily records are unaffected.

SNOW-1664: each record keeps the day's high temperature and highest
freezing level too; a resort's high is its daily maximum, a grid point's
the hours'.

SNOW-1697: ``hour_rain_mm`` and ``window_rain``, which the day's rain and
the weather map's hourly rain rings share: rain summed in time order and
rounded once, the lowest freezing level, None where nothing derives them.
"""

from __future__ import annotations

import datetime
from typing import Any
from unittest import mock

import pytest

from apps.ingest.public import GridHour
from apps.locations.models import ResortLocation
from apps.weather.models import ForecastRecord, GridHourly
from apps.weather.services.forecast_record import (
    GRID_WEEK_HOURS,
    DaySummary,
    hour_rain_mm,
    prune_forecast_records,
    record_backfilled_forecast,
    record_forecast,
    record_grid_forecast,
    record_grid_hours,
    resort_count_points,
    summarise_day,
    summarise_hours,
    window_rain,
)
from tests.factories import (
    ForecastRecordFactory,
    GridHourlyFactory,
    GridPointFactory,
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
        self.observed_on = fields.get("observed_on", DAY)
        self.snowfall_sum = fields.get("snowfall_sum")
        self.temperature_2m_min = fields.get("temperature_2m_min")
        self.temperature_2m_max = fields.get("temperature_2m_max")
        self.wind_gusts_10m_max = fields.get("wind_gusts_10m_max")


class TestWindowRain:
    """The shared window helper (SNOW-1697)."""

    def test_an_hours_rain_is_its_precipitation_less_the_snows_water(self) -> None:
        """5 mm with 1.4 cm of snow leaves 3 mm; never below zero; None unknown."""
        assert hour_rain_mm(5.0, 1.4) == pytest.approx(3.0)
        assert hour_rain_mm(5.0, None) == 5.0
        assert hour_rain_mm(1.0, 7.0) == 0.0
        assert hour_rain_mm(None, 1.0) is None

    def test_rain_is_summed_then_rounded_once(self) -> None:
        """Three hours of 0.332 mm make 1.00 mm, not three rounded 0.33s."""
        rain, _level = window_rain([0.332, 0.332, 0.332], [])
        assert rain == 1.0

    def test_missing_hours_are_skipped(self) -> None:
        """A None hour adds nothing; all None is no figure."""
        assert window_rain([None, 2.0, None], [None])[0] == 2.0
        assert window_rain([None, None], [])[0] is None

    def test_freezing_level_is_the_windows_lowest(self) -> None:
        """The lowest reading, skipping missing ones; None with none."""
        assert window_rain([], [2400.0, None, 1800.0])[1] == 1800.0
        assert window_rain([], [None, None])[1] is None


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

    def test_the_high_is_the_days_maximum(self) -> None:
        """The high temperature is the row's daily maximum, not the hours'."""
        row = Row(hours(temperature_2m=[-4.0, 9.0]), temperature_2m_max=3.5)
        assert summarise_day(row).temperature_max_c == 3.5  # type: ignore[arg-type]

    def test_highest_freezing_level_comes_from_the_hours(self) -> None:
        """The highest hourly freezing level, skipping missing hours."""
        row = Row(hours(freezing_level_height=[1900.0, None, 2740.0]))
        assert summarise_day(row).freezing_level_max_m == 2740.0  # type: ignore[arg-type]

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
        assert summary.temperature_max_c is None
        assert summary.freezing_level_max_m is None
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


def utc(day: datetime.date, hour: int) -> datetime.datetime:
    """Return ``hour`` o'clock UTC on ``day``."""
    return datetime.datetime(day.year, day.month, day.day, hour, tzinfo=datetime.UTC)


class TestSummariseHours:
    """SNOW-1641: one day's hours, pressure-level winds included."""

    def test_every_scalar_comes_from_the_hours(self) -> None:
        """Snow is summed; temperature, gust and freezing level are extremes."""
        entries = hours(
            snowfall=[1.25, 2.5, None],
            precipitation=[2.0, 4.0, 1.0],
            temperature_2m=[-3.0, -8.5, None],
            wind_gusts_10m=[40.0, None, 72.0],
            freezing_level_height=[1500.0, 1200.0, None],
        )
        summary = summarise_hours(DAY, entries)
        assert summary.snowfall_cm == 3.75
        assert summary.temperature_min_c == -8.5
        assert summary.gust_max_kmh == 72.0
        assert summary.freezing_level_min_m == 1200.0
        assert summary.temperature_max_c == -3.0
        assert summary.freezing_level_max_m == 1500.0
        # 2 − 1.25/0.7 ≈ 0.21; 4 − 2.5/0.7 ≈ 0.43; 1 − 0 = 1.
        assert summary.rain_mm == pytest.approx(1.64, abs=0.01)

    def test_highs_skip_null_hours(self) -> None:
        """The high and the highest freezing level skip hours without them."""
        entries = hours(
            temperature_2m=[None, 2.5, -1.0],
            freezing_level_height=[2900.0, None, 2100.0],
        )
        summary = summarise_hours(DAY, entries)
        assert summary.temperature_max_c == 2.5
        assert summary.freezing_level_max_m == 2900.0

    def test_highs_are_none_when_every_hour_lacks_them(self) -> None:
        """No hour with a temperature or a freezing level gives None."""
        entries = hours(temperature_2m=[None, None], freezing_level_height=[None, None])
        summary = summarise_hours(DAY, entries)
        assert summary.temperature_max_c is None
        assert summary.freezing_level_max_m is None

    def test_pressure_level_speed_is_the_strongest(self) -> None:
        """Each level's speed is the day's maximum, skipping null hours."""
        entries = hours(
            wind_speed_700hpa=[40.0, None, 65.0],
            wind_speed_250hpa=[180.0, 210.0, None],
        )
        summary = summarise_hours(DAY, entries)
        assert summary.wind_speed_700_kmh == 65.0
        assert summary.wind_speed_250_kmh == 210.0

    def test_pressure_level_direction_wraps_round_north(self) -> None:
        """350° and 10° at 700 hPa average to north, not south."""
        entries = hours(
            wind_direction_700hpa=[350.0, 10.0], wind_speed_700hpa=[50.0, 50.0]
        )
        direction = summarise_hours(DAY, entries).wind_direction_700_deg
        assert direction is not None
        assert min(direction, 360 - direction) < 0.5

    def test_pressure_level_direction_is_weighted_by_speed(self) -> None:
        """A strong westerly jet outweighs a light southerly."""
        entries = hours(
            wind_direction_250hpa=[270.0, 180.0], wind_speed_250hpa=[200.0, 5.0]
        )
        direction = summarise_hours(DAY, entries).wind_direction_250_deg
        assert direction is not None
        assert 268 < direction < 270

    def test_calm_and_cancelling_levels_have_no_direction(self) -> None:
        """No speed above zero, or equal and opposite winds, name no direction."""
        calm = hours(wind_direction_700hpa=[90.0, 90.0], wind_speed_700hpa=[0.0, 0.0])
        cancel = hours(
            wind_direction_250hpa=[90.0, 270.0], wind_speed_250hpa=[100.0, 100.0]
        )
        assert summarise_hours(DAY, calm).wind_direction_700_deg is None
        assert summarise_hours(DAY, cancel).wind_direction_250_deg is None

    def test_null_inputs_give_null_scalars(self) -> None:
        """A variable missing from every hour is None."""
        summary = summarise_hours(DAY, hours(snowfall=[None, None]))
        assert summary == DaySummary(
            snowfall_cm=None,
            rain_mm=None,
            freezing_level_min_m=None,
            temperature_min_c=None,
            gust_max_kmh=None,
            wind_direction_deg=None,
        )

    def test_only_the_days_hours_are_read(self) -> None:
        """Hours on another day, in their own offset, are left out."""
        entries = [
            {"time": utc(DAY, 23), "snowfall": 4.0},
            {"time": utc(DAY + datetime.timedelta(days=1), 0), "snowfall": 9.0},
        ]
        assert summarise_hours(DAY, entries).snowfall_cm == 4.0


class TestResortPathUnchanged:
    """SNOW-1641 regression: a resort's record reads as it did in SNOW-1640."""

    def test_daily_fields_win_over_the_hours(self) -> None:
        """Snow, minimum temperature and gust stay the row's daily fields."""
        row = Row(
            hours(
                snowfall=[5.0, 5.0],
                precipitation=[10.0, 3.0],
                temperature_2m=[-20.0, -1.0],
                wind_gusts_10m=[150.0, 10.0],
                freezing_level_height=[1800.0, 1600.0],
                wind_direction_10m=[270.0, 270.0],
                wind_speed_10m=[20.0, 20.0],
            ),
            snowfall_sum=31.0,
            temperature_2m_min=-7.5,
            temperature_2m_max=0.5,
            wind_gusts_10m_max=62.0,
        )
        assert summarise_day(row) == DaySummary(  # type: ignore[arg-type]
            snowfall_cm=31.0,
            # 10 − 5/0.7 ≈ 2.86; 3 − 5/0.7 < 0 → 0.
            rain_mm=2.86,
            freezing_level_min_m=1600.0,
            temperature_min_c=-7.5,
            gust_max_kmh=62.0,
            wind_direction_deg=270.0,
            temperature_max_c=0.5,
            freezing_level_max_m=1800.0,
        )

    @pytest.mark.django_db
    def test_a_resort_record_carries_no_pressure_level_wind(self) -> None:
        """record_forecast writes the four new columns as null."""
        location = LocationFactory.create()
        row = WeatherFactory.create(
            location=location, observed_on=DAY, forecast_on=DAY, snowfall_sum=6.0
        )
        (record,) = record_forecast(location, [row])
        record.refresh_from_db()
        assert record.snowfall_cm == 6.0
        assert record.grid_point_id is None
        assert record.wind_speed_700_kmh is None
        assert record.wind_direction_700_deg is None
        assert record.wind_speed_250_kmh is None
        assert record.wind_direction_250_deg is None


@pytest.mark.django_db
class TestRecordGridForecast:
    """SNOW-1641: one record per UTC day of a grid point's week."""

    def test_utc_days_split_the_week(self) -> None:
        """23:00 and 00:00 UTC fall on different days, each its own record."""
        point = GridPointFactory.create()
        tomorrow = DAY + datetime.timedelta(days=1)
        week = [
            GridHour(time=utc(DAY, 22), snowfall=1.0, wind_speed_700hpa=40.0),
            GridHour(time=utc(DAY, 23), snowfall=2.0, wind_speed_700hpa=55.0),
            GridHour(time=utc(tomorrow, 0), snowfall=7.0, wind_speed_700hpa=90.0),
        ]
        records = record_grid_forecast(point, week, DAY)
        assert [
            (r.observed_on, r.lead_days, r.snowfall_cm, r.wind_speed_700_kmh)
            for r in records
        ] == [(DAY, 0, 3.0, 55.0), (tomorrow, 1, 7.0, 90.0)]
        assert all(
            r.grid_point_id == point.pk and r.location_id is None for r in records
        )
        assert all(r.forecast_on == DAY for r in records)

    def test_a_day_with_no_hours_writes_no_record(self) -> None:
        """A gap in the week is no record, not an empty one."""
        point = GridPointFactory.create()
        later = DAY + datetime.timedelta(days=3)
        records = record_grid_forecast(
            point, [GridHour(time=utc(DAY, 12)), GridHour(time=utc(later, 12))], DAY
        )
        assert [r.observed_on for r in records] == [DAY, later]
        assert ForecastRecord.objects.count() == 2

    def test_hours_outside_the_week_are_ignored(self) -> None:
        """An hour before the run or past six days ahead writes nothing."""
        point = GridPointFactory.create()
        before = DAY - datetime.timedelta(days=1)
        past = DAY + datetime.timedelta(days=7)
        assert (
            record_grid_forecast(
                point,
                [GridHour(time=utc(before, 12)), GridHour(time=utc(past, 0))],
                DAY,
            )
            == []
        )

    def test_a_reply_with_the_past_day_writes_the_same_week(self) -> None:
        """SNOW-1708: the day before the run adds no record and changes none."""
        point = GridPointFactory.create()
        before = DAY - datetime.timedelta(days=1)
        week = grid_week(DAY)
        records = record_grid_forecast(point, week, DAY)
        snapshot = [(r.observed_on, r.snowfall_cm) for r in records]
        ForecastRecord.objects.all().delete()
        with_past = grid_week(before, count=GRID_WEEK_HOURS + 24)
        records = record_grid_forecast(point, with_past, DAY)
        assert [(r.observed_on, r.snowfall_cm) for r in records] == snapshot
        assert min(r.observed_on for r in records) == DAY

    def test_the_highs_are_written(self) -> None:
        """A grid record keeps the day's high and highest freezing level."""
        point = GridPointFactory.create()
        week = [
            GridHour(
                time=utc(DAY, 6), temperature_2m=-5.0, freezing_level_height=1900.0
            ),
            GridHour(
                time=utc(DAY, 14), temperature_2m=2.0, freezing_level_height=2800.0
            ),
        ]
        (record,) = record_grid_forecast(point, week, DAY)
        record.refresh_from_db()
        assert record.temperature_max_c == 2.0
        assert record.freezing_level_max_m == 2800.0
        assert record.temperature_min_c == -5.0
        assert record.freezing_level_min_m == 1900.0

    def test_a_second_run_the_same_day_refines(self) -> None:
        """Re-fetching a point the same day updates its records in place."""
        point = GridPointFactory.create()
        record_grid_forecast(point, [GridHour(time=utc(DAY, 6), snowfall=1.0)], DAY)
        record_grid_forecast(point, [GridHour(time=utc(DAY, 6), snowfall=4.0)], DAY)
        assert ForecastRecord.objects.get().snowfall_cm == 4.0

    def test_prune_expires_grid_records(self) -> None:
        """The global prune takes a grid point's year-old run too."""
        point = GridPointFactory.create()
        ForecastRecordFactory.create(
            location=None,
            grid_point=point,
            forecast_on=DAY - datetime.timedelta(days=366),
        )
        kept = ForecastRecordFactory.create(
            location=None, grid_point=point, forecast_on=DAY
        )
        assert prune_forecast_records(commit=True, today=DAY) == 1
        assert list(ForecastRecord.objects.all()) == [kept]


def grid_week(
    run: datetime.date, *, count: int = GRID_WEEK_HOURS, snow: float = 1.0
) -> list[GridHour]:
    """Return ``count`` consecutive hours from midnight UTC on ``run``.

    Every variable is set and each hour's 850 hPa temperature is its index
    less 10, so an hour's values can be read back by position.
    """
    start = utc(run, 0)
    return [
        GridHour(
            time=start + datetime.timedelta(hours=idx),
            precipitation=0.5,
            snowfall=snow,
            temperature_2m=-4.0,
            freezing_level_height=1500.0,
            wind_speed_10m=20.0,
            wind_direction_10m=270.0,
            wind_gusts_10m=50.0,
            wind_speed_700hpa=60.0,
            wind_direction_700hpa=265.0,
            wind_speed_250hpa=170.0,
            wind_direction_250hpa=255.0,
            temperature_850hpa=float(idx) - 10.0,
            relative_humidity_700hpa=90.0,
        )
        for idx in range(count)
    ]


@pytest.mark.django_db
class TestRecordGridHours:
    """SNOW-1691: one row per grid point, its latest usable run."""

    def test_a_week_is_168_hours(self) -> None:
        """Derived from the grid's seven forecast days."""
        assert GRID_WEEK_HOURS == 168

    def test_stores_every_variable_aligned_to_time(self) -> None:
        """Each column is a list as long as ``time``, in hour order."""
        point = GridPointFactory.create()
        row = record_grid_hours(point, grid_week(DAY), DAY)
        assert row is not None
        row.refresh_from_db()
        assert row.grid_point_id == point.pk
        assert row.forecast_on == DAY
        assert set(row.hours) == {
            "time",
            "precipitation",
            "snowfall",
            "temperature_2m",
            "freezing_level_height",
            "wind_speed_10m",
            "wind_direction_10m",
            "wind_gusts_10m",
            "wind_speed_700hpa",
            "wind_direction_700hpa",
            "wind_speed_250hpa",
            "wind_direction_250hpa",
            "temperature_850hpa",
            "relative_humidity_700hpa",
        }
        assert all(len(column) == 168 for column in row.hours.values())
        assert row.hours["time"][0] == "2026-12-09T00:00:00+00:00"
        assert row.hours["time"][-1] == "2026-12-15T23:00:00+00:00"
        assert row.hours["temperature_850hpa"][5] == -5.0
        assert row.hours["relative_humidity_700hpa"][167] == 90.0
        assert row.hour_count == 168

    def test_a_reply_with_the_past_day_is_a_complete_week(self) -> None:
        """SNOW-1708: the day before the run is kept, and the week counts."""
        point = GridPointFactory.create()
        later = DAY + datetime.timedelta(days=1)
        record_grid_hours(point, grid_week(DAY), DAY)
        row = record_grid_hours(
            point, grid_week(DAY, count=GRID_WEEK_HOURS + 24), later
        )
        assert row is not None
        row.refresh_from_db()
        assert row.forecast_on == later
        assert row.hour_count == GRID_WEEK_HOURS + 24
        assert row.hours["time"][0] == "2026-12-09T00:00:00+00:00"

    def test_a_same_day_run_replaces(self) -> None:
        """A second run the same day rewrites the one row."""
        point = GridPointFactory.create()
        record_grid_hours(point, grid_week(DAY, snow=1.0), DAY)
        record_grid_hours(point, grid_week(DAY, snow=3.0), DAY)
        row = GridHourly.objects.get()
        assert set(row.hours["snowfall"]) == {3.0}

    def test_a_newer_run_replaces(self) -> None:
        """The next day's run takes the point's row over."""
        point = GridPointFactory.create()
        later = DAY + datetime.timedelta(days=1)
        record_grid_hours(point, grid_week(DAY), DAY)
        record_grid_hours(point, grid_week(later, snow=2.0), later)
        row = GridHourly.objects.get()
        assert row.forecast_on == later
        assert row.hours["time"][0] == "2026-12-10T00:00:00+00:00"

    def test_newer_then_older_keeps_the_newer(self) -> None:
        """An older run delivered late never replaces a newer one."""
        point = GridPointFactory.create()
        later = DAY + datetime.timedelta(days=1)
        record_grid_hours(point, grid_week(later, snow=2.0), later)
        assert record_grid_hours(point, grid_week(DAY, snow=9.0), DAY) is None
        row = GridHourly.objects.get()
        assert row.forecast_on == later
        assert set(row.hours["snowfall"]) == {2.0}

    def test_a_partial_reply_does_not_replace_a_complete_week(self) -> None:
        """A newer run's short reply leaves the full week and its run."""
        point = GridPointFactory.create()
        later = DAY + datetime.timedelta(days=1)
        record_grid_hours(point, grid_week(DAY), DAY)
        assert record_grid_hours(point, grid_week(later, count=40), later) is None
        row = GridHourly.objects.get()
        assert row.forecast_on == DAY
        assert row.hour_count == 168

    def test_a_partial_reply_is_stored_when_no_row_exists(self) -> None:
        """With nothing held, part of a week is better than none."""
        point = GridPointFactory.create()
        row = record_grid_hours(point, grid_week(DAY, count=40), DAY)
        assert row is not None
        assert GridHourly.objects.get().hour_count == 40

    def test_a_partial_reply_replaces_a_partial_row(self) -> None:
        """A newer partial reply replaces a stored partial one."""
        point = GridPointFactory.create()
        later = DAY + datetime.timedelta(days=1)
        record_grid_hours(point, grid_week(DAY, count=100), DAY)
        record_grid_hours(point, grid_week(later, count=30), later)
        row = GridHourly.objects.get()
        assert row.forecast_on == later
        assert row.hour_count == 30

    def test_a_held_row_without_a_time_list_counts_as_partial(self) -> None:
        """A row whose hours carry no ``time`` list is replaced by a partial."""
        point = GridPointFactory.create()
        GridHourlyFactory.create(grid_point=point, forecast_on=DAY, hours={})
        assert record_grid_hours(point, grid_week(DAY, count=10), DAY) is not None
        assert GridHourly.objects.get().hour_count == 10

    def test_hours_outside_the_week_do_not_complete_it(self) -> None:
        """168 hours that start a day late are not the run's week."""
        point = GridPointFactory.create()
        record_grid_hours(point, grid_week(DAY), DAY)
        shifted = grid_week(DAY + datetime.timedelta(days=1))
        assert record_grid_hours(point, shifted, DAY) is None
        assert GridHourly.objects.get().hours["time"][0] == (
            "2026-12-09T00:00:00+00:00"
        )

    def test_an_empty_reply_writes_nothing(self) -> None:
        """No hours, no row, and a held row is left alone."""
        point = GridPointFactory.create()
        assert record_grid_hours(point, [], DAY) is None
        assert not GridHourly.objects.exists()
        record_grid_hours(point, grid_week(DAY), DAY)
        later = DAY + datetime.timedelta(days=1)
        assert record_grid_hours(point, [], later) is None
        assert GridHourly.objects.get().forecast_on == DAY

    def test_a_lost_insert_race_is_retried_as_the_compare(self) -> None:
        """A concurrent insert that wins leaves the loser to compare and update."""
        point = GridPointFactory.create()
        record_grid_hours(point, grid_week(DAY, snow=1.0), DAY)
        later = DAY + datetime.timedelta(days=1)
        with mock.patch(
            "apps.weather.services.forecast_record._locked", return_value=None
        ):
            row = record_grid_hours(point, grid_week(later, snow=5.0), later)
        assert row is not None
        held = GridHourly.objects.get()
        assert held.forecast_on == later
        assert set(held.hours["snowfall"]) == {5.0}

    def test_daily_records_are_unaffected(self) -> None:
        """The hours add no record and change none."""
        point = GridPointFactory.create()
        week = grid_week(DAY)
        records = record_grid_forecast(point, week, DAY)
        before = list(
            ForecastRecord.objects.order_by("observed_on").values_list(
                "observed_on", "snowfall_cm", "updated_at"
            )
        )
        record_grid_hours(point, week, DAY)
        after = list(
            ForecastRecord.objects.order_by("observed_on").values_list(
                "observed_on", "snowfall_cm", "updated_at"
            )
        )
        assert len(records) == 7
        assert after == before


# A Previous Runs window of two days, as parse_previous_runs returns it.
BACKFILL_START = datetime.date(2025, 1, 10)
BACKFILL_END = datetime.date(2025, 1, 11)


def previous_runs(*, grid: bool, leads: tuple[int, ...] = (0, 1, 6)) -> dict[int, Any]:
    """Return hours per lead over the window, as parse_previous_runs would.

    Lead 0 carries every plain variable (the pressure-level winds too, for
    a grid point); a lead carries only the surface ones. Each lead's
    snowfall is ``lead + 1`` cm an hour, so a record shows which lead wrote
    it. An hour outside the window is included and must be ignored.
    """
    days = [BACKFILL_START, BACKFILL_END, BACKFILL_END + datetime.timedelta(days=1)]
    times = [f"{day.isoformat()}T{h:02d}:00" for day in days for h in range(24)]
    parsed: dict[int, list[dict[str, Any]]] = {}
    for lead in leads:
        surface = {
            "temperature_2m": -5.0,
            "snowfall": float(lead + 1),
            "precipitation": 0.0,
            "wind_speed_10m": 20.0,
            "wind_gusts_10m": 50.0,
            "wind_direction_10m": 270.0,
        }
        if lead == 0:
            surface["freezing_level_height"] = 1500.0
            if grid:
                surface |= {
                    "wind_speed_700hpa": 60.0,
                    "wind_direction_700hpa": 270.0,
                    "wind_speed_250hpa": 150.0,
                    "wind_direction_250hpa": 260.0,
                }
        parsed[lead] = [{"time": time, **surface} for time in times]
    return parsed


@pytest.mark.django_db
class TestRecordBackfilledForecast:
    """record_backfilled_forecast: one marked record per run-day (SNOW-1646)."""

    def test_each_lead_dates_its_run_back_from_the_day(self) -> None:
        """forecast_on is observed_on less the lead; source is backfill."""
        location = LocationFactory.create()
        written = record_backfilled_forecast(
            location, previous_runs(grid=False), BACKFILL_START, BACKFILL_END
        )
        assert written == 6
        records = ForecastRecord.objects.filter(location=location)
        assert {r.source for r in records} == {ForecastRecord.Source.BACKFILL}
        keys = {(r.observed_on, r.lead_days, r.forecast_on) for r in records}
        for day in (BACKFILL_START, BACKFILL_END):
            for lead in (0, 1, 6):
                assert (day, lead, day - datetime.timedelta(days=lead)) in keys
        six = records.get(observed_on=BACKFILL_END, lead_days=6)
        assert six.snowfall_cm == pytest.approx(24 * 7.0)

    def test_leads_lack_freezing_level_and_upper_winds(self) -> None:
        """Lead 0 carries them on a grid point; leads 1–6 are null."""
        point = GridPointFactory.create()
        record_backfilled_forecast(
            point, previous_runs(grid=True), BACKFILL_START, BACKFILL_END
        )
        day_of = ForecastRecord.objects.get(
            grid_point=point, observed_on=BACKFILL_START, lead_days=0
        )
        assert day_of.freezing_level_min_m == 1500.0
        assert day_of.wind_speed_700_kmh == 60.0
        assert day_of.wind_direction_250_deg == pytest.approx(260.0)
        ahead = ForecastRecord.objects.get(
            grid_point=point, observed_on=BACKFILL_START, lead_days=1
        )
        assert ahead.freezing_level_min_m is None
        assert ahead.wind_speed_700_kmh is None
        assert ahead.wind_speed_250_kmh is None
        assert ahead.gust_max_kmh == 50.0
        assert ahead.temperature_min_c == -5.0

    def test_a_location_has_freezing_level_but_no_upper_wind_at_lead_zero(
        self,
    ) -> None:
        """A location asks the live location set: no pressure levels."""
        location = LocationFactory.create()
        record_backfilled_forecast(
            location, previous_runs(grid=False), BACKFILL_START, BACKFILL_END
        )
        day_of = ForecastRecord.objects.get(
            location=location, observed_on=BACKFILL_START, lead_days=0
        )
        assert day_of.freezing_level_min_m == 1500.0
        assert day_of.wind_speed_700_kmh is None

    def test_a_live_record_is_never_overwritten(self) -> None:
        """A (run, day) held live keeps its live figures and source."""
        location = LocationFactory.create()
        live = ForecastRecordFactory.create(
            location=location,
            forecast_on=BACKFILL_START - datetime.timedelta(days=1),
            observed_on=BACKFILL_START,
            snowfall_cm=99.0,
        )
        written = record_backfilled_forecast(
            location, previous_runs(grid=False), BACKFILL_START, BACKFILL_END
        )
        assert written == 5
        live.refresh_from_db()
        assert live.snowfall_cm == 99.0
        assert live.source == ForecastRecord.Source.LIVE

    def test_a_rerun_writes_nothing(self) -> None:
        """The second pass over the same window finds every record held."""
        point = GridPointFactory.create()
        parsed = previous_runs(grid=True)
        record_backfilled_forecast(point, parsed, BACKFILL_START, BACKFILL_END)
        assert (
            record_backfilled_forecast(point, parsed, BACKFILL_START, BACKFILL_END) == 0
        )
        assert ForecastRecord.objects.filter(grid_point=point).count() == 6

    def test_a_day_with_no_hours_writes_no_record(self) -> None:
        """A lead the response carried no hours for writes nothing."""
        location = LocationFactory.create()
        parsed = previous_runs(grid=False)
        parsed[6] = []
        assert (
            record_backfilled_forecast(location, parsed, BACKFILL_START, BACKFILL_END)
            == 4
        )

    def test_the_prune_spares_backfilled_records(self) -> None:
        """A backfilled run two years old stays; a live one a year old goes."""
        location = LocationFactory.create()
        record_backfilled_forecast(
            location, previous_runs(grid=False), BACKFILL_START, BACKFILL_END
        )
        old_live = ForecastRecordFactory.create(
            forecast_on=DAY - datetime.timedelta(days=366)
        )
        assert prune_forecast_records(commit=True, today=DAY) == 1
        assert not ForecastRecord.objects.filter(pk=old_live.pk).exists()
        assert ForecastRecord.objects.filter(location=location).count() == 6
