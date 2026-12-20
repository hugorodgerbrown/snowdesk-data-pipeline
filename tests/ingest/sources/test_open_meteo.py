"""
tests/ingest/sources/test_open_meteo.py — Tests for Open-Meteo addressing.

Covers the two addressing helpers in ``apps.ingest.sources.open_meteo``
(SNOW-577), moved from ``apps.locations`` by SNOW-1249:

  - request_url: elevation resolves against ``OPEN_METEO_API_BASE_URL``,
    and a ``base_url`` override wins.
  - with_api_key: the key is appended only when the operator has moved the
    host off its free default (SNOW-579).

SNOW-762 stripped the weather app, so the forecast and archive endpoints
this module used to address are gone with it; elevation is what remains.

Pure functions over settings — no HTTP, no database.
"""

from __future__ import annotations

from datetime import date
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from django.test import override_settings

from apps.ingest.sources import open_meteo


class TestRequestUrl:
    """request_url resolves each endpoint against the right configured host."""

    @override_settings(
        OPEN_METEO_API_BASE_URL="https://api.example/v1",
    )
    def test_elevation_uses_api_host(self) -> None:
        """Elevation is served from the main API host."""
        assert (
            open_meteo.request_url(open_meteo.ELEVATION)
            == "https://api.example/v1/elevation"
        )

    @override_settings(
        OPEN_METEO_API_BASE_URL="https://api.example/v1",
    )
    def test_base_url_override_wins(self) -> None:
        """An explicit base_url beats the configured host."""
        mirror = "http://localhost:8000/dev/openmeteo-mirror/v1"
        assert (
            open_meteo.request_url(open_meteo.ELEVATION, mirror)
            == f"{mirror}/elevation"
        )


class TestWithApiKey:
    """with_api_key appends the key only for configured customer hosts."""

    CUSTOMER_API = "https://customer-api.example/v1"

    @override_settings(
        OPEN_METEO_API_KEY="sk-test",
        OPEN_METEO_API_BASE_URL=CUSTOMER_API,
    )
    def test_appends_key_for_a_customer_host(self) -> None:
        """A request to the configured customer host carries the key."""
        assert open_meteo.with_api_key(
            {"latitude": "46.0"}, f"{self.CUSTOMER_API}/elevation"
        ) == {"latitude": "46.0", "apikey": "sk-test"}

    @override_settings(OPEN_METEO_API_KEY="sk-test")
    def test_no_key_for_a_free_host(self) -> None:
        """With the shipped defaults every host is free, so no key is sent."""
        params = {"latitude": "46.0"}
        for endpoint in (open_meteo.ELEVATION,):
            url = open_meteo.request_url(endpoint)
            assert open_meteo.with_api_key(params, url) is params

    @override_settings(
        OPEN_METEO_API_KEY="sk-test",
        OPEN_METEO_API_BASE_URL=CUSTOMER_API,
    )
    def test_no_key_for_the_dev_mirror(self) -> None:
        """A mirror host is in neither set, so it never sees the key."""
        params = {"latitude": "46.0"}
        mirror = "http://localhost:8000/dev/openmeteo-mirror/v1/forecast"
        assert open_meteo.with_api_key(params, mirror) is params

    @override_settings(
        OPEN_METEO_API_KEY="",
        OPEN_METEO_API_BASE_URL=CUSTOMER_API,
    )
    def test_no_key_when_none_configured(self) -> None:
        """A customer host without a key configured still sends nothing."""
        params = {"latitude": "46.0"}
        assert (
            open_meteo.with_api_key(params, f"{self.CUSTOMER_API}/elevation") is params
        )

    @override_settings(
        OPEN_METEO_API_KEY="sk-test",
        OPEN_METEO_API_BASE_URL="https://customer-api.example/v1/",
    )
    def test_host_match_ignores_path_and_trailing_slash(self) -> None:
        """Matching is on hostname, so URL cosmetics cannot defeat it."""
        result = open_meteo.with_api_key(
            {"latitude": "46.0"}, "https://customer-api.example/v2/forecast"
        )
        assert result["apikey"] == "sk-test"

    @override_settings(
        OPEN_METEO_API_KEY="sk-test",
        OPEN_METEO_API_BASE_URL=CUSTOMER_API,
    )
    def test_does_not_mutate_the_caller_mapping(self) -> None:
        """The caller's dict is left alone; a new one is returned."""
        params = {"latitude": "46.0"}
        result = open_meteo.with_api_key(params, f"{self.CUSTOMER_API}/elevation")
        assert params == {"latitude": "46.0"}
        assert result is not params


class TestFreeHostnames:
    """FREE_HOSTNAMES must stay in step with the settings defaults."""

    def test_shipped_defaults_are_all_free_hosts(self) -> None:
        """A default that drifted off this list would start leaking the key."""
        assert open_meteo._customer_hostnames() == frozenset()


