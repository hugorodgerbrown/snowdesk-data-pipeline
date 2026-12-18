"""
apps/weather_site/services/story.py — one weather grid run, summarised (SNOW-1690).

``load_story`` reads one grid run — every grid point's live ``ForecastRecord``
for the run's seven days — and that run's ``StormCandidate`` rows, and
reduces them to what the page draws and the narrative rules read:

* per point, its position, its climate band and each day's snowfall (the
  map);
* per climate band and day (SNOW-1690), a ``DaySummary``: the middle and
  top-tenth snowfall, the share of points forecast ``STORM_POINT_SNOW_CM``
  or more, the median lowest freezing level, overnight low and gusts, the
  median high and highest freezing level (SNOW-1664), and the share of
  points where it rains;
* per band, the week's total at each point (middle and top tenth), and
  the storms that fell on it;
* every storm in the run, once, in the order the page names them.

**Bands, not countries** (SNOW-1690). A point's band is its avalanche
region's (``apps.weather.services.climate_bands``), found for every point
at once with ``regions_for_points``. A point outside every region is in no
band and in no card, though it is still on the map. Storms are still found
per country; a storm **falls on** a band when, on one of its own days, a
point of its own country in that band is forecast ``STORM_POINT_SNOW_CM``
or more. Snow in another country, or outside the storm's days, never
attaches it, so two countries' storms on one band are told as what they
are, and a storm spanning two bands is still one storm in ``Story.storms``.

A run counts as complete when its lead-1 records cover ``COMPLETE_SHARE``
of the grid. The page defaults to the latest complete run, so a run still
landing (the 05:30 UTC fetch takes a while) never shows half-filled. An
asked-for run is shown whatever its state. Missing values are left out of
every median and share; a day with no records has ``points == 0``.

``cached_story`` keeps a run's story in the cache (SNOW-1661). Its key
carries the run's record and storm counts and their newest change, and the
newest run, so a fetch, a detector run or a new run each build it afresh.
Its version prefix changes whenever ``DaySummary`` or ``Wind`` does, so a
story pickled before the change is never read back.

**Each day's wind** is the speed-weighted mean 700 hPa wind over the points
forecast ``STORM_POINT_SNOW_CM`` or more that day, the points the storm
detector reads for its steering wind, when there are at least
``SNOWING_MIN_POINTS`` of them; otherwise over the whole grid. ``Wind.over``
says which, so the page can say where it was measured (a grid-wide mean
read as the storm's wind, Hugo, 18 Dec 2026).
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field

from django.conf import settings
from django.core.cache import cache
from django.db.models import Count, Max

from apps.regions.services.point_match import regions_for_points
from apps.weather.models import ForecastRecord, GridPoint, StormCandidate
from apps.weather.services import climate_bands

logger = logging.getLogger(__name__)

# The share of grid points a run's lead-1 records must cover to count as
# complete.
COMPLETE_SHARE = 0.9

# How many days the story tells, from the run's own day.
DAYS = 7

# How long a run's story is kept. The key changes whenever the run's data
# does, so this only bounds how long an unread entry lingers.
STORY_CACHE_SECONDS = 60 * 60 * 24

# How many earlier runs the arrows can step back through.
MAX_RUNS = 60

# A day "rains" at a point with this much rain or more, when its lowest
# freezing level is above the point.
RAIN_MM = 1.0

# A day's wind is measured over its snowing points when at least this many
# grid points are forecast STORM_POINT_SNOW_CM or more; else over the grid.
SNOWING_MIN_POINTS = 10

# Switzerland's storm comes first on a tie.
HOME_COUNTRY = "CH"

COUNTRY_NAMES: dict[str, str] = {
    "AT": "Austria",
    "CH": "Switzerland",
    "DE": "Germany",
    "FR": "France",
    "IT": "Italy",
    "LI": "Liechtenstein",
    "SI": "Slovenia",
}


@dataclass(frozen=True)
class Point:
    """One grid point: where it is, and its climate band (None: in no region)."""

    latitude: float
    longitude: float
    elevation_m: float
    country: str
    band: str | None = None


@dataclass(frozen=True)
class Wind:
    """A day's prevailing wind at 700 hPa (about 3,000 m).

    ``direction_deg`` is where it blows from, as forecast records store it.
    ``over`` is where it was measured: ``"snow"``, the points forecast
    ``STORM_POINT_SNOW_CM`` or more that day, or ``"grid"``, every point.
    """

    direction_deg: float
    speed_kmh: float
    over: str = "grid"

    @property
    def downwind_deg(self) -> float:
        """Return the bearing it blows towards, for an arrow along the flow."""
        return (self.direction_deg + 180) % 360


def prevailing_wind(samples: Iterable[tuple[float, float]]) -> Wind | None:
    """Return the vector mean of ``(direction_deg, speed_kmh)`` samples.

    Speeds weight the directions, so a calm point barely counts; opposite
    winds cancel rather than averaging to a direction nobody had.

    Args:
        samples: Each point's 700 hPa wind: from-direction and speed.

    Returns:
        The mean wind, or None with no samples.

    """
    east = north = 0.0
    count = 0
    for direction, speed in samples:
        rad = math.radians(direction)
        east += speed * math.sin(rad)
        north += speed * math.cos(rad)
        count += 1
    if not count:
        return None
    east, north = east / count, north / count
    direction = math.degrees(math.atan2(east, north)) % 360
    return Wind(
        direction_deg=round(direction, 1), speed_kmh=round(math.hypot(east, north), 1)
    )


@dataclass(frozen=True)
class DaySummary:
    """One climate band's day: what the narrative reads.

    Snow figures are in cm, levels in metres, temperatures in °C, gusts in
    km/h. ``None`` means no point had the figure. ``snowing_share`` is the
    share of points with a snowfall reading forecast
    ``STORM_POINT_SNOW_CM`` or more.
    """

    day: dt.date
    points: int
    snow_mid: float | None
    snow_top: float | None
    freezing_m: float | None
    temperature_c: float | None
    gust_kmh: float | None
    rain_share: float
    temperature_max_c: float | None = None
    freezing_max_m: float | None = None
    snowing_share: float | None = None


@dataclass
class BandStory:
    """One climate band's seven days in one run, and the storms that fell on it.

    ``total_mid`` and ``total_top`` are the middle and top tenth of each
    point's snow over the run's days.
    """

    band: str
    name: str
    days: list[DaySummary]
    storms: list[StormCandidate] = field(default_factory=list)
    total_mid: float | None = None
    total_top: float | None = None

    @property
    def storm(self) -> StormCandidate | None:
        """Return the earliest storm that fell on the band, or None."""
        return self.storms[0] if self.storms else None


@dataclass
class Story:
    """One run, ready for the page."""

    run: dt.date | None
    runs: list[dt.date]
    days: list[dt.date]
    points: dict[int, Point]
    snow: dict[dt.date, dict[int, float]]
    bands: list[BandStory]
    storms: list[StormCandidate] = field(default_factory=list)
    wind: dict[dt.date, Wind] = field(default_factory=dict)

    @property
    def lead(self) -> StormCandidate | None:
        """Return the run's first storm, or None."""
        return self.storms[0] if self.storms else None

    @property
    def region_days(self) -> dict[str, set[dt.date]]:
        """Return each storm region's code and the days of the storms that name it."""
        found: dict[str, set[dt.date]] = defaultdict(set)
        for candidate in self.storms:
            days = _storm_days(candidate)
            for region in candidate.regions or []:
                if region.get("region_id"):
                    found[str(region["region_id"])].update(days)
        return dict(found)

    def storms_on(self, day: dt.date) -> list[StormCandidate]:
        """Return the storms whose days include ``day``, in title order."""
        return [c for c in self.storms if c.first_day <= day <= c.last_day]

    def opening_day(self) -> dt.date | None:
        """Return the day the map opens on: the first storm day, else tomorrow."""
        if self.lead is not None:
            return self.lead.first_day
        if self.run is None:
            return None
        return self.run + dt.timedelta(days=1)

    def previous_run(self) -> dt.date | None:
        """Return the run before this one, or None."""
        older = [run for run in self.runs if self.run and run < self.run]
        return older[0] if older else None

    def next_run(self) -> dt.date | None:
        """Return the run after this one, or None."""
        newer = [run for run in self.runs if self.run and run > self.run]
        return newer[-1] if newer else None


