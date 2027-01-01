"""
tests/ingest/sources/test_slf_stations.py — Tests for apps.ingest.sources.slf_stations.

SNOW-1725: SLF's station lists merged with their latest snow depth, from
recorded responses in ``tests/fixtures/slf_stations/``; the requests are
mocked. SNOW-1782: the shared payloads, and measured new snow a day at a
time — the study plots' day rule, IMIS's daily series and one study
plot's history.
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
    SlfPayload,
    SnowStationReading,
    fetch_imis_daily_snow,
    fetch_payloads,
    fetch_snow_stations,
    fetch_study_plot_history,
    parse_study_plot_days,
)
from apps.ingest.sources.slf_stations import (
    DEFAULT_BASE_URL,
    NETWORK_IMIS,
    NETWORK_STUDY_PLOT,
    base_url,
    latest_depths,
    parse_imis_daily_snow,
    parse_snow_stations,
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


def _by_url(url: str, timeout: int) -> MagicMock:
    """Answer each of the four endpoints with its recorded response."""
    for path, name in (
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
    """Four requests, IMIS stations first, then study plots."""
    with patch(GET, side_effect=_by_url) as get:
        readings = fetch_snow_stations("https://slf.test/api/")
    assert get.call_count == 4
    assert all(isinstance(r, SnowStationReading) for r in readings)
    assert [(r.network, r.code) for r in readings] == [
        (NETWORK_IMIS, "VER2"),
        (NETWORK_IMIS, "VER1"),
        (NETWORK_STUDY_PLOT, "4VE"),
    ]
    assert get.call_args_list[0].args[0] == "https://slf.test/api/imis/stations"


def test_fetch_raises_on_a_body_that_is_not_a_list() -> None:
    """An error object in place of a list is refused."""
    with (
        patch(GET, return_value=_response({"detail": "down"})),
        pytest.raises(ValueError, match="did not return a list"),
    ):
        fetch_snow_stations("https://slf.test/api")


def test_fetch_raises_on_an_http_error() -> None:
    """A non-2xx response propagates."""
    response = _response([])
    response.raise_for_status.side_effect = requests.HTTPError("503")
    with patch(GET, return_value=response), pytest.raises(requests.HTTPError):
        fetch_snow_stations("https://slf.test/api")


@override_settings(SLF_MEASUREMENT_API_BASE_URL="https://slf.test/api/")
def test_base_url_reads_the_setting_without_its_trailing_slash() -> None:
    """The setting wins, trimmed."""
    assert base_url() == "https://slf.test/api"


@override_settings(SLF_MEASUREMENT_API_BASE_URL="")
def test_base_url_falls_back_to_slf() -> None:
    """A blank setting uses SLF's public API."""
    assert base_url() == DEFAULT_BASE_URL


# ---------------------------------------------------------------------------
# SNOW-1782: shared payloads and measured new snow
# ---------------------------------------------------------------------------


def test_fetch_payloads_keeps_each_network_as_it_came() -> None:
    """Four requests, one payload per network, IMIS first."""
    with patch(GET, side_effect=_by_url) as get:
        payloads = fetch_payloads("https://slf.test/api")
    assert get.call_count == 4
    assert [p.network for p in payloads] == [NETWORK_IMIS, NETWORK_STUDY_PLOT]
    assert payloads[1].measurements == _load("study_plot_measurements")


def test_fetch_snow_stations_given_payloads_makes_no_request() -> None:
    """Payloads already fetched are parsed, not fetched again."""
    payloads = [
        SlfPayload(
            NETWORK_STUDY_PLOT,
            _load("study_plot_stations"),
            _load("study_plot_measurements"),
        )
    ]
    with patch(GET) as get:
        readings = fetch_snow_stations(payloads=payloads)
    get.assert_not_called()
    assert [r.code for r in readings] == ["4VE"]


def test_a_study_plot_morning_reading_is_stored_as_the_day_before() -> None:
    """07:00 on 1 January (06:00 UTC) is the snow that fell on 31 December."""
    rows = [
        {
            "station_code": "1AD0",
            "measure_date": "2027-01-01T06:00:00Z",
            "HS": 8.0,
            "HN_1D": 8.0,
            "HNW_1D": None,
        }
    ]
    assert parse_study_plot_days(rows) == [
        DailySnowReading(NETWORK_STUDY_PLOT, "1AD0", dt.date(2026, 12, 31), 8.0, 8.0)
    ]


def test_the_day_rule_uses_the_local_date_not_utc() -> None:
    """23:30 UTC on 31 December is 1 January in Zurich, so it is stored as the 31st."""
    rows = [{"station_code": "X", "measure_date": "2026-12-31T23:30:00Z", "HS": 1}]
    (reading,) = parse_study_plot_days(rows)
    assert reading.day == dt.date(2026, 12, 31)


def test_parse_study_plot_days_takes_the_latest_reading_per_station() -> None:
    """Two mornings for one station: only the later is kept."""
    rows = [
        {"station_code": "1AD0", "measure_date": "2027-01-01T06:00:00Z", "HN_1D": 8},
        {"station_code": "1AD0", "measure_date": "2026-12-31T06:00:00Z", "HN_1D": 2},
        {"station_code": "2BO", "measure_date": "2027-01-01T06:30:00", "HN_1D": 1},
    ]
    readings = parse_study_plot_days(rows)
    assert [(r.code, r.day, r.new_snow_cm) for r in readings] == [
        ("1AD0", dt.date(2026, 12, 31), 8.0),
        ("2BO", dt.date(2026, 12, 31), 1.0),
    ]


