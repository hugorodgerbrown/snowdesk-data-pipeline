"""
tests/ingest/normalise/test_weather.py — Tests for apps.ingest.normalise.weather.

The Open-Meteo parsing moved here from apps/weather/services/fetch.py
(SNOW-1248). tests/weather/services/test_fetch.py still drives it end to end
through ``fetch_weather_for_location``; these tests pin each function on its
own, against hand-built ``daily`` / ``hourly`` blocks, with no location and no
database. Also the WMO code → icon bucket table in
apps.ingest.normalise.weather_icons (SNOW-1343).
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone
from typing import Any

import pytest

from apps.ingest.backfill import GRID_REQUEST_WEIGHT
from apps.ingest.normalise.weather import (
    DAILY_VARIABLES,
    GRID_HOURLY_VARIABLES,
    HOURLY_VARIABLES,
    GridHour,
    daily_dates,
    daily_fields,
    daily_max_freezing_level,
    day_is_complete,
    hourly_rows_for_day,
    parse_dt_preserve_offset,
    parse_grid_forecast,
    parse_previous_runs,
    previous_runs_variables,
)
from apps.ingest.normalise.weather_icons import (
    WEATHER_ICON_BUCKETS_WITH_DAY_NIGHT,
    WMO_CODE_TO_ICON_BUCKET,
    icon_bucket_for_code,
)

DAY_ONE = date(2026, 1, 10)

# The storm grid's eleven daily-summary variables (SNOW-1641), spelt out so
# the Previous Runs request is pinned independently of the live list.
GRID_DAILY_ELEVEN = [
    "precipitation",
    "snowfall",
    "temperature_2m",
    "freezing_level_height",
    "wind_speed_10m",
    "wind_direction_10m",
    "wind_gusts_10m",
    "wind_speed_700hPa",
    "wind_direction_700hPa",
    "wind_speed_250hPa",
    "wind_direction_250hPa",
]
DAY_TWO = date(2026, 1, 11)


def _daily(**overrides: Any) -> dict[str, Any]:
    """Return a two-day ``daily`` block, every required field populated."""
    block: dict[str, Any] = {
        "time": ["2026-01-10", "2026-01-11"],
        "weather_code": [71, 3],
        "sunrise": ["2026-01-10T08:05+01:00", "2026-01-11T08:05+01:00"],
        "sunset": ["2026-01-10T16:55+01:00", "2026-01-11T16:56+01:00"],
        "temperature_2m_max": [-2.0, 1.5],
        "snowfall_sum": [12.0],
    }
    block.update(overrides)
    return block


def _hourly() -> dict[str, Any]:
    """Return an ``hourly`` block of two hours on each of the two days."""
    return {
        "time": [
            "2026-01-10T09:00+01:00",
            "2026-01-10T10:00+01:00",
            "2026-01-11T09:00+01:00",
            "2026-01-11T10:00+01:00",
        ],
        "temperature_2m": [-5.0, -4.0, 0.0, 1.0],
        "freezing_level_height": [900.0, 1200.0, None, None],
    }


class TestVariables:
    """The request's variable lists."""

    def test_the_hourly_list_names_every_freezing_level_source(self) -> None:
        """The daily freezing level is derived from the hourly block."""
        assert "freezing_level_height" in HOURLY_VARIABLES.split(",")

    def test_the_daily_list_starts_with_the_required_fields(self) -> None:
        """A day missing one of these is dropped, so all three are asked for."""
        assert DAILY_VARIABLES.split(",")[:3] == ["weather_code", "sunrise", "sunset"]


class TestParseDtPreserveOffset:
    """parse_dt_preserve_offset."""

    def test_keeps_the_local_offset(self) -> None:
        """The hour stays as it is experienced at the location."""
        parsed = parse_dt_preserve_offset("2026-01-10T08:05+01:00")
        assert parsed.utcoffset() == timedelta(hours=1)
        assert parsed.hour == 8

    def test_naive_input_is_utc(self) -> None:
        """A string with no offset is read as UTC."""
        assert parse_dt_preserve_offset("2026-01-10T08:05").tzinfo == UTC


