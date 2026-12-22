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

from apps.ingest.public import SnowStationReading, fetch_snow_stations
from apps.ingest.sources.slf_stations import (
    DEFAULT_BASE_URL,
    NETWORK_IMIS,
    NETWORK_STUDY_PLOT,
    base_url,
    latest_depths,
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