def _storm_days(candidate: StormCandidate) -> set[dt.date]:
    """Return every day from a storm's first to its last."""
    span = (candidate.last_day - candidate.first_day).days
    return {candidate.first_day + dt.timedelta(days=n) for n in range(span + 1)}


def _storm_order(candidate: StormCandidate) -> tuple[dt.date, int, str]:
    """Sort key: first day, then CH, then country code."""
    return (
        candidate.first_day,
        0 if candidate.country == HOME_COUNTRY else 1,
        candidate.country,
    )


def quantile(values: list[float], q: float) -> float | None:
    """Return the ``q`` quantile of ``values`` by nearest rank, or None.

    Args:
        values: The figures; need not be sorted.
        q: 0.5 for the middle, 0.9 for the top tenth.

    Returns:
        The value at that rank, or None for no values.

    """
    if not values:
        return None
    ordered = sorted(values)
    rank = max(0, math.ceil(q * len(ordered)) - 1)
    return ordered[rank]


def list_runs() -> list[dt.date]:
    """Return the runs that have grid records, newest first."""
    return list(
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.LIVE, grid_point__isnull=False
        )
        .order_by("-forecast_on")
        .values_list("forecast_on", flat=True)
        .distinct()[:MAX_RUNS]
    )


def latest_complete_run() -> dt.date | None:
    """Return the newest run whose lead-1 records cover ``COMPLETE_SHARE`` of the grid.

    Returns:
        The run's day, or None when no run is complete.

    """
    grid = GridPoint.objects.count()
    if not grid:
        return None
    counts = (
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.LIVE,
            grid_point__isnull=False,
            lead_days=1,
        )
        .values("forecast_on")
        .annotate(n=Count("id"))
        .order_by("-forecast_on")[:MAX_RUNS]
    )
    for row in counts:
        if row["n"] >= COMPLETE_SHARE * grid:
            return row["forecast_on"]
    return None