class TestFetchForecast:
    """fetch_forecast — the one request the live fetch and the backfill share."""

    @override_settings(
        OPEN_METEO_API_BASE_URL="https://api.example/v1",
        OPEN_METEO_HISTORY_BASE_URL="https://history.example/v1",
    )
    def test_sends_the_window_and_the_elevation(self) -> None:
        """The coordinate, the window and the height reach the request."""
        response = MagicMock()
        response.json.return_value = {"daily": {}}
        with patch(
            "apps.ingest.sources.open_meteo.requests.get", return_value=response
        ) as get:
            payload = open_meteo.fetch_forecast(
                46.1, 7.2, 2400.0, date(2026, 1, 10), date(2026, 1, 16)
            )
        assert payload == {"daily": {}}
        url = get.call_args.args[0]
        params = get.call_args.kwargs["params"]
        assert url == "https://api.example/v1/forecast"
        assert params["start_date"] == "2026-01-10"
        assert params["end_date"] == "2026-01-16"
        assert params["elevation"] == "2400.0"
        assert params["timezone"] == "auto"
        assert open_meteo.history_base_url() == "https://history.example/v1"

    def test_a_point_with_no_height_sends_none(self) -> None:
        """No elevation is no parameter, so the forecast is the model cell's."""
        response = MagicMock()
        response.json.return_value = {}
        with patch(
            "apps.ingest.sources.open_meteo.requests.get", return_value=response
        ) as get:
            open_meteo.fetch_forecast(
                46.1,
                7.2,
                None,
                date(2026, 1, 10),
                date(2026, 1, 10),
                base_url="https://mirror.example",
            )
        assert "elevation" not in get.call_args.kwargs["params"]
        assert get.call_args.args[0] == "https://mirror.example/forecast"


class TestFetchElevations:
    """fetch_elevations: many coordinates, a hundred to a request (SNOW-1641)."""

    @staticmethod
    def _answer(*args: Any, **kwargs: Any) -> MagicMock:
        """Answer each request with one height per coordinate asked."""
        count = len(kwargs["params"]["latitude"].split(","))
        response = MagicMock()
        response.json.return_value = {"elevation": [2000.0 + i for i in range(count)]}
        return response

    @override_settings(OPEN_METEO_API_BASE_URL="https://api.example/v1")
    def test_batches_of_one_hundred_in_order(self) -> None:
        """250 coordinates are three requests of 100, 100 and 50."""
        coordinates = [(46.0 + i / 1000, 7.0 + i / 1000) for i in range(250)]
        paced = MagicMock()
        with patch(
            "apps.ingest.sources.open_meteo.requests.get", side_effect=self._answer
        ) as get:
            heights = open_meteo.fetch_elevations(coordinates, before_request=paced)
        sizes = [
            len(call.kwargs["params"]["latitude"].split(","))
            for call in get.call_args_list
        ]
        assert sizes == [100, 100, 50]
        assert paced.call_count == 3
        assert get.call_args_list[0].args[0] == "https://api.example/v1/elevation"
        first = get.call_args_list[0].kwargs["params"]
        assert first["latitude"].split(",")[:2] == ["46.0", "46.001"]
        assert first["longitude"].split(",")[:2] == ["7.0", "7.001"]
        assert len(heights) == 250
        assert heights[:2] == [2000.0, 2001.0]
        assert heights[100] == 2000.0

    def test_no_coordinates_ask_nothing(self) -> None:
        """An empty list costs no request."""
        with patch("apps.ingest.sources.open_meteo.requests.get") as get:
            assert open_meteo.fetch_elevations([]) == []
        get.assert_not_called()

    def test_a_short_answer_is_refused(self) -> None:
        """Heights that do not line up with the coordinates are an error."""
        response = MagicMock()
        response.json.return_value = {"elevation": [2100.0]}
        with (
            patch("apps.ingest.sources.open_meteo.requests.get", return_value=response),
            pytest.raises(ValueError, match="1 heights for 2 coordinates"),
        ):
            open_meteo.fetch_elevations([(46.0, 7.0), (46.1, 7.1)])


