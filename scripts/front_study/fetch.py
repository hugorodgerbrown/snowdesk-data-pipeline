"""
scripts/front_study/fetch.py — Fetch the storm grid's past hours (SNOW-1675).

For every observation window in ``data/windows.csv``, asks Open-Meteo's
historical-forecast API (``historical-forecast-api.open-meteo.com/v1/forecast``,
the host the ingest backfill uses) for ``GRID_HOURLY_VARIABLES`` at every
point of ``data/grid_points.csv``, in UTC, from ``LEAD_DAYS`` (2) days
before the window starts to the day it ends: the rules look back 24 hours
and the rain share 12.

* **Probe.** One point and the first window are fetched first. A rule
  variable that comes back entirely null there is taken from the ERA5
  archive (``archive-api.open-meteo.com/v1/archive``) instead; one neither
  supplies fails the fetch, by name. ``.cache/manifest.json`` records each
  rule variable's source.
* **Batches.** ``BATCH_SIZE`` coordinates a request. Responses pair to the
  points by order; a returned latitude or longitude more than
  ``COORDINATE_TOLERANCE_DEG`` (0.1°) off fails the fetch.
* **Cache.** Each point's response is kept per window, point and endpoint
  under ``.cache/`` (gitignored); a cached point is never asked again, so
  an interrupted run resumes where it stopped.

``load_hours`` reads the cache back for ``score.py``: ``parse_grid_forecast``
gives a ``GridHour`` per hour, ``None`` for each variable missing, keyed by
UTC datetime; each archive-sourced variable replaces the forecast's.

It calls ``requests`` directly and never imports ``apps.ingest.sources``
or ``apps.ingest.public``: ``apps.ingest.conf`` reads Django settings, and
the study runs without Django.

Also the readers of the study's CSV inputs, each of which must carry
exactly its named columns: ``read_windows`` and ``read_grid_points``.

Run::

    uv run python scripts/front_study/fetch.py
    uv run python scripts/front_study/fetch.py --window W01
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import datetime
import json
import logging
import os
import sys
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Imported after the repo root joins sys.path, so the script runs from a file.
from apps.ingest.normalise.weather import (  # noqa: E402
    GRID_HOURLY_VARIABLES,
    GridHour,
    parse_grid_forecast,
)
from scripts.front_study.rules import GridPoint  # noqa: E402

logger = logging.getLogger(__name__)

STUDY_DIR = Path(__file__).resolve().parent
DATA_DIR = STUDY_DIR / "data"
CACHE_DIR = STUDY_DIR / ".cache"

HISTORICAL_FORECAST = "historical-forecast"
ARCHIVE = "archive"
ENDPOINTS: dict[str, str] = {
    HISTORICAL_FORECAST: "https://historical-forecast-api.open-meteo.com/v1/forecast",
    ARCHIVE: "https://archive-api.open-meteo.com/v1/archive",
}

# The variables the rules read, as Open-Meteo names them.
RULE_VARIABLES: tuple[str, ...] = (
    "freezing_level_height",
    "wind_direction_700hPa",
    "wind_speed_700hPa",
    "temperature_850hPa",
    "precipitation",
    "snowfall",
)

# Days fetched before each window starts: the rules look back 24 hours.
LEAD_DAYS = 2

# Coordinates per request.
BATCH_SIZE = 50

# How far a returned coordinate may sit from the one asked for, in degrees.
COORDINATE_TOLERANCE_DEG = 0.1

REQUEST_TIMEOUT = 60  # seconds

# Seconds between requests, and the wait after a 429, courteous to the
# free tier.
REQUEST_DELAY = 1.0
RATE_LIMIT_WAIT = 65.0
RATE_LIMIT_ATTEMPTS = 5

WINDOW_COLUMNS: tuple[str, ...] = (
    "window_id",
    "start_utc",
    "end_utc",
    "split",
    "chart_source",
    "exhaustive",
    "foehn_dates",
)
GRID_POINT_COLUMNS: tuple[str, ...] = (
    "id",
    "latitude",
    "longitude",
    "country",
    "region_id",
    "band",
)
SPLITS: tuple[str, ...] = ("calibrate", "evaluate")
YES_NO: tuple[str, ...] = ("yes", "no")


class FetchError(Exception):
    """The fetch cannot go on: a variable no source supplies, or a mismatch."""


class DataFileError(Exception):
    """A data file is missing, has the wrong columns, or holds a bad value."""


@dataclass(frozen=True)
class Window:
    """One observation window, checked by hand against the charts."""

    window_id: str
    start: datetime.datetime
    end: datetime.datetime
    split: str
    chart_source: str
    exhaustive: bool
    foehn_dates: frozenset[datetime.date]

    def contains(self, at: datetime.datetime) -> bool:
        """Return whether ``at`` falls in the window, both ends included."""
        return self.start <= at <= self.end

    def fetch_dates(self) -> tuple[datetime.date, datetime.date]:
        """Return the first and last UTC day to fetch."""
        return (
            self.start.date() - datetime.timedelta(days=LEAD_DAYS),
            self.end.date(),
        )


# ---------------------------------------------------------------------------
# The CSV inputs
# ---------------------------------------------------------------------------


def parse_utc(value: str) -> datetime.datetime:
    """Return an ISO-8601 time as an aware UTC datetime; a naive one is UTC.

    Args:
        value: Such as ``2026-01-14T06:00Z`` or ``2026-01-14T06:00+00:00``.

    Returns:
        The time in UTC.

    """
    parsed = datetime.datetime.fromisoformat(value.strip())
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=datetime.UTC)
    return parsed.astimezone(datetime.UTC)


def read_rows(path: Path, columns: Sequence[str]) -> list[dict[str, str]]:
    """Return a CSV file's rows, after checking it has exactly ``columns``.

    Args:
        path: The file.
        columns: Its columns, in order.

    Returns:
        Each row as ``{column: value}``.

    Raises:
        DataFileError: The file is missing or its header differs.

    """
    if not path.exists():
        raise DataFileError(f"{path} is missing")
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        header = tuple(reader.fieldnames or ())
        if header != tuple(columns):
            raise DataFileError(
                f"{path.name} has columns {','.join(header)}; "
                f"expected exactly {','.join(columns)}"
            )
        return [dict(row) for row in reader]


def read_windows(path: Path) -> list[Window]:
    """Return the observation windows in ``windows.csv``, earliest first.

    Args:
        path: The file.

    Returns:
        The windows.

    Raises:
        DataFileError: A missing file, wrong columns or a bad value.

    """
    windows: list[Window] = []
    for row in read_rows(path, WINDOW_COLUMNS):
        try:
            window = Window(
                window_id=row["window_id"].strip(),
                start=parse_utc(row["start_utc"]),
                end=parse_utc(row["end_utc"]),
                split=row["split"].strip(),
                chart_source=row["chart_source"].strip(),
                exhaustive=row["exhaustive"].strip() == "yes",
                foehn_dates=frozenset(
                    datetime.date.fromisoformat(day.strip())
                    for day in row["foehn_dates"].split(";")
                    if day.strip()
                ),
            )
        except ValueError as exc:
            raise DataFileError(f"{path.name} row {row}: {exc}") from exc
        if window.split not in SPLITS:
            raise DataFileError(f"window {window.window_id}: split {window.split!r}")
        if row["exhaustive"].strip() not in YES_NO:
            raise DataFileError(f"window {window.window_id}: exhaustive must be yes/no")
        if window.end <= window.start:
            raise DataFileError(f"window {window.window_id} ends before it starts")
        windows.append(window)
    return sorted(windows, key=lambda w: (w.start, w.window_id))


def read_grid_points(path: Path) -> list[GridPoint]:
    """Return the storm-grid points in ``grid_points.csv``, by id.

    Args:
        path: The file.

    Returns:
        The points.

    Raises:
        DataFileError: A missing file, wrong columns or a bad value.

    """
    points: list[GridPoint] = []
    for row in read_rows(path, GRID_POINT_COLUMNS):
        try:
            points.append(
                GridPoint(
                    id=int(row["id"]),
                    latitude=float(row["latitude"]),
                    longitude=float(row["longitude"]),
                    country=row["country"].strip(),
                    region_id=row["region_id"].strip(),
                    band=row["band"].strip(),
                )
            )
        except ValueError as exc:
            raise DataFileError(f"{path.name} row {row}: {exc}") from exc
    return sorted(points, key=lambda point: point.id)


# ---------------------------------------------------------------------------
# Requests and the cache
# ---------------------------------------------------------------------------

Getter = Callable[..., Any]


def cache_path(cache_dir: Path, window_id: str, endpoint: str, point_id: int) -> Path:
    """Return where one point's response for one window and endpoint is kept."""
    return cache_dir / window_id / endpoint / f"{point_id}.json"


