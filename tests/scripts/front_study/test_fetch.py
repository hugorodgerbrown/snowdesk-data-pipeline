"""
tests/scripts/front_study/test_fetch.py — The study's Open-Meteo fetch and cache (SNOW-1675).

scripts/front_study/fetch.py asks the historical-forecast API for every
grid point, falls back to the ERA5 archive for a rule variable that comes
back entirely null, records each variable's source in the manifest and
caches each point's response per window and endpoint. No network: every
response here is a fixture under ``fixtures/``.
"""

from __future__ import annotations

import datetime
import json
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from scripts.front_study import fetch
from scripts.front_study.fetch import (
    ARCHIVE,
    HISTORICAL_FORECAST,
    DataFileError,
    FetchError,
    Window,
)
from scripts.front_study.rules import GridPoint

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REPO_ROOT = Path(__file__).resolve().parents[3]

POINTS = [
    GridPoint(1, 46.0, 8.0, "CH", "CH-4115", "inner"),
    GridPoint(2, 46.15, 8.0, "CH", "CH-4116", "inner"),
]
WINDOW = Window(
    window_id="W01",
    start=datetime.datetime(2026, 1, 15, tzinfo=datetime.UTC),
    end=datetime.datetime(2026, 1, 17, tzinfo=datetime.UTC),
    split="calibrate",
    chart_source="DWD",
    exhaustive=True,
    foehn_dates=frozenset(),
)


def _fixture(name: str) -> Any:
    """Return a fixture's parsed JSON."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeResponse:
    """A stand-in for ``requests.Response``."""

    def __init__(self, body: Any, status_code: int = 200) -> None:
        """Hold the body and status."""
        self.body = body
        self.status_code = status_code

    def raise_for_status(self) -> None:
        """Raise nothing: every fixture answers 200."""

    def json(self) -> Any:
        """Return the body."""
        return self.body


class FakeGet:
    """A stand-in for ``requests.get``: one fixture per endpoint, calls recorded."""

    def __init__(self, bodies: dict[str, Any]) -> None:
        """Answer each endpoint's URL with its body."""
        self.bodies = {fetch.ENDPOINTS[name]: body for name, body in bodies.items()}
        self.calls: list[tuple[str, dict[str, str]]] = []

    def __call__(
        self, url: str, params: dict[str, str], timeout: float
    ) -> FakeResponse:
        """Record the call and answer it."""
        self.calls.append((url, params))
        return FakeResponse(self.bodies[url])


# ---------------------------------------------------------------------------
# Requests, pairing and the cache
# ---------------------------------------------------------------------------


def test_a_batch_asks_for_the_grid_variables_in_utc(tmp_path: Path) -> None:
    get = FakeGet({HISTORICAL_FORECAST: _fixture("historical_forecast_batch.json")})
    made = fetch.fetch_points(
        WINDOW, POINTS, HISTORICAL_FORECAST, ["a", "b"], tmp_path, get, delay=0
    )
    assert made == 1
    url, params = get.calls[0]
    assert url == "https://historical-forecast-api.open-meteo.com/v1/forecast"
    assert params["timezone"] == "UTC"
    assert params["latitude"] == "46.0,46.15"
    assert params["longitude"] == "8.0,8.0"
    assert params["hourly"] == "a,b"
    # From two days before the window to its last day.
    assert (params["start_date"], params["end_date"]) == ("2026-01-13", "2026-01-17")


def test_responses_pair_to_points_by_order(tmp_path: Path) -> None:
    get = FakeGet({HISTORICAL_FORECAST: _fixture("historical_forecast_batch.json")})
    fetch.fetch_points(
        WINDOW, POINTS, HISTORICAL_FORECAST, ["a"], tmp_path, get, delay=0
    )
    for point, latitude in ((1, 46.02), (2, 46.14)):
        path = fetch.cache_path(tmp_path, "W01", HISTORICAL_FORECAST, point)
        assert json.loads(path.read_text())["latitude"] == latitude


def test_a_coordinate_mismatch_fails(tmp_path: Path) -> None:
    body = _fixture("historical_forecast_batch.json")
    body[1]["latitude"] = 46.26  # 0.11° from point 2
    get = FakeGet({HISTORICAL_FORECAST: body})
    with pytest.raises(FetchError, match="point 2"):
        fetch.fetch_points(
            WINDOW, POINTS, HISTORICAL_FORECAST, ["a"], tmp_path, get, delay=0
        )


def test_a_short_response_fails(tmp_path: Path) -> None:
    body = _fixture("historical_forecast_batch.json")[:1]
    get = FakeGet({HISTORICAL_FORECAST: body})
    with pytest.raises(FetchError, match="asked for 2 points, got 1"):
        fetch.fetch_points(
            WINDOW, POINTS, HISTORICAL_FORECAST, ["a"], tmp_path, get, delay=0
        )


