"""
apps/weather_site/services/story.py — one storm grid run, summarised (SNOW-1655).

``load_story`` reads one grid run — every grid point's live ``ForecastRecord``
for the run's seven days — and that run's ``StormCandidate`` rows, and
reduces them to what the page draws and the narrative rules read:

* per point, its position and each day's snowfall (the map);
* per country and day, a ``DaySummary``: the middle and top-tenth
  snowfall, the median lowest freezing level, overnight low and gusts, the
  median high and highest freezing level (SNOW-1664), and the share of
  points where it rains;
* per country, its storms, and across the first storm's days each point's
  total, its middle and top tenth, and the snowiest point with the
  avalanche region it lies in.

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

from apps.regions.services.point_match import region_for_point
from apps.weather.models import ForecastRecord, GridPoint, StormCandidate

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

# Switzerland always gets a card, and comes first.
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
    """One grid point: where it is."""

    latitude: float
    longitude: float
    elevation_m: float
    country: str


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
    """One country's day: what the narrative reads.

    Snow figures are in cm, levels in metres, temperatures in °C, gusts in
    km/h. ``None`` means no point had the figure.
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


@dataclass(frozen=True)
class Snowiest:
    """The point with the most snow across a storm, and where it is."""

    total_cm: float
    latitude: float
    longitude: float
    region: str | None


@dataclass
class CountryStory:
    """One country's seven days and storms in one run."""

    country: str
    name: str
    days: list[DaySummary]
    candidates: list[StormCandidate] = field(default_factory=list)
    total_mid: float | None = None
    total_top: float | None = None
    snowiest: Snowiest | None = None

    @property
    def storm(self) -> StormCandidate | None:
        """Return the country's earliest storm, or None."""
        return self.candidates[0] if self.candidates else None


@dataclass
class Story:
    """One run, ready for the page."""

    run: dt.date | None
    runs: list[dt.date]
    days: list[dt.date]
    points: dict[int, Point]
    snow: dict[dt.date, dict[int, float]]
    countries: list[CountryStory]
    wind: dict[dt.date, Wind] = field(default_factory=dict)

    @property
    def candidates(self) -> list[StormCandidate]:
        """Return every storm in the run, earliest first, CH first on a tie."""
        found = [c for story in self.countries for c in story.candidates]
        return sorted(found, key=_storm_order)

    @property
    def lead(self) -> StormCandidate | None:
        """Return the storm the title names, or None."""
        found = self.candidates
        return found[0] if found else None

    @property
    def region_days(self) -> dict[str, set[dt.date]]:
        """Return each storm region's code and the days of the storms that name it."""
        found: dict[str, set[dt.date]] = defaultdict(set)
        for candidate in self.candidates:
            days = _storm_days(candidate)
            for region in candidate.regions or []:
                if region.get("region_id"):
                    found[str(region["region_id"])].update(days)
        return dict(found)

    def storms_on(self, day: dt.date) -> list[StormCandidate]:
        """Return the storms whose days include ``day``, in title order."""
        return [c for c in self.candidates if c.first_day <= day <= c.last_day]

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
    """Return one country's ``DaySummary`` from its points' records that day.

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
    )


def _storm_totals(
    story: CountryStory,
    points: dict[int, Point],
    snow: dict[dt.date, dict[int, float]],
) -> None:
    """Fill a country's totals across its first storm's days, in place.

    Args:
        story: The country, with its candidates.
        points: Every grid point by pk.
        snow: Each day's snowfall by point pk.

    """
    storm = story.storm
    if storm is None:
        return
    days = [
        storm.first_day + dt.timedelta(days=n)
        for n in range((storm.last_day - storm.first_day).days + 1)
    ]
    totals: dict[int, float] = defaultdict(float)
    for day in days:
        for pk, cm in snow.get(day, {}).items():
            if points[pk].country == story.country:
                totals[pk] += cm
    if not totals:
        return
    values = list(totals.values())
    story.total_mid = quantile(values, 0.5)
    story.total_top = quantile(values, 0.9)
    top_pk = max(totals, key=lambda pk: (totals[pk], -pk))
    top = points[top_pk]
    region = region_for_point(top.latitude, top.longitude)
    story.snowiest = Snowiest(
        total_cm=totals[top_pk],
        latitude=top.latitude,
        longitude=top.longitude,
        region=region.name if region is not None else None,
    )


ByCountry = dict[str, dict[dt.date, list[tuple[Point, ForecastRecord]]]]


def _read_records(
    records: Iterable[ForecastRecord],
) -> tuple[dict[int, Point], dict[dt.date, dict[int, float]], ByCountry]:
    """Return the run's points, each day's snow by point, and rows by country.

    Args:
        records: The run's grid records, their grid points selected.

    Returns:
        ``(points, snow, by_country)``.

    """
    points: dict[int, Point] = {}
    snow: dict[dt.date, dict[int, float]] = defaultdict(dict)
    by_country: ByCountry = defaultdict(lambda: defaultdict(list))
    for record in records:
        grid_point = record.grid_point
        if grid_point is None:  # filtered out by the caller; narrows the type
            continue
        point = points.get(grid_point.pk)
        if point is None:
            point = Point(
                grid_point.latitude,
                grid_point.longitude,
                grid_point.elevation_m,
                grid_point.country,
            )
            points[grid_point.pk] = point
        if record.snowfall_cm is not None:
            snow[record.observed_on][grid_point.pk] = record.snowfall_cm
        if grid_point.country:
            by_country[grid_point.country][record.observed_on].append((point, record))
    return points, dict(snow), by_country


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
        return Story(run=None, runs=runs, days=[], points={}, snow={}, countries=[])
    days = [run + dt.timedelta(days=n) for n in range(DAYS)]
    records = list(
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.LIVE,
            grid_point__isnull=False,
            forecast_on=run,
            observed_on__in=days,
        ).select_related("grid_point")
    )

    points, snow, by_country = _read_records(records)
    wind = _prevailing_by_day(records)

    candidates: dict[str, list[StormCandidate]] = defaultdict(list)
    for candidate in StormCandidate.objects.filter(forecast_on=run).order_by(
        "country", "first_day"
    ):
        candidates[candidate.country].append(candidate)

    shown = sorted(
        {HOME_COUNTRY, *candidates},
        key=lambda code: (code != HOME_COUNTRY, code),
    )
    countries: list[CountryStory] = []
    for code in shown:
        story = CountryStory(
            country=code,
            name=COUNTRY_NAMES.get(code, code),
            days=[summarise_day(day, by_country[code].get(day, [])) for day in days],
            candidates=candidates.get(code, []),
        )
        _storm_totals(story, points, snow)
        countries.append(story)
    return Story(
        run=run,
        runs=runs,
        days=days,
        points=points,
        snow=snow,
        countries=countries,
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
            "storm-story:v3",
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
    logger.debug("Built storm story for run %s", run)
    return story