def test_a_null_new_snow_stays_null_and_a_bad_date_is_skipped() -> None:
    """HN_1D null is kept as None; a malformed or impossible date is dropped."""
    rows = [
        {"station_code": "1AD0", "measure_date": "2027-01-01T06:00:00Z", "HS": 8.0},
        {"station_code": "2BO", "measure_date": "yesterday", "HN_1D": 3.0},
        {"station_code": "3CO", "measure_date": "2027-02-30T06:00:00Z", "HN_1D": 3.0},
        {"station_code": "", "measure_date": "2027-01-01T06:00:00Z", "HN_1D": 3.0},
    ]
    (reading,) = parse_study_plot_days(rows)
    assert reading.new_snow_cm is None
    assert reading.snow_depth_cm == 8.0
    imis = parse_imis_daily_snow(
        [
            {"station_code": "ADE2", "measure_date": "2026-12-31T00:00:00", "HS": 78},
            {"station_code": "ADE3", "measure_date": None, "HN_1D": 1},
            {"station_code": "ADE4", "measure_date": "31.12.2026", "HN_1D": 1},
            {"station_code": "ADE6", "measure_date": "2026-13-01T00:00:00", "HN_1D": 1},
            {
                "station_code": "ADE5",
                "measure_date": "2026-12-31T00:00:00",
                "HN_1D": "-",
            },
        ]
    )
    assert [(r.code, r.new_snow_cm) for r in imis] == [("ADE2", None), ("ADE5", None)]


def test_fetch_imis_daily_snow_passes_the_period_and_keeps_the_day() -> None:
    """period_in_days goes through; measure_date's date is the day, as given."""
    rows = [
        {
            "station_code": "ADE2",
            "measure_date": "2026-12-31T00:00:00",
            "HS": 78.0,
            "HN_1D": 0.0,
        },
        {
            "station_code": "ADE2",
            "measure_date": "2027-01-01T00:00:00",
            "HS": 80.0,
            "HN_1D": 2.5,
        },
    ]
    with patch(GET, return_value=_response(rows)) as get:
        readings = fetch_imis_daily_snow(7, "https://slf.test/api/")
    assert (
        get.call_args.args[0] == "https://slf.test/api/imis/daily-snow?period_in_days=7"
    )
    assert readings == [
        DailySnowReading(NETWORK_IMIS, "ADE2", dt.date(2026, 12, 31), 0.0, 78.0),
        DailySnowReading(NETWORK_IMIS, "ADE2", dt.date(2027, 1, 1), 2.5, 80.0),
    ]


def test_a_period_slf_does_not_answer_is_refused() -> None:
    """Only 1, 3 and 7 days; anything else is refused before a request."""
    with patch(GET) as get, pytest.raises(ValueError, match="period_in_days"):
        fetch_imis_daily_snow(5, "https://slf.test/api")
    with pytest.raises(ValueError, match="period_in_days"):
        fetch_study_plot_history("4AO0", 2, "https://slf.test/api")
    get.assert_not_called()


def _http_error(status: int) -> MagicMock:
    """Return a mocked response whose raise_for_status raises ``status``."""
    response = MagicMock()
    error = requests.HTTPError(f"{status} Client Error")
    error.response = MagicMock(status_code=status)
    response.raise_for_status.side_effect = error
    return response


def test_fetch_study_plot_history_treats_404_as_no_history() -> None:
    """A listed plot SLF holds no readings for gives nothing, not a failure."""
    with patch(GET, return_value=_http_error(404)):
        assert fetch_study_plot_history("5TH0", 7, "https://slf.test/api") == []


def test_fetch_study_plot_history_raises_on_other_errors() -> None:
    """Anything but 404 still fails the run."""
    with (
        patch(GET, return_value=_http_error(500)),
        pytest.raises(requests.HTTPError),
    ):
        fetch_study_plot_history("4AO0", 7, "https://slf.test/api")


def test_fetch_study_plot_history_parses_a_week_of_mornings() -> None:
    """Seven mornings, each stored as the day before it."""
    rows = [
        {
            "station_code": "4AO0",
            "measure_date": f"2026-12-{day:02d}T06:00:00Z",
            "HS": 50.0 + day,
            "HN_1D": float(day % 3),
            "HNW_1D": None,
        }
        for day in range(26, 32)
    ] + [
        {
            "station_code": "4AO0",
            "measure_date": "2027-01-01T06:00:00Z",
            "HS": 90.0,
            "HN_1D": None,
        },
        {"station_code": "4AO0", "measure_date": "", "HS": 1.0},
    ]
    with patch(GET, return_value=_response(rows)) as get:
        readings = fetch_study_plot_history("4AO0", 7, "https://slf.test/api")
    assert get.call_args.args[0] == (
        "https://slf.test/api/study-plot/station/4AO0/measurements?period_in_days=7"
    )
    assert len(readings) == 7
    assert {r.network for r in readings} == {NETWORK_STUDY_PLOT}
    assert [r.day for r in readings] == [
        dt.date(2026, 12, 25) + dt.timedelta(days=n) for n in range(7)
    ]
    assert readings[-1].new_snow_cm is None
    assert readings[0].snow_depth_cm == 76.0