class TestDailyDates:
    """daily_dates — the provider's own dates key every row (SNOW-466)."""

    def test_returns_the_provider_dates(self) -> None:
        """The dates are read, not derived by offset."""
        assert daily_dates(_daily(), 7) == [DAY_ONE, DAY_TWO]

    def test_an_empty_time_array_is_refused(self) -> None:
        """No dates is a malformed response."""
        with pytest.raises(ValueError, match="empty 'time'"):
            daily_dates(_daily(time=[]), 7)

    def test_a_misaligned_required_array_is_refused(self) -> None:
        """A required array shorter than ``time`` rejects the whole batch."""
        with pytest.raises(ValueError, match="location=7: 'sunset' has 1"):
            daily_dates(_daily(sunset=["2026-01-10T16:55+01:00"]), 7)


class TestDayIsComplete:
    """day_is_complete — a day past the model's horizon is dropped (SNOW-628)."""

    def test_a_populated_day_is_complete(self) -> None:
        """All three required fields carry a value."""
        assert day_is_complete(_daily(), 0)

    def test_a_null_weather_code_is_incomplete(self) -> None:
        """Sunrise and sunset are astronomical; the code is modelled."""
        assert not day_is_complete(_daily(weather_code=[71, None]), 1)

    def test_an_index_past_the_array_is_incomplete(self) -> None:
        """A short array is no value for that day."""
        assert not day_is_complete(_daily(), 2)


class TestHourlyRowsForDay:
    """hourly_rows_for_day."""

    def test_filters_to_the_day(self) -> None:
        """Only the day's hours come back, every field present."""
        rows = hourly_rows_for_day(_hourly(), DAY_ONE)
        assert [row["time"] for row in rows] == [
            "2026-01-10T09:00+01:00",
            "2026-01-10T10:00+01:00",
        ]
        assert rows[0]["temperature_2m"] == -5.0
        assert rows[0]["snowfall"] is None

    def test_no_block_is_no_rows(self) -> None:
        """A response with no hourly block yields nothing."""
        assert hourly_rows_for_day(None, DAY_ONE) == []


class TestDailyMaxFreezingLevel:
    """daily_max_freezing_level."""

    def test_is_the_highest_hourly_reading(self) -> None:
        """The day's figure is the height the freezing level reached."""
        assert daily_max_freezing_level(_hourly(), DAY_ONE) == 1200.0

    def test_no_reading_is_none(self) -> None:
        """A day whose hours carry no freezing level has none."""
        assert daily_max_freezing_level(_hourly(), DAY_TWO) is None


class TestDailyFields:
    """daily_fields."""

    def test_reads_required_and_optional_fields(self) -> None:
        """Sunrise is a datetime; an omitted or short variable is None."""
        fields = daily_fields(_daily(), 1)
        assert fields["weather_code"] == 3
        assert fields["sunrise"] == datetime(
            2026, 1, 11, 8, 5, tzinfo=timezone(timedelta(hours=1))
        )
        assert fields["temperature_2m_max"] == 1.5
        assert fields["snowfall_sum"] is None
        assert fields["uv_index_max"] is None


# The twelve drawings the icon set ships (apps/weather/services/
# weather_display.py WEATHER_ICON_BUCKETS) — written out here because ingest
# may not import the weather app, even from a test of its own table.
_ICON_BUCKETS = {
    "clear",
    "partly_cloudy",
    "cloudy",
    "fog",
    "drizzle",
    "light_rain",
    "moderate_rain",
    "heavy_rain",
    "light_snow",
    "moderate_snow",
    "heavy_snow",
    "thunder",
}


class TestIconBucketForCode:
    """icon_bucket_for_code and the table behind it."""

    @pytest.mark.parametrize(
        ("code", "expected"),
        [
            (0, "clear"),
            (2, "partly_cloudy"),
            (3, "cloudy"),
            (48, "fog"),
            (57, "drizzle"),
            (61, "light_rain"),
            (63, "moderate_rain"),
            (65, "heavy_rain"),
            (71, "light_snow"),
            (73, "moderate_snow"),
            (86, "heavy_snow"),
            (99, "thunder"),
        ],
    )
    def test_maps_known_codes(self, code: int, expected: str) -> None:
        """Representative codes land in their bucket."""
        assert icon_bucket_for_code(code) == expected

    def test_every_documented_wmo_code_is_mapped(self) -> None:
        """Every code Open-Meteo documents has an explicit bucket."""
        documented = {0, 1, 2, 3, 45, 48, 51, 53, 55, 56, 57, 61, 63, 65, 66, 67}
        documented |= {71, 73, 75, 77, 80, 81, 82, 85, 86, 95, 96, 99}
        assert set(WMO_CODE_TO_ICON_BUCKET) == documented

    def test_every_bucket_is_a_drawing(self) -> None:
        """The table names no bucket the icon set does not draw."""
        assert set(WMO_CODE_TO_ICON_BUCKET.values()) <= _ICON_BUCKETS
        assert WEATHER_ICON_BUCKETS_WITH_DAY_NIGHT <= _ICON_BUCKETS

    @pytest.mark.parametrize("code", [4, 100, -1, None])
    def test_an_unknown_or_missing_code_is_cloudy(self, code: int | None) -> None:
        """Anything outside the table resolves to the neutral default."""
        assert icon_bucket_for_code(code) == "cloudy"