def test_a_cache_hit_makes_no_request(tmp_path: Path) -> None:
    get = FakeGet({HISTORICAL_FORECAST: _fixture("historical_forecast_batch.json")})
    fetch.fetch_points(
        WINDOW, POINTS, HISTORICAL_FORECAST, ["a"], tmp_path, get, delay=0
    )
    again = FakeGet({})
    made = fetch.fetch_points(
        WINDOW, POINTS, HISTORICAL_FORECAST, ["a"], tmp_path, again, delay=0
    )
    assert made == 0
    assert again.calls == []


# ---------------------------------------------------------------------------
# Reading the cache back
# ---------------------------------------------------------------------------


def _cache_batch(tmp_path: Path) -> None:
    """Cache the two-point historical-forecast fixture for W01."""
    get = FakeGet({HISTORICAL_FORECAST: _fixture("historical_forecast_batch.json")})
    fetch.fetch_points(
        WINDOW, POINTS, HISTORICAL_FORECAST, ["a"], tmp_path, get, delay=0
    )


def test_hours_are_keyed_by_utc_time(tmp_path: Path) -> None:
    _cache_batch(tmp_path)
    sources = dict.fromkeys(fetch.RULE_VARIABLES, HISTORICAL_FORECAST)
    hours = fetch.load_hours(WINDOW, POINTS, tmp_path, sources)
    midnight = datetime.datetime(2026, 1, 13, tzinfo=datetime.UTC)
    assert sorted(hours[1]) == [
        midnight + datetime.timedelta(hours=h) for h in range(3)
    ]
    first = hours[1][midnight]
    assert first.freezing_level_height == 1800.0
    assert first.wind_direction_700hpa == 270.0
    assert first.temperature_850hpa == -2.0


def test_a_null_or_short_series_reads_as_none(tmp_path: Path) -> None:
    _cache_batch(tmp_path)
    sources = dict.fromkeys(fetch.RULE_VARIABLES, HISTORICAL_FORECAST)
    hours = fetch.load_hours(WINDOW, POINTS, tmp_path, sources)
    two = datetime.datetime(2026, 1, 13, 2, tzinfo=datetime.UTC)
    assert hours[1][two].freezing_level_height is None  # a null
    assert hours[2][two].temperature_850hpa is None  # a short series
    assert hours[2][two].wind_speed_10m is None  # a variable not returned


def test_an_unfetched_point_is_left_out(tmp_path: Path) -> None:
    sources = dict.fromkeys(fetch.RULE_VARIABLES, HISTORICAL_FORECAST)
    assert fetch.load_hours(WINDOW, POINTS, tmp_path, sources) == {}


# ---------------------------------------------------------------------------
# The probe, the archive fallback and the manifest
# ---------------------------------------------------------------------------


def test_the_archive_fallback_is_recorded_in_the_manifest(tmp_path: Path) -> None:
    get = FakeGet(
        {
            HISTORICAL_FORECAST: _fixture("historical_forecast_no_freezing_level.json"),
            ARCHIVE: _fixture("archive_freezing_level.json"),
        }
    )
    sources = fetch.fetch_all([WINDOW], POINTS[:1], tmp_path, get, delay=0)
    assert sources["freezing_level_height"] == ARCHIVE
    assert sources["temperature_850hPa"] == HISTORICAL_FORECAST
    manifest = json.loads((tmp_path / "manifest.json").read_text())
    assert manifest["variables"]["freezing_level_height"] == ARCHIVE
    assert manifest["probe"] == {"window_id": "W01", "point_id": 1}
    assert fetch.read_manifest(tmp_path) == sources
    # The archive is asked only for what it supplies.
    archive_calls = [p for url, p in get.calls if url == fetch.ENDPOINTS[ARCHIVE]]
    assert [p["hourly"] for p in archive_calls] == ["freezing_level_height"]
    # Reading back, the archive's freezing level replaces the forecast's.
    hours = fetch.load_hours(WINDOW, POINTS[:1], tmp_path, sources)
    midnight = datetime.datetime(2026, 1, 13, tzinfo=datetime.UTC)
    assert hours[1][midnight].freezing_level_height == 1650.0
    assert hours[1][midnight].temperature_850hpa == -2.0
    two = midnight + datetime.timedelta(hours=2)
    assert hours[1][two].freezing_level_height == 1550.0  # an hour only the archive has


def test_a_variable_neither_source_supplies_fails_by_name(tmp_path: Path) -> None:
    get = FakeGet(
        {
            HISTORICAL_FORECAST: _fixture("historical_forecast_no_freezing_level.json"),
            ARCHIVE: _fixture("archive_null.json"),
        }
    )
    with pytest.raises(FetchError, match="no source supplies freezing_level_height"):
        fetch.fetch_all([WINDOW], POINTS[:1], tmp_path, get, delay=0)
    assert not (tmp_path / "manifest.json").exists()


def test_no_manifest_says_to_run_the_fetch(tmp_path: Path) -> None:
    with pytest.raises(DataFileError, match="fetch.py"):
        fetch.read_manifest(tmp_path)