def request_params(
    endpoint: str,
    batch: Sequence[GridPoint],
    variables: Sequence[str],
    dates: tuple[datetime.date, datetime.date],
) -> dict[str, str]:
    """Return one request's query parameters.

    Args:
        endpoint: ``HISTORICAL_FORECAST`` or ``ARCHIVE``.
        batch: The points asked for, in order.
        variables: The hourly variables.
        dates: The first and last UTC day.

    Returns:
        The parameters, coordinates as comma-separated lists.

    """
    return {
        "latitude": ",".join(str(point.latitude) for point in batch),
        "longitude": ",".join(str(point.longitude) for point in batch),
        "hourly": ",".join(variables),
        "start_date": dates[0].isoformat(),
        "end_date": dates[1].isoformat(),
        "timezone": "UTC",
    }


def customer_request(
    url: str, params: Mapping[str, str], api_key: str
) -> tuple[str, dict[str, str]]:
    """Return the paid-tier form of a request when a key is given.

    Open-Meteo's paid tier serves the same paths from ``customer-``
    hostnames and wants the key as the ``apikey`` parameter. Without a key
    the free request is returned unchanged.

    Args:
        url: The free-tier endpoint.
        params: The query parameters.
        api_key: The paid-tier key, or ``""``.

    Returns:
        The URL and parameters to send.

    """
    if not api_key:
        return url, dict(params)
    scheme, _, rest = url.partition("://")
    return f"{scheme}://customer-{rest}", {**params, "apikey": api_key}