def summarise_day(day: dt.date, rows: list[tuple[Point, ForecastRecord]]) -> DaySummary:
    """Return one band's ``DaySummary`` from its points' records that day.

    Args:
        day: The day.
        rows: Each point with its record for the day.

    Returns:
        The summary; missing values are left out of every figure.

    """
    snow = [r.snowfall_cm for _p, r in rows if r.snowfall_cm is not None]
    freezing = [
        r.freezing_level_min_m for _p, r in rows if r.freezing_level_min_m is not None
    ]
    temps = [r.temperature_min_c for _p, r in rows if r.temperature_min_c is not None]
    gusts = [r.gust_max_kmh for _p, r in rows if r.gust_max_kmh is not None]
    highs = [r.temperature_max_c for _p, r in rows if r.temperature_max_c is not None]
    top_levels = [
        r.freezing_level_max_m for _p, r in rows if r.freezing_level_max_m is not None
    ]
    # Rain needs both readings; a point missing either is left out of the
    # share, not counted as dry.
    judged = [
        r.rain_mm >= RAIN_MM and r.freezing_level_min_m > point.elevation_m
        for point, r in rows
        if r.rain_mm is not None and r.freezing_level_min_m is not None
    ]
    raining = sum(judged)
    threshold = settings.STORM_POINT_SNOW_CM
    snowing = sum(cm >= threshold for cm in snow)
    return DaySummary(
        day=day,
        points=len(rows),
        snow_mid=quantile(snow, 0.5),
        snow_top=quantile(snow, 0.9),
        freezing_m=quantile(freezing, 0.5),
        temperature_c=quantile(temps, 0.5),
        gust_kmh=quantile(gusts, 0.5),
        rain_share=raining / len(judged) if judged else 0.0,
        temperature_max_c=quantile(highs, 0.5),
        freezing_max_m=quantile(top_levels, 0.5),
        snowing_share=snowing / len(snow) if snow else None,
    )