def test_a_rate_limit_is_waited_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch.time, "sleep", lambda seconds: None)
    answers = [FakeResponse({}, 429), FakeResponse({"ok": True})]
    body = fetch._get(lambda *a, **k: answers.pop(0), "u", {})
    assert body == {"ok": True}


def test_without_a_key_the_free_tier_is_asked() -> None:
    url, params = fetch.customer_request(
        "https://archive-api.open-meteo.com/v1/archive", {"a": "1"}, ""
    )
    assert url == "https://archive-api.open-meteo.com/v1/archive"
    assert params == {"a": "1"}


def test_a_key_sends_the_request_to_the_paid_tier(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPEN_METEO_API_KEY", "k3y")
    calls: list[tuple[str, dict[str, str]]] = []

    def get(url: str, params: dict[str, str], timeout: float) -> FakeResponse:
        calls.append((url, params))
        return FakeResponse({"ok": True})

    fetch._get(get, fetch.ENDPOINTS[HISTORICAL_FORECAST], {"a": "1"})
    assert calls == [
        (
            "https://customer-historical-forecast-api.open-meteo.com/v1/forecast",
            {"a": "1", "apikey": "k3y"},
        )
    ]


def test_a_failed_request_never_names_the_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OPEN_METEO_API_KEY", "k3y")
    with pytest.raises(fetch.FetchError) as raised:
        fetch._get(lambda *a, **k: FakeResponse({}, 401), "https://x.example/v1", {})
    assert "401" in str(raised.value)
    assert "k3y" not in str(raised.value)


# ---------------------------------------------------------------------------
# The CSV readers
# ---------------------------------------------------------------------------


def test_read_windows_takes_exactly_its_columns(tmp_path: Path) -> None:
    path = tmp_path / "windows.csv"
    path.write_text(
        "window_id,start_utc,end_utc,split,chart_source,exhaustive,foehn_dates\n"
        "W02,2026-02-01T00:00Z,2026-02-03T00:00Z,evaluate,Met Office,yes,"
        "2026-02-01;2026-02-02\n"
        "W01,2026-01-15T00:00,2026-01-17T00:00,calibrate,DWD,no,\n",
        encoding="utf-8",
    )
    first, second = fetch.read_windows(path)
    assert first.window_id == "W01"
    assert first.start.tzinfo is not None
    assert not first.exhaustive
    assert second.foehn_dates == {datetime.date(2026, 2, 1), datetime.date(2026, 2, 2)}
    path.write_text("window_id,start_utc,end_utc,split\n", encoding="utf-8")
    with pytest.raises(DataFileError, match="expected exactly"):
        fetch.read_windows(path)


def test_read_windows_rejects_a_bad_split(tmp_path: Path) -> None:
    path = tmp_path / "windows.csv"
    path.write_text(
        "window_id,start_utc,end_utc,split,chart_source,exhaustive,foehn_dates\n"
        "W01,2026-01-15T00:00Z,2026-01-17T00:00Z,tune,DWD,yes,\n",
        encoding="utf-8",
    )
    with pytest.raises(DataFileError, match="split"):
        fetch.read_windows(path)


def test_read_grid_points_takes_exactly_its_columns(tmp_path: Path) -> None:
    path = tmp_path / "grid_points.csv"
    path.write_text(
        "id,latitude,longitude,country,region_id,band\n"
        "2,46.15,8.0,CH,CH-4116,inner\n1,46.0,8.0,IT,IT-21-VC-01,south\n",
        encoding="utf-8",
    )
    assert [p.id for p in fetch.read_grid_points(path)] == [1, 2]
    path.write_text("id,latitude,longitude\n", encoding="utf-8")
    with pytest.raises(DataFileError):
        fetch.read_grid_points(path)
    with pytest.raises(DataFileError, match="missing"):
        fetch.read_grid_points(tmp_path / "absent.csv")


def test_main_fails_without_its_data(tmp_path: Path) -> None:
    assert fetch.main(["--data-dir", str(tmp_path), "--cache-dir", str(tmp_path)]) == 1


# ---------------------------------------------------------------------------
# Runs without Django
# ---------------------------------------------------------------------------


def test_the_study_imports_with_django_blocked() -> None:
    code = textwrap.dedent(
        """
        import sys

        class Block:
            def find_spec(self, name, path=None, target=None):
                if name == "django" or name.startswith("django."):
                    raise ImportError("django is blocked")
                return None

        sys.meta_path.insert(0, Block())
        import scripts.front_study.fetch
        import scripts.front_study.passages
        import scripts.front_study.rules
        import scripts.front_study.score
        assert not any(m == "django" or m.startswith("django.") for m in sys.modules)
        """
    )
    result = subprocess.run(  # noqa: S603 - the test's own interpreter and code
        [sys.executable, "-c", code],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env={"PATH": "", "PYTHONPATH": str(REPO_ROOT)},
    )
    assert result.returncode == 0, result.stderr