def _get(get: Getter, url: str, params: Mapping[str, str]) -> Any:
    """Return one request's JSON, waiting out a rate limit a few times.

    With ``OPEN_METEO_API_KEY`` in the environment the request goes to the
    paid tier. The key is never logged: a failed request is reported by
    its status alone, since the URL would carry it.
    """
    url, params = customer_request(
        url, params, os.environ.get("OPEN_METEO_API_KEY", "")
    )
    for attempt in range(1, RATE_LIMIT_ATTEMPTS + 1):
        response = get(url, params=params, timeout=REQUEST_TIMEOUT)
        if response.status_code == 429 and attempt < RATE_LIMIT_ATTEMPTS:
            logger.warning("Rate limited; waiting %.0f s", RATE_LIMIT_WAIT)
            time.sleep(RATE_LIMIT_WAIT)
            continue
        if response.status_code >= 400:
            raise FetchError(f"Open-Meteo answered HTTP {response.status_code}")
        return response.json()
    raise FetchError("still rate limited")  # pragma: no cover - loop returns


def pair_responses(batch: Sequence[GridPoint], body: Any) -> list[dict[str, Any]]:
    """Return a batch response's locations, paired to the points by order.

    Args:
        batch: The points asked for, in order.
        body: The parsed JSON: a list of locations, or one for one point.

    Returns:
        One location object per point.

    Raises:
        FetchError: The count differs, or a location lies more than
            ``COORDINATE_TOLERANCE_DEG`` from its point.

    """
    locations = body if isinstance(body, list) else [body]
    if len(locations) != len(batch):
        raise FetchError(f"asked for {len(batch)} points, got {len(locations)}")
    for point, location in zip(batch, locations, strict=True):
        lat, lon = location.get("latitude"), location.get("longitude")
        if (
            lat is None
            or lon is None
            or abs(float(lat) - point.latitude) > COORDINATE_TOLERANCE_DEG
            or abs(float(lon) - point.longitude) > COORDINATE_TOLERANCE_DEG
        ):
            raise FetchError(
                f"point {point.id} at ({point.latitude}, {point.longitude}) "
                f"came back at ({lat}, {lon})"
            )
    return list(locations)