def _week_totals(
    story: BandStory,
    points: dict[int, Point],
    snow: dict[dt.date, dict[int, float]],
) -> None:
    """Fill a band's week totals, the middle and top tenth of its points', in place.

    Args:
        story: The band.
        points: Every grid point by pk.
        snow: Each day's snowfall by point pk.

    """
    totals: dict[int, float] = defaultdict(float)
    for by_point in snow.values():
        for pk, cm in by_point.items():
            if points[pk].band == story.band:
                totals[pk] += cm
    values = list(totals.values())
    story.total_mid = quantile(values, 0.5)
    story.total_top = quantile(values, 0.9)


def _bands_by_point(grid_points: dict[int, GridPoint]) -> dict[int, str | None]:
    """Return each grid point's climate band, from its avalanche region.

    One lookup for every point (``regions_for_points`` reads the regions
    once), not a query per point.

    Args:
        grid_points: The run's grid points by pk.

    Returns:
        Each pk's band; None for a point outside every region, or in a
        region with no band.

    """
    pks = list(grid_points)
    regions = regions_for_points(
        [(grid_points[pk].latitude, grid_points[pk].longitude) for pk in pks]
    )
    return {
        pk: climate_bands.band_for(region.region_id) if region is not None else None
        for pk, region in zip(pks, regions, strict=True)
    }


ByBand = dict[str, dict[dt.date, list[tuple[Point, ForecastRecord]]]]


def _read_records(
    records: list[ForecastRecord],
) -> tuple[dict[int, Point], dict[dt.date, dict[int, float]], ByBand]:
    """Return the run's points, each day's snow by point, and rows by band.

    Args:
        records: The run's grid records, their grid points selected.

    Returns:
        ``(points, snow, by_band)``. A point in no band is in ``points``
        and ``snow`` (the map) but not in ``by_band``.

    """
    grid_points = {
        record.grid_point.pk: record.grid_point
        for record in records
        if record.grid_point is not None
    }
    bands = _bands_by_point(grid_points)
    points = {
        pk: Point(
            grid_point.latitude,
            grid_point.longitude,
            grid_point.elevation_m,
            grid_point.country,
            bands[pk],
        )
        for pk, grid_point in grid_points.items()
    }
    snow: dict[dt.date, dict[int, float]] = defaultdict(dict)
    by_band: ByBand = defaultdict(lambda: defaultdict(list))
    for record in records:
        if record.grid_point_id is None:  # filtered out by the caller
            continue
        point = points[record.grid_point_id]
        if record.snowfall_cm is not None:
            snow[record.observed_on][record.grid_point_id] = record.snowfall_cm
        if point.band is not None:
            by_band[point.band][record.observed_on].append((point, record))
    return points, dict(snow), by_band


def _fell_on(
    storms: list[StormCandidate],
    points: dict[int, Point],
    snow: dict[dt.date, dict[int, float]],
) -> dict[str, list[StormCandidate]]:
    """Return the storms that fell on each band, in the page's order.

    A storm falls on a band when, on one of its days, a point of its own
    country in that band is forecast ``STORM_POINT_SNOW_CM`` or more.

    Args:
        storms: The run's storms, in order.
        points: Every grid point by pk.
        snow: Each day's snowfall by point pk.

    Returns:
        Each band's storms; a band no storm fell on is left out.

    """
    threshold = settings.STORM_POINT_SNOW_CM
    snowed: set[tuple[str, str, dt.date]] = set()
    for day, by_point in snow.items():
        for pk, cm in by_point.items():
            point = points[pk]
            if cm >= threshold and point.band is not None:
                snowed.add((point.country, point.band, day))
    found: dict[str, list[StormCandidate]] = defaultdict(list)
    for storm in storms:
        days = _storm_days(storm)
        for band in climate_bands.BANDS:
            if any((storm.country, band, day) in snowed for day in days):
                found[band].append(storm)
    return dict(found)


