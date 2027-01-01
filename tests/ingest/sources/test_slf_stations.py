"""
tests/ingest/sources/test_slf_stations.py — Tests for apps.ingest.sources.slf_stations.

SNOW-1725: SLF's station lists merged with their latest snow depth, from
recorded responses in ``tests/fixtures/slf_stations/``; the requests are
mocked.
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import requests
from django.test import override_settings

from apps.ingest.public import (
    DailySnowReading,
    SlfStationSnow,
    SnowStationReading,
    fetch_station_snow,
)
from apps.ingest.sources.slf_stations import (
    DEFAULT_BASE_URL,
    NETWORK_IMIS,
    NETWORK_STUDY_PLOT,
    base_url,
    latest_depths,
    parse_imis_daily_snow,
    parse_snow_stations,
    parse_study_plot_days,
)

FIXTURES = pathlib.Path(__file__).resolve().parents[2] / "fixtures" / "slf_stations"
GET = "apps.ingest.sources.slf_stations.requests.get"


def _load(name: str) -> list[dict[str, Any]]:
    """Return one recorded response."""
    rows: list[dict[str, Any]] = json.loads((FIXTURES / f"{name}.json").read_text())
    return rows


def _response(payload: Any) -> MagicMock:
    """Return a mocked 200 response carrying ``payload``."""
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _by_url(url: str, timeout: int, params: dict[str, Any] | None = None) -> MagicMock:
    """Answer each of the five endpoints with its recorded response."""
    for path, name in (
        ("/imis/daily-snow", "imis_daily_snow"),
        ("/imis/stations", "imis_stations"),
        ("/imis/measurements", "imis_measurements"),
        ("/study-plot/stations", "study_plot_stations"),
        ("/study-plot/measurements", "study_plot_measurements"),
    ):
        if url.endswith(path):
            return _response(_load(name))
    raise AssertionError(f"unexpected URL {url}")


def test_latest_depths_takes_the_latest_non_null_row() -> None:
    """A later null HS does not hide the depth before it."""
    depths = latest_depths(_load("imis_measurements"))
    assert depths == {
        "VER2": (72.4, dt.datetime(2026, 12, 22, 6, 0, tzinfo=dt.UTC)),
    }


def test_latest_depths_skips_a_row_without_a_date_or_code() -> None:
    """A row missing its code or a parseable date is ignored."""
    rows = [
        {"station_code": "", "measure_date": "2026-12-22T06:00:00Z", "HS": 10},
        {"station_code": "X", "measure_date": "not a date", "HS": 10},
    ]
    assert latest_depths(rows) == {}


def test_parse_keeps_every_type_and_skips_an_incomplete_station() -> None:
    """A wind station is returned with no depth; a station without a position is not."""
    readings = parse_snow_stations(
        NETWORK_IMIS, _load("imis_stations"), _load("imis_measurements")
    )
    assert [r.code for r in readings] == ["VER2", "VER1"]
    ruinettes, ridge = readings
    assert ruinettes.station_type == "SNOW_FLAT"
    assert ruinettes.snow_depth_cm == 72.4
    assert ruinettes.elevation_m == 2200.0
    assert ridge.station_type == "WIND"
    assert ridge.snow_depth_cm is None
    assert ridge.measured_at is None


def test_parse_gives_a_study_plot_no_type_and_an_upper_case_country() -> None:
    """A study plot carries no IMIS type, and its country is upper-cased."""
    (plot,) = parse_snow_stations(
        NETWORK_STUDY_PLOT,
        _load("study_plot_stations"),
        _load("study_plot_measurements"),
    )
    assert plot.station_type == ""
    assert plot.country_code == "CH"
    assert plot.snow_depth_cm == 18.0


def test_fetch_merges_both_networks_imis_first() -> None:
    """Five requests: stations IMIS first, then study plots, and the daily snow."""
    with patch(GET, side_effect=_by_url) as get:
        snow = fetch_station_snow(base="https://slf.test/api/")
    assert get.call_count == 5
    assert isinstance(snow, SlfStationSnow)
    assert all(isinstance(r, SnowStationReading) for r in snow.stations)
    assert [(r.network, r.code) for r in snow.stations] == [
        (NETWORK_IMIS, "VER2"),
        (NETWORK_IMIS, "VER1"),
        (NETWORK_STUDY_PLOT, "4VE"),
    ]
    assert get.call_args_list[0].args[0] == "https://slf.test/api/imis/stations"


def test_fetch_returns_the_daily_snow_of_both_networks() -> None:
    """IMIS days from daily-snow, study-plot days from its measurements."""
    with patch(GET, side_effect=_by_url):
        snow = fetch_station_snow(base="https://slf.test/api")
    assert [(d.network, d.code, d.day) for d in snow.days] == [
        (NETWORK_IMIS, "VER2", dt.date(2026, 12, 22)),
        (NETWORK_IMIS, "VER2", dt.date(2026, 12, 21)),
        (NETWORK_IMIS, "VER1", dt.date(2026, 12, 22)),
        (NETWORK_STUDY_PLOT, "4VE", dt.date(2026, 12, 22)),
    ]


def test_fetch_passes_the_period_to_daily_snow() -> None:
    """``period_days`` goes to SLF as ``period_in_days``."""
    with patch(GET, side_effect=_by_url) as get:
        fetch_station_snow(period_days=7, base="https://slf.test/api")
    daily = [c for c in get.call_args_list if c.args[0].endswith("/daily-snow")]
    assert len(daily) == 1
    assert daily[0].kwargs["params"] == {"period_in_days": 7}


@pytest.mark.parametrize("period_days", [0, 8])
def test_fetch_refuses_a_period_slf_does_not_hold(period_days: int) -> None:
    """A period outside 1 to 7 is refused before any request."""
    with (
        patch(GET) as get,
        pytest.raises(ValueError, match="period_days"),
    ):
        fetch_station_snow(period_days=period_days, base="https://slf.test/api")
    get.assert_not_called()


def test_fetch_raises_on_a_body_that_is_not_a_list() -> None:
    """An error object in place of a list is refused."""
    with (
        patch(GET, return_value=_response({"detail": "down"})),
        pytest.raises(ValueError, match="did not return a list"),
    ):
        fetch_station_snow(base="https://slf.test/api")


def test_fetch_raises_on_an_http_error() -> None:
    """A non-2xx response propagates."""
    response = _response([])
    response.raise_for_status.side_effect = requests.HTTPError("503")
    with patch(GET, return_value=response), pytest.raises(requests.HTTPError):
        fetch_station_snow(base="https://slf.test/api")


def test_imis_daily_snow_keeps_nulls_and_skips_bad_rows() -> None:
    """A null HN_1D or HS stays None; no code or a bad date is skipped."""
    days = parse_imis_daily_snow(_load("imis_daily_snow"))
    assert days[0] == DailySnowReading(
        NETWORK_IMIS, "VER2", dt.date(2026, 12, 22), 3.1, 74.0
    )
    assert days[2] == DailySnowReading(
        NETWORK_IMIS, "VER1", dt.date(2026, 12, 22), None, None
    )
    assert len(days) == 3


def test_a_figure_that_is_not_finite_is_none() -> None:
    """NaN or Infinity in SLF's JSON is stored as no figure."""
    rows = [
        {
            "station_code": "VER2",
            "measure_date": "2026-12-22T00:00:00",
            "HS": float("nan"),
            "HN_1D": float("inf"),
        }
    ]
    [day] = parse_imis_daily_snow(rows)
    assert (day.new_snow_cm, day.snow_depth_cm) == (None, None)