class TestParseGridForecast:
    """parse_grid_forecast — the storm grid's hours, in UTC (SNOW-1641)."""

    def test_every_requested_variable_is_parsed(self) -> None:
        """A full response fills every GridHour field from its own array."""
        variables = GRID_HOURLY_VARIABLES.split(",")
        payload = {
            "hourly": {
                "time": ["2026-01-10T00:00", "2026-01-10T01:00"],
                **{
                    name: [float(i), float(i) + 0.5] for i, name in enumerate(variables)
                },
            }
        }
        hours = parse_grid_forecast(payload)
        assert len(hours) == 2
        assert hours[0].time == datetime(2026, 1, 10, 0, 0, tzinfo=UTC)
        assert hours[1].time == datetime(2026, 1, 10, 1, 0, tzinfo=UTC)
        assert hours[0].precipitation == 0.0
        assert hours[0].wind_speed_700hpa == float(variables.index("wind_speed_700hPa"))
        assert hours[1].wind_direction_250hpa == (
            float(variables.index("wind_direction_250hPa")) + 0.5
        )

    def test_a_partial_response_leaves_the_rest_none(self) -> None:
        """A missing variable or a short array is None, not an error."""
        payload = {
            "hourly": {
                "time": ["2026-01-10T00:00", "2026-01-10T01:00"],
                "snowfall": [1.2],
                "wind_speed_250hPa": [150.0, 160.0],
            }
        }
        hours = parse_grid_forecast(payload)
        assert hours[0] == GridHour(
            time=datetime(2026, 1, 10, 0, 0, tzinfo=UTC),
            snowfall=1.2,
            wind_speed_250hpa=150.0,
        )
        assert hours[1].snowfall is None
        assert hours[1].wind_speed_250hpa == 160.0

    def test_null_hours_stay_none(self) -> None:
        """An hour the model has no value for reads None."""
        payload = {
            "hourly": {
                "time": ["2026-01-10T00:00"],
                "temperature_2m": [None],
                "wind_direction_700hPa": [None],
            }
        }
        (hour,) = parse_grid_forecast(payload)
        assert hour.temperature_2m is None
        assert hour.wind_direction_700hpa is None

    def test_an_offset_time_is_converted_to_utc(self) -> None:
        """The hour's day is its UTC day, whatever offset arrived."""
        (hour,) = parse_grid_forecast({"hourly": {"time": ["2026-01-11T00:30+01:00"]}})
        assert hour.time == datetime(2026, 1, 10, 23, 30, tzinfo=UTC)
        assert hour.time.date() == DAY_ONE

    def test_no_hourly_block_is_no_hours(self) -> None:
        """A response with no hourly block parses to nothing."""
        assert parse_grid_forecast({}) == []

    def test_reads_the_850_hpa_temperature_and_700_hpa_humidity(self) -> None:
        """SNOW-1691: both new variables land on their lower-case fields."""
        payload = {
            "hourly": {
                "time": ["2026-01-10T00:00"],
                "temperature_850hPa": [-7.4],
                "relative_humidity_700hPa": [93.0],
            }
        }
        (hour,) = parse_grid_forecast(payload)
        assert hour.temperature_850hpa == -7.4
        assert hour.relative_humidity_700hpa == 93.0

    def test_the_new_variables_are_none_when_absent(self) -> None:
        """SNOW-1691: a reply without them reads None, not an error."""
        (hour,) = parse_grid_forecast(
            {"hourly": {"time": ["2026-01-10T00:00"], "snowfall": [0.4]}}
        )
        assert hour.temperature_850hpa is None
        assert hour.relative_humidity_700hpa is None

    def test_the_live_request_asks_thirteen_variables(self) -> None:
        """SNOW-1691: the eleven daily ones, then the two new ones."""
        assert GRID_HOURLY_VARIABLES.split(",") == [
            *GRID_DAILY_ELEVEN,
            "temperature_850hPa",
            "relative_humidity_700hPa",
        ]

    def test_a_grid_point_costs_one_point_three_calls(self) -> None:
        """SNOW-1691: 13 hourly variables over 7 days weigh 1.3 calls."""
        assert GRID_REQUEST_WEIGHT == pytest.approx(1.3)