def _prevailing_by_day(records: Iterable[ForecastRecord]) -> dict[dt.date, Wind]:
    """Return each day's prevailing 700 hPa wind: where it snows, else the grid.

    Args:
        records: The run's grid records.

    Returns:
        Each day's wind, its ``over`` saying where it was measured. A day
        with no 700 hPa wind at any point is left out.

    """
    threshold = settings.STORM_POINT_SNOW_CM
    every: dict[dt.date, list[tuple[float, float]]] = defaultdict(list)
    snowing: dict[dt.date, list[tuple[float, float]]] = defaultdict(list)
    for record in records:
        direction = record.wind_direction_700_deg
        speed = record.wind_speed_700_kmh
        if direction is None or speed is None:
            continue
        every[record.observed_on].append((direction, speed))
        if record.snowfall_cm is not None and record.snowfall_cm >= threshold:
            snowing[record.observed_on].append((direction, speed))
    found: dict[dt.date, Wind] = {}
    for day, samples in every.items():
        wind: Wind | None
        if len(snowing[day]) >= SNOWING_MIN_POINTS:
            mean = prevailing_wind(snowing[day])
            wind = mean and Wind(mean.direction_deg, mean.speed_kmh, over="snow")
        else:
            wind = prevailing_wind(samples)
        if wind is not None:
            found[day] = wind
    return found


def load_story(run: dt.date | None = None) -> Story:
    """Return the story of one run: the asked-for one, else the latest complete.

    Args:
        run: The run's day, or None for the latest complete run.

    Returns:
        The story. With no run at all, ``run`` is None and nothing is told.

    """
    runs = list_runs()
    run = run or latest_complete_run()
    if run is None:
        return Story(run=None, runs=runs, days=[], points={}, snow={}, bands=[])
    days = [run + dt.timedelta(days=n) for n in range(DAYS)]
    records = list(
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.LIVE,
            grid_point__isnull=False,
            forecast_on=run,
            observed_on__in=days,
        ).select_related("grid_point")
    )

    points, snow, by_band = _read_records(records)
    wind = _prevailing_by_day(records)
    storms = sorted(
        StormCandidate.objects.filter(forecast_on=run).order_by("country", "first_day"),
        key=_storm_order,
    )
    fell_on = _fell_on(storms, points, snow)

    bands: list[BandStory] = []
    for band in climate_bands.BANDS:
        story = BandStory(
            band=band,
            name=climate_bands.BAND_NAMES[band],
            days=[summarise_day(day, by_band[band].get(day, [])) for day in days],
            storms=fell_on.get(band, []),
        )
        _week_totals(story, points, snow)
        bands.append(story)
    return Story(
        run=run,
        runs=runs,
        days=days,
        points=points,
        snow=snow,
        bands=bands,
        storms=storms,
        wind=wind,
    )


def cached_story(run: dt.date | None = None) -> Story:
    """Return ``load_story(run)``, built once per state of the run's data.

    Args:
        run: The run's day, or None for the latest complete run.

    Returns:
        The story, from the cache when the run has not changed since.

    """
    run = run or latest_complete_run()
    if run is None:
        return load_story(None)
    records = ForecastRecord.objects.filter(
        source=ForecastRecord.Source.LIVE, grid_point__isnull=False, forecast_on=run
    ).aggregate(n=Count("id"), latest=Max("updated_at"))
    storms = StormCandidate.objects.filter(forecast_on=run).aggregate(
        n=Count("id"), latest=Max("updated_at")
    )
    newest = list_runs()[:1]
    key = ":".join(
        str(part)
        for part in (
            "weather-story:v4",
            run.isoformat(),
            records["n"],
            records["latest"] and records["latest"].isoformat(),
            storms["n"],
            storms["latest"] and storms["latest"].isoformat(),
            newest[0].isoformat() if newest else None,
        )
    )
    hit = cache.get(key)
    if isinstance(hit, Story):
        return hit
    story = load_story(run)
    cache.set(key, story, STORY_CACHE_SECONDS)
    logger.debug("Built weather story for run %s", run)
    return story