def fetch_points(
    window: Window,
    points: Sequence[GridPoint],
    endpoint: str,
    variables: Sequence[str],
    cache_dir: Path,
    get: Getter = requests.get,
    delay: float = REQUEST_DELAY,
) -> int:
    """Fetch and cache every point's hours for one window from one endpoint.

    Args:
        window: The window.
        points: The points.
        endpoint: ``HISTORICAL_FORECAST`` or ``ARCHIVE``.
        variables: The hourly variables to ask for.
        cache_dir: The cache's root.
        get: ``requests.get``, or a stand-in.
        delay: Seconds to wait between requests.

    Returns:
        How many requests were made: none when every point is cached.

    """
    missing = [
        point
        for point in points
        if not cache_path(cache_dir, window.window_id, endpoint, point.id).exists()
    ]
    requests_made = 0
    for start in range(0, len(missing), BATCH_SIZE):
        batch = missing[start : start + BATCH_SIZE]
        if requests_made and delay:
            time.sleep(delay)
        body = _get(
            get,
            ENDPOINTS[endpoint],
            request_params(endpoint, batch, variables, window.fetch_dates()),
        )
        requests_made += 1
        for point, location in zip(batch, pair_responses(batch, body), strict=True):
            path = cache_path(cache_dir, window.window_id, endpoint, point.id)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(location), encoding="utf-8")
        logger.info(
            "%s %s: %d/%d points",
            window.window_id,
            endpoint,
            min(start + BATCH_SIZE, len(missing)),
            len(missing),
        )
    return requests_made


def _all_null(payload: Mapping[str, Any], variable: str) -> bool:
    """Return whether a response's series for ``variable`` holds no value."""
    series = (payload.get("hourly") or {}).get(variable)
    return not series or all(value is None for value in series)


def probe_sources(
    window: Window,
    point: GridPoint,
    cache_dir: Path,
    get: Getter = requests.get,
) -> dict[str, str]:
    """Return each rule variable's source, from one point's first window.

    Args:
        window: The first window.
        point: The probe point.
        cache_dir: The cache's root.
        get: ``requests.get``, or a stand-in.

    Returns:
        ``{rule variable: endpoint}``.

    Raises:
        FetchError: A rule variable neither endpoint supplies, by name.

    """
    fetch_points(
        window,
        [point],
        HISTORICAL_FORECAST,
        GRID_HOURLY_VARIABLES.split(","),
        cache_dir,
        get,
    )
    forecast = _read_json(
        cache_path(cache_dir, window.window_id, HISTORICAL_FORECAST, point.id)
    )
    sources = {
        variable: HISTORICAL_FORECAST
        for variable in RULE_VARIABLES
        if not _all_null(forecast, variable)
    }
    fallback = [variable for variable in RULE_VARIABLES if variable not in sources]
    if fallback:
        logger.warning("No %s in the historical forecast; trying the archive", fallback)
        fetch_points(window, [point], ARCHIVE, fallback, cache_dir, get)
        archive = _read_json(cache_path(cache_dir, window.window_id, ARCHIVE, point.id))
        missing = [variable for variable in fallback if _all_null(archive, variable)]
        if missing:
            raise FetchError(f"no source supplies {', '.join(missing)}")
        sources.update(dict.fromkeys(fallback, ARCHIVE))
    return {variable: sources[variable] for variable in RULE_VARIABLES}


def _read_json(path: Path) -> dict[str, Any]:
    """Return one cached response."""
    payload: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return payload


def write_manifest(
    cache_dir: Path, sources: Mapping[str, str], probe: tuple[str, int]
) -> Path:
    """Write ``manifest.json``: each rule variable's source and the probe.

    Args:
        cache_dir: The cache's root.
        sources: ``{rule variable: endpoint}``.
        probe: The probe's window id and point id.

    Returns:
        The manifest's path.

    """
    path = cache_dir / "manifest.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest = {
        "variables": {variable: sources[variable] for variable in RULE_VARIABLES},
        "endpoints": {name: ENDPOINTS[name] for name in sorted(set(sources.values()))},
        "probe": {"window_id": probe[0], "point_id": probe[1]},
    }
    path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return path


def read_manifest(cache_dir: Path) -> dict[str, str]:
    """Return each rule variable's source from ``manifest.json``.

    Raises:
        DataFileError: There is no manifest: ``fetch.py`` has not run.

    """
    path = cache_dir / "manifest.json"
    if not path.exists():
        raise DataFileError(f"{path} is missing; run scripts/front_study/fetch.py")
    sources: dict[str, str] = json.loads(path.read_text(encoding="utf-8"))["variables"]
    return sources