class TestPreviousRunsVariables:
    """previous_runs_variables: lead 0's live set, then six surface ones per lead."""

    def test_a_location_asks_forty_three(self) -> None:
        """Seven plain variables plus six at each of six leads."""
        variables = previous_runs_variables(grid=False).split(",")
        assert len(variables) == 43
        assert variables[:7] == HOURLY_VARIABLES.split(",")
        assert variables[7] == "temperature_2m_previous_day1"
        assert variables[-1] == "wind_direction_10m_previous_day6"

    def test_a_grid_point_asks_forty_seven(self) -> None:
        """Eleven plain variables plus the same thirty-six leads.

        SNOW-1691: the eleven are the daily summary's, not the live list,
        which also asks for the 850 hPa temperature and 700 hPa humidity.
        """
        variables = previous_runs_variables(grid=True).split(",")
        assert len(variables) == 47
        assert variables[:11] == GRID_DAILY_ELEVEN
        assert "temperature_850hPa" not in variables
        assert "relative_humidity_700hPa" not in variables


class TestParsePreviousRuns:
    """parse_previous_runs: hours grouped by lead, keyed as summarise_hours reads."""

    def test_groups_hours_by_lead_with_plain_keys(self) -> None:
        """Lead 0 keeps every plain key; a lead keeps its own variables, unsuffixed."""
        payload = {
            "hourly": {
                "time": ["2025-01-10T00:00", "2025-01-10T01:00"],
                "snowfall": [0.5, 1.0],
                "wind_speed_700hPa": [40.0, 45.0],
                "snowfall_previous_day1": [0.2, 0.3],
                "temperature_2m_previous_day6": [-5.0, -6.0],
            }
        }
        parsed = parse_previous_runs(payload)
        assert sorted(parsed) == [0, 1, 6]
        assert parsed[0] == [
            {"time": "2025-01-10T00:00", "snowfall": 0.5, "wind_speed_700hpa": 40.0},
            {"time": "2025-01-10T01:00", "snowfall": 1.0, "wind_speed_700hpa": 45.0},
        ]
        assert parsed[1][1] == {"time": "2025-01-10T01:00", "snowfall": 0.3}
        assert parsed[6][0] == {"time": "2025-01-10T00:00", "temperature_2m": -5.0}

    def test_null_and_short_series_are_none(self) -> None:
        """A null array, or one that runs short, reads as None for the hour."""
        payload = {
            "hourly": {
                "time": ["2025-01-10T00:00", "2025-01-10T01:00"],
                "snowfall_previous_day2": [0.2, 0.4],
                "precipitation_previous_day2": None,
                "temperature_2m_previous_day2": [-3.0],
            }
        }
        hours = parse_previous_runs(payload)[2]
        assert hours[1] == {
            "time": "2025-01-10T01:00",
            "snowfall": 0.4,
            "precipitation": None,
            "temperature_2m": None,
        }

    def test_an_hour_with_nothing_for_its_lead_is_dropped(self) -> None:
        """An all-null hour is one the run never reached: no hour, no record."""
        payload = {
            "hourly": {
                "time": ["2025-01-10T00:00", "2025-01-10T01:00"],
                "snowfall_previous_day3": [None, 0.1],
                "freezing_level_height_previous_day3": [None, None],
            }
        }
        hours = parse_previous_runs(payload)[3]
        assert [hour["time"] for hour in hours] == ["2025-01-10T01:00"]

    def test_no_hourly_block_is_empty(self) -> None:
        """A response with no hours parses to nothing."""
        assert parse_previous_runs({}) == {}