class TestFetchGridForecast:
    """fetch_grid_forecast: one grid point's week, in UTC (SNOW-1641)."""

    @override_settings(OPEN_METEO_API_BASE_URL="https://api.example/v1")
    def test_asks_for_the_grid_variables_over_a_week_in_utc(self) -> None:
        """The exact thirteen variables, seven days, UTC, the model, no daily."""
        response = MagicMock()
        response.json.return_value = {"hourly": {}}
        with patch(
            "apps.ingest.sources.open_meteo.requests.get", return_value=response
        ) as get:
            payload = open_meteo.fetch_grid_forecast(46.1234, 7.5678)
        assert payload == {"hourly": {}}
        assert get.call_args.args[0] == "https://api.example/v1/forecast"
        assert get.call_args.kwargs["params"] == {
            "latitude": "46.1234",
            "longitude": "7.5678",
            "hourly": (
                "precipitation,snowfall,temperature_2m,freezing_level_height,"
                "wind_speed_10m,wind_direction_10m,wind_gusts_10m,"
                "wind_speed_700hPa,wind_direction_700hPa,"
                "wind_speed_250hPa,wind_direction_250hPa,"
                "temperature_850hPa,relative_humidity_700hPa"
            ),
            "models": "best_match",
            "forecast_days": "7",
            "past_days": "1",
            "timezone": "UTC",
        }
        assert open_meteo.GRID_FORECAST_MODEL == "best_match"


class TestFetchPreviousRuns:
    """fetch_previous_runs: one point's past runs over a window (SNOW-1646)."""

    PREVIOUS = "https://previous.example/v1"
    CUSTOMER = "https://customer-previous.example/v1"

    def _get(self, **kwargs: Any) -> MagicMock:
        """Call fetch_previous_runs with requests.get patched; return the mock."""
        response = MagicMock()
        response.json.return_value = {"hourly": {}}
        with patch(
            "apps.ingest.sources.open_meteo.requests.get", return_value=response
        ) as get:
            payload = open_meteo.fetch_previous_runs(
                46.1, 7.2, date(2025, 1, 1), date(2025, 1, 31), **kwargs
            )
        assert payload == {"hourly": {}}
        return get

    @override_settings(OPEN_METEO_PREVIOUS_RUNS_BASE_URL=PREVIOUS)
    def test_a_location_asks_in_its_own_time_zone_at_its_height(self) -> None:
        """Lead 0's live variables, six surface variables at leads 1–6."""
        get = self._get(grid=False, elevation=2150.0)
        assert get.call_args.args[0] == f"{self.PREVIOUS}/forecast"
        params = get.call_args.kwargs["params"]
        variables = params.pop("hourly").split(",")
        assert params == {
            "latitude": "46.1",
            "longitude": "7.2",
            "start_date": "2025-01-01",
            "end_date": "2025-01-31",
            "timezone": "auto",
            "elevation": "2150.0",
        }
        assert len(variables) == 43
        assert variables[:7] == open_meteo.HOURLY_VARIABLES.split(",")
        assert "snowfall_previous_day1" in variables
        assert "wind_direction_10m_previous_day6" in variables
        assert not any("previous_day7" in v for v in variables)
        assert not any(v.startswith("freezing_level_height_") for v in variables)

    @override_settings(OPEN_METEO_PREVIOUS_RUNS_BASE_URL=PREVIOUS)
    def test_a_location_with_no_height_sends_none(self) -> None:
        """No elevation known, none sent."""
        get = self._get(grid=False)
        assert "elevation" not in get.call_args.kwargs["params"]

    @override_settings(OPEN_METEO_PREVIOUS_RUNS_BASE_URL=PREVIOUS)
    def test_a_grid_point_asks_in_utc_from_the_grid_model(self) -> None:
        """Lead 0 carries the pressure-level winds; no leads ask for them."""
        get = self._get(grid=True, elevation=2150.0)
        params = get.call_args.kwargs["params"]
        variables = params.pop("hourly").split(",")
        assert params == {
            "latitude": "46.1",
            "longitude": "7.2",
            "start_date": "2025-01-01",
            "end_date": "2025-01-31",
            "models": "best_match",
            "timezone": "UTC",
        }
        assert len(variables) == 47
        # SNOW-1691: the daily summary's eleven, pinned on their own rather
        # than sliced from the live list, which now asks thirteen.
        assert variables[:11] == [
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
        assert not any("hPa_previous" in v for v in variables)

    @override_settings(
        OPEN_METEO_API_KEY="sk-test",
        OPEN_METEO_PREVIOUS_RUNS_BASE_URL=CUSTOMER,
    )
    def test_the_key_goes_to_the_customer_host(self) -> None:
        """A previous-runs host moved off its free default gets the key."""
        get = self._get(grid=False)
        assert get.call_args.kwargs["params"]["apikey"] == "sk-test"

    @override_settings(
        OPEN_METEO_API_KEY="sk-test",
        OPEN_METEO_API_BASE_URL="https://customer-api.example/v1",
    )
    def test_the_key_stays_off_the_free_previous_runs_host(self) -> None:
        """Only the forecast host moved: the free previous-runs host gets none."""
        get = self._get(grid=False)
        assert get.call_args.args[0] == (
            "https://previous-runs-api.open-meteo.com/v1/forecast"
        )
        assert "apikey" not in get.call_args.kwargs["params"]