def fetch_all(
    windows: Sequence[Window],
    points: Sequence[GridPoint],
    cache_dir: Path,
    get: Getter = requests.get,
    delay: float = REQUEST_DELAY,
) -> dict[str, str]:
    """Probe the sources, write the manifest and fetch every window.

    Args:
        windows: The windows to fetch, earliest first.
        points: The grid's points, by id.
        cache_dir: The cache's root.
        get: ``requests.get``, or a stand-in.
        delay: Seconds to wait between requests.

    Returns:
        ``{rule variable: endpoint}``.

    """
    if not windows or not points:
        raise FetchError("nothing to fetch: no windows or no grid points")
    sources = probe_sources(windows[0], points[0], cache_dir, get)
    write_manifest(cache_dir, sources, (windows[0].window_id, points[0].id))
    archived = [variable for variable in RULE_VARIABLES if sources[variable] == ARCHIVE]
    for window in windows:
        fetch_points(
            window,
            points,
            HISTORICAL_FORECAST,
            GRID_HOURLY_VARIABLES.split(","),
            cache_dir,
            get,
            delay,
        )
        if archived:
            fetch_points(window, points, ARCHIVE, archived, cache_dir, get, delay)
    return sources


# ---------------------------------------------------------------------------
# Reading the cache back
# ---------------------------------------------------------------------------


def _attribute(variable: str) -> str:
    """Return the ``GridHour`` attribute an Open-Meteo variable fills."""
    return variable.replace("hPa", "hpa")


def load_hours(
    window: Window,
    points: Iterable[GridPoint],
    cache_dir: Path,
    sources: Mapping[str, str],
) -> dict[int, dict[datetime.datetime, GridHour]]:
    """Return every cached point's hours for one window, keyed by UTC time.

    A point with no cached forecast is left out: its steps go unevaluated.

    Args:
        window: The window.
        points: The grid's points.
        cache_dir: The cache's root.
        sources: ``{rule variable: endpoint}``, from the manifest.

    Returns:
        ``{point: {UTC time: GridHour}}``.

    """
    archived = [
        variable for variable in RULE_VARIABLES if sources.get(variable) == ARCHIVE
    ]
    hours: dict[int, dict[datetime.datetime, GridHour]] = {}
    absent = 0
    for point in points:
        path = cache_path(cache_dir, window.window_id, HISTORICAL_FORECAST, point.id)
        if not path.exists():
            absent += 1
            continue
        series = {hour.time: hour for hour in parse_grid_forecast(_read_json(path))}
        if archived:
            series = _overlay_archive(
                series,
                cache_path(cache_dir, window.window_id, ARCHIVE, point.id),
                archived,
            )
        hours[point.id] = series
    if absent:
        logger.warning("%s: %d points not fetched", window.window_id, absent)
    return hours


def _overlay_archive(
    series: dict[datetime.datetime, GridHour], path: Path, variables: Sequence[str]
) -> dict[datetime.datetime, GridHour]:
    """Return the hours with each archive-sourced variable taken from the archive."""
    attributes = [_attribute(variable) for variable in variables]
    archive = (
        {hour.time: hour for hour in parse_grid_forecast(_read_json(path))}
        if path.exists()
        else {}
    )
    merged: dict[datetime.datetime, GridHour] = {}
    for at in sorted(set(series) | set(archive)):
        base = series.get(at) or GridHour(time=at)
        source = archive.get(at)
        values: dict[str, Any] = {
            attribute: None if source is None else getattr(source, attribute)
            for attribute in attributes
        }
        merged[at] = dataclasses.replace(base, **values)
    return merged


def main(argv: Sequence[str] | None = None) -> int:
    """Fetch every window, or the one asked for; return the exit status."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--window", help="Fetch only this window_id.")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--cache-dir", type=Path, default=CACHE_DIR)
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s"
    )
    try:
        windows = read_windows(args.data_dir / "windows.csv")
        points = read_grid_points(args.data_dir / "grid_points.csv")
        if args.window:
            windows = [w for w in windows if w.window_id == args.window]
            if not windows:
                raise DataFileError(f"no window {args.window}")
        sources = fetch_all(windows, points, args.cache_dir)
    except (DataFileError, FetchError, requests.RequestException) as exc:
        logger.error("fetch failed: %s", exc)
        return 1
    logger.info("Sources: %s", sources)
    return 0


if __name__ == "__main__":
    sys.exit(main())