def test_a_study_plot_day_is_the_readings_swiss_date() -> None:
    """A 23:30 UTC reading on the 21st is the 22nd in Switzerland."""
    rows = [
        {"station_code": "4VE", "measure_date": "2026-12-21T23:30:00Z", "HS": 20},
        {"station_code": "4VE", "measure_date": "2026-12-21T06:00:00Z", "HN_1D": 5},
    ]
    days = parse_study_plot_days(rows)
    assert [(d.day, d.new_snow_cm, d.snow_depth_cm) for d in days] == [
        (dt.date(2026, 12, 22), None, 20.0),
        (dt.date(2026, 12, 21), 5.0, None),
    ]


def test_a_study_plot_keeps_its_latest_reading_of_a_day() -> None:
    """Two readings on one Swiss day: the later one is kept."""
    rows = [
        {"station_code": "4VE", "measure_date": "2026-12-22T09:00:00Z", "HN_1D": 4},
        {"station_code": "4VE", "measure_date": "2026-12-22T06:00:00Z", "HN_1D": 2},
    ]
    assert [d.new_snow_cm for d in parse_study_plot_days(rows)] == [4.0]


def test_a_study_plot_row_without_a_code_or_an_aware_date_is_skipped() -> None:
    """No code, no date and a naive date are all skipped."""
    rows: list[dict[str, Any]] = [
        {"station_code": None, "measure_date": "2026-12-22T06:00:00Z", "HN_1D": 1},
        {"station_code": "4VE", "measure_date": None, "HN_1D": 1},
        {"station_code": "4VE", "measure_date": "2026-12-22T06:00:00", "HN_1D": 1},
        {"station_code": "4VE", "measure_date": "2026-12-22T06:00:00Z", "HN_1D": "x"},
    ]
    days = parse_study_plot_days(rows)
    assert [(d.code, d.new_snow_cm) for d in days] == [("4VE", None)]


@override_settings(SLF_MEASUREMENT_API_BASE_URL="https://slf.test/api/")
def test_base_url_reads_the_setting_without_its_trailing_slash() -> None:
    """The setting wins, trimmed."""
    assert base_url() == "https://slf.test/api"


@override_settings(SLF_MEASUREMENT_API_BASE_URL="")
def test_base_url_falls_back_to_slf() -> None:
    """A blank setting uses SLF's public API."""
    assert base_url() == DEFAULT_BASE_URL
