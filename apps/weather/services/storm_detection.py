"""
apps/weather/services/storm_detection.py — Find incoming storms on the grid (SNOW-1642).

Reads one run of the storm grid's forecast — the ``ForecastRecord`` rows
``fetch_storm_grid`` wrote on one UTC day — and finds, on the whole grid,
the storms one to four days ahead (SNOW-1694). Each one found is a
``StormCandidate``. Nothing is sent from it: this is a shadow run for
staff to inspect.

  detect_storms(run_day, …)
      The whole pass: read the grid and the run, find the windows, label
      them, count the resorts they hit, link them to the previous run's
      and, with ``commit``, reconcile the run's candidates in one
      transaction.

  stormy_areas(points, adjacency, …)
      Pure: one day's qualifying connected areas.

  stormy_windows(run, run_day, adjacency, points_total, …)
      Pure: the runs of consecutive stormy days.

  label_pattern(direction)
      Pure: a storm's pattern from its steering wind.

  link_resorts(points, days, run_day, threshold)
      How many resorts a window brings the threshold to, and the
      avalanche regions they lie in.

  apply_persistence(found, previous)
      Pure: which of the previous run's candidates each window carries on.

**The rules** (``docs/decisions/storms-are-connected-areas-on-the-grid.md``).
A grid point is *significant* on a day when its snowfall is at least the
point threshold. Significant points that are neighbours
(``grid_areas.NEIGHBOUR_KM``) form connected areas; a day is *stormy* when
at least one area has ``STORM_AREA_POINTS`` points or more. Only points in
such areas count as the day's significant points, so an isolated snowy
point never adds a country, and two disconnected groups each below the
bar do not qualify together. Two separate qualifying areas on one day are
one storm. Consecutive stormy days at leads 1–4 make one window; lead 0,
the run day itself, is read only as the freezing-level baseline.

**Whole grid.** Every grid point takes part, one with no country (outside
every region we hold) included: it links areas and counts in
``points_total``, but adds no country to the window's ``countries``. A
storm across a border is one window. Only live records are read: a
backfilled one has no freezing level or 700 hPa wind at leads 1–6, and its
run is not a fetch day.

**Steering wind** is the speed-weighted vector mean of the 700 hPa wind
over every significant point on every day of the window, the same maths
as a record's own daily direction (``forecast_record._wind_direction``).
The pattern comes from it alone.

**Freezing-level drop** is the median lowest freezing level of the
window's significant points on the day before the window, less the lowest
of the window's daily medians over the same points. No baseline gives no
drop. It is stored for SNOW-1676's fronts and labels nothing.

**Persistence.** The previous run is the day before, strictly: a run that
found nothing leaves no row, so "the latest run with candidates" could
skip a quiet day and link two separate storms. A window carries on the
previous run's candidate whose days overlap it most; ties go to the one
seen more often, then the earlier.

**Resorts** are counted as ``forecast_history`` counts them: ski resorts
in every country the grid covers, each at the one point
``resort_count_points`` gives it. A resort counts when that run forecast
it the resort threshold or more on any day of the window. M is all the
resorts that have a point.
"""

from __future__ import annotations

import datetime
import logging
import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.db import transaction
from django.db.models import Q

from apps.regions.models import Resort
from apps.weather.models import (
    CONFIRMED_RUNS,
    ForecastRecord,
    GridPoint,
    StormCandidate,
)
from apps.weather.services.forecast_record import (
    _wind_direction,
    resort_count_points,
)
from apps.weather.services.grid_areas import Adjacency, connected_areas, neighbours

logger = logging.getLogger(__name__)

# The leads a storm is looked for at: one to four days after the run.
FIRST_LEAD = 1
LAST_LEAD = 4

# The steering wind's sectors, in degrees the wind blows from. Each is
# half-open, [start, end); Nordstau wraps through north.
NORDSTAU_FROM_DEG = 292.5
NORDSTAU_TO_DEG = 22.5
WESTLAGE_FROM_DEG = 247.5
WESTLAGE_TO_DEG = 292.5
SUEDSTAU_FROM_DEG = 157.5
SUEDSTAU_TO_DEG = 247.5

Pattern = StormCandidate.Pattern


@dataclass(frozen=True)
class PointDay:
    """One grid point's record for one day: the figures detection reads."""

    snowfall_cm: float | None
    freezing_level_min_m: float | None
    wind_direction_700_deg: float | None
    wind_speed_700_kmh: float | None


@dataclass(frozen=True)
class GridSpot:
    """One grid point: where it is, and its country (``""``: outside every one)."""

    latitude: float
    longitude: float
    country: str


# {day: {grid point pk: its record}} for the whole grid.
GridRun = dict[datetime.date, dict[int, PointDay]]


@dataclass(frozen=True)
class Window:
    """A run of consecutive stormy days and its significant points per day.

    ``largest`` is the most points in one qualifying area on any of its
    days; ``grid_share`` that area's share of all grid points.
    """

    first_day: datetime.date
    last_day: datetime.date
    significant: Mapping[datetime.date, frozenset[int]]
    grid_share: float
    largest: int = 0

    @property
    def days(self) -> list[datetime.date]:
        """Return the window's days, oldest first."""
        return sorted(self.significant)

    def overlap(self, first_day: datetime.date, last_day: datetime.date) -> int:
        """Return how many days this window shares with ``[first_day, last_day]``."""
        start = max(self.first_day, first_day)
        end = min(self.last_day, last_day)
        return max(0, (end - start).days + 1)


@dataclass(frozen=True)
class ResortLink:
    """How many resorts a window hits, of how many, and in which regions."""

    hit: int
    total: int
    regions: list[dict[str, Any]]


@dataclass
class Found:
    """One storm window found by a run, ready to be written."""

    countries: list[str]
    forecast_on: datetime.date
    window: Window
    pattern: str
    points_total: int
    steering_direction_deg: float | None
    freezing_level_drop_m: float | None
    resorts: ResortLink
    threshold_cm: float
    runs_seen: int = 1
    continues: StormCandidate | None = None

    @property
    def first_day(self) -> datetime.date:
        """Return the window's first day."""
        return self.window.first_day

    @property
    def last_day(self) -> datetime.date:
        """Return the window's last day."""
        return self.window.last_day

    @property
    def confirmed(self) -> bool:
        """Whether this window would be a confirmed candidate."""
        return self.runs_seen >= CONFIRMED_RUNS

    def defaults(self) -> dict[str, Any]:
        """Return the candidate's written fields, all but its unique key."""
        return {
            "countries": self.countries,
            "last_day": self.last_day,
            "pattern": self.pattern,
            "grid_share": round(self.window.grid_share, 4),
            "points_total": self.points_total,
            "steering_direction_deg": self.steering_direction_deg,
            "freezing_level_drop_m": self.freezing_level_drop_m,
            "resorts_hit": self.resorts.hit,
            "resorts_total": self.resorts.total,
            "threshold_cm": self.threshold_cm,
            "regions": self.resorts.regions,
            "runs_seen": self.runs_seen,
            "continues": self.continues,
        }

    def to_string(self) -> str:
        """Return one line naming the window, its pattern and its resorts."""
        label = Pattern(self.pattern).label
        state = "confirmed" if self.confirmed else "unconfirmed"
        where = ", ".join(self.countries) or "no country"
        return (
            f"{where} {self.first_day}..{self.last_day} {label}: "
            f"{self.window.largest} of {self.points_total} grid points in one "
            f"area ({self.window.grid_share:.0%}), "
            f"{self.resorts.hit} of {self.resorts.total} resorts, "
            f"run {self.runs_seen} ({state})"
        )


@dataclass
class Detection:
    """What one run of ``detect_storms`` found, and what it removed."""

    run_day: datetime.date
    records: int = 0
    found: list[Found] = field(default_factory=list)
    removed: int = 0

    @property
    def confirmed(self) -> int:
        """Return how many of the windows found are confirmed."""
        return sum(1 for item in self.found if item.confirmed)


# ---------------------------------------------------------------------------
# Reading the run
# ---------------------------------------------------------------------------


def load_grid() -> dict[int, GridSpot]:
    """Return every grid point, one with no country included.

    Returns:
        ``{point pk: GridSpot}``.

    """
    return {
        pk: GridSpot(latitude, longitude, country)
        for pk, latitude, longitude, country in GridPoint.objects.values_list(
            "pk", "latitude", "longitude", "country"
        )
    }


def grid_adjacency(grid: Mapping[int, GridSpot]) -> Adjacency:
    """Return each grid point's neighbours (``grid_areas.neighbours``)."""
    return neighbours(
        {pk: (spot.latitude, spot.longitude) for pk, spot in grid.items()}
    )


def load_run(run_day: datetime.date) -> tuple[GridRun, int]:
    """Return one run's grid records, by day and point, on the whole grid.

    Only live records of grid points, at leads 0 to 4; a point with no
    country is read like any other.

    Args:
        run_day: The run: the UTC day the grid was fetched.

    Returns:
        ``{day: {point pk: PointDay}}`` and the records read.

    """
    run: GridRun = defaultdict(dict)
    rows = ForecastRecord.objects.filter(
        source=ForecastRecord.Source.LIVE,
        forecast_on=run_day,
        lead_days__gte=0,
        lead_days__lte=LAST_LEAD,
        grid_point__isnull=False,
    ).values_list(
        "grid_point_id",
        "observed_on",
        "snowfall_cm",
        "freezing_level_min_m",
        "wind_direction_700_deg",
        "wind_speed_700_kmh",
    )
    read = 0
    for point_id, day, snow, freezing, direction, speed in rows:
        run[day][point_id] = PointDay(snow, freezing, direction, speed)
        read += 1
    return run, read


def _significant(points: Mapping[int, PointDay], point_cm: float) -> frozenset[int]:
    """Return the points forecast at least ``point_cm``; a null never counts."""
    return frozenset(
        pk
        for pk, record in points.items()
        if record.snowfall_cm is not None and record.snowfall_cm >= point_cm
    )


def stormy_areas(
    points: Mapping[int, PointDay],
    adjacency: Adjacency,
    *,
    area_points: int,
    point_cm: float,
) -> list[frozenset[int]]:
    """Return one day's connected areas of significant points that qualify.

    Args:
        points: The day's records by point.
        adjacency: Every grid point's neighbours.
        area_points: The points one area needs to make the day stormy.
        point_cm: The snowfall that makes a point significant.

    Returns:
        The areas of ``area_points`` or more, largest first; none on a
        day that is not stormy.

    """
    areas = connected_areas(_significant(points, point_cm), adjacency)
    return [area for area in areas if len(area) >= area_points]


def stormy_windows(
    run: GridRun,
    run_day: datetime.date,
    adjacency: Adjacency,
    points_total: int,
    *,
    area_points: int,
    point_cm: float,
) -> list[Window]:
    """Return the runs of consecutive stormy days at leads 1 to 4.

    Args:
        run: The grid's records by day and point.
        run_day: The run's day, lead 0.
        adjacency: Every grid point's neighbours.
        points_total: All the grid's points, the share's base.
        area_points: The points one area needs to make a day stormy.
        point_cm: The snowfall that makes a point significant.

    Returns:
        The windows, oldest first. A day's significant points are those
        of its qualifying areas only.

    """
    if points_total <= 0:
        return []
    windows: list[Window] = []
    current: dict[datetime.date, frozenset[int]] = {}
    largest = 0
    for lead in range(FIRST_LEAD, LAST_LEAD + 1):
        day = run_day + datetime.timedelta(days=lead)
        areas = stormy_areas(
            run.get(day, {}), adjacency, area_points=area_points, point_cm=point_cm
        )
        if areas:
            current[day] = frozenset().union(*areas)
            largest = max(largest, len(areas[0]))
            continue
        if current:
            windows.append(_window(current, largest, points_total))
        current, largest = {}, 0
    if current:
        windows.append(_window(current, largest, points_total))
    return windows


def _window(
    significant: dict[datetime.date, frozenset[int]], largest: int, points_total: int
) -> Window:
    """Return a window over the stormy days collected."""
    days = sorted(significant)
    return Window(
        first_day=days[0],
        last_day=days[-1],
        significant=dict(significant),
        grid_share=largest / points_total,
        largest=largest,
    )


def window_countries(window: Window, grid: Mapping[int, GridSpot]) -> list[str]:
    """Return the countries a window's significant points lie in, sorted.

    A point with no country adds none.

    Args:
        window: The window.
        grid: Every grid point.

    Returns:
        ISO codes, e.g. ``["AT", "CH"]``.

    """
    codes = {
        grid[pk].country
        for points in window.significant.values()
        for pk in points
        if pk in grid
    }
    return sorted(code for code in codes if code)


# ---------------------------------------------------------------------------
# Describing a window
# ---------------------------------------------------------------------------


def steering_direction(run: GridRun, window: Window) -> float | None:
    """Return the speed-weighted vector mean of the significant points' 700 hPa wind.

    Args:
        run: The grid's records by day and point.
        window: The window.

    Returns:
        The direction (from) in ``[0, 360)``, or None when no significant
        point has a 700 hPa wind or the winds cancel.

    """
    entries = [
        {
            "wind_direction_700_deg": run[day][pk].wind_direction_700_deg,
            "wind_speed_700_kmh": run[day][pk].wind_speed_700_kmh,
        }
        for day, points in window.significant.items()
        for pk in points
    ]
    return _wind_direction(entries, "wind_direction_700_deg", "wind_speed_700_kmh")


def _median_freezing(
    points: Mapping[int, PointDay], wanted: frozenset[int]
) -> float | None:
    """Return the median lowest freezing level of ``wanted``; None when none has one."""
    levels: list[float] = []
    for pk in wanted:
        record = points.get(pk)
        if record is not None and record.freezing_level_min_m is not None:
            levels.append(record.freezing_level_min_m)
    return statistics.median(levels) if levels else None


def freezing_level_drop(run: GridRun, window: Window) -> float | None:
    """Return how far the freezing level falls into the window, in metres.

    The day before the window's median over the window's significant
    points, less the lowest of the window's daily medians over the same
    points. Positive when it falls.

    Args:
        run: The grid's records by day and point.
        window: The window.

    Returns:
        The drop, or None when the day before or the window has no level.

    """
    wanted = frozenset().union(*window.significant.values())
    before = window.first_day - datetime.timedelta(days=1)
    baseline = _median_freezing(run.get(before, {}), wanted)
    if baseline is None:
        return None
    medians = [
        median
        for day in window.days
        if (median := _median_freezing(run.get(day, {}), wanted)) is not None
    ]
    if not medians:
        return None
    return round(baseline - min(medians), 1)


def label_pattern(direction: float | None) -> str:
    """Return a storm's pattern from its steering wind.

    The steering wind's sector: north-west to north is a Nordstau, west a
    Westlage, south to south-west a Südstau; any other direction, or none,
    is other. The freezing-level drop labels nothing: fronts come from
    SNOW-1676.

    Args:
        direction: The steering wind (from), in degrees, or None.

    Returns:
        A ``StormCandidate.Pattern`` value.

    """
    if direction is None:
        return Pattern.OTHER
    bearing = direction % 360
    if bearing >= NORDSTAU_FROM_DEG or bearing < NORDSTAU_TO_DEG:
        return Pattern.NORDSTAU
    if WESTLAGE_FROM_DEG <= bearing < WESTLAGE_TO_DEG:
        return Pattern.WESTLAGE
    if SUEDSTAU_FROM_DEG <= bearing < SUEDSTAU_TO_DEG:
        return Pattern.SUEDSTAU
    return Pattern.OTHER


# ---------------------------------------------------------------------------
# Resorts
# ---------------------------------------------------------------------------


def grid_resort_points(countries: Iterable[str]) -> dict[int, int]:
    """Return ``{resort pk: location pk}`` for the ski resorts of ``countries``.

    The same resorts and points as ``forecast_history``.

    Args:
        countries: ISO-3166-1 alpha-2 codes, any case; every country the
            grid covers.

    Returns:
        One point per resort that has one.

    """
    wanted = Q()
    for code in countries:
        wanted |= Q(region__subregion__major__country__iexact=code)
    if not wanted:
        return {}
    resort_ids = Resort.objects.resorts().filter(wanted).values_list("pk", flat=True)
    return resort_count_points(resort_ids)


def link_resorts(
    points: Mapping[int, int],
    days: Sequence[datetime.date],
    run_day: datetime.date,
    threshold: float,
) -> ResortLink:
    """Return how many resorts a window brings ``threshold`` cm to, and where.

    A resort counts when the run forecast its point ``threshold`` or more
    on any one day of the window: a per-day figure, as ``forecast_history``.

    Args:
        points: ``{resort pk: location pk}``, one point per resort.
        days: The window's days.
        run_day: The run.
        threshold: The new snow in cm a resort must reach.

    Returns:
        The count, the total with a point, and the regions most-hit first:
        ``{region_id, name, count}``.

    """
    snowy = set(
        ForecastRecord.objects.filter(
            source=ForecastRecord.Source.LIVE,
            forecast_on=run_day,
            observed_on__in=list(days),
            location_id__in=set(points.values()),
            snowfall_cm__gte=threshold,
        ).values_list("location_id", flat=True)
    )
    hit = [resort for resort, location in points.items() if location in snowy]
    regions: Counter[tuple[str, str]] = Counter(
        Resort.objects.filter(pk__in=hit).values_list(
            "region__region_id", "region__name"
        )
    )
    ordered = sorted(regions.items(), key=lambda item: (-item[1], item[0][0]))
    return ResortLink(
        hit=len(hit),
        total=len(points),
        regions=[
            {"region_id": region_id, "name": name, "count": count}
            for (region_id, name), count in ordered
        ],
    )


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------


def apply_persistence(
    found: Sequence[Found], previous: Iterable[StormCandidate]
) -> None:
    """Link each window to the previous run's candidate it carries on.

    A window carries on a previous candidate whose days overlap it. When
    several do, the one with the most days in common, then the higher
    ``runs_seen``, then the earlier ``first_day``. Its ``runs_seen`` is
    that candidate's plus one; a window that overlaps none starts at one.

    Args:
        found: The windows from this run. Updated in place.
        previous: The candidates from the run the day before.

    """
    if not found:
        return
    earlier = list(previous)
    for item in found:
        best: StormCandidate | None = None
        best_key: tuple[int, int, int] | None = None
        for candidate in earlier:
            days = item.window.overlap(candidate.first_day, candidate.last_day)
            if not days:
                continue
            key = (days, candidate.runs_seen, -candidate.first_day.toordinal())
            if best_key is None or key > best_key:
                best, best_key = candidate, key
        item.continues = best
        item.runs_seen = best.runs_seen + 1 if best is not None else 1


# ---------------------------------------------------------------------------
# The pass
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Thresholds:
    """The three figures detection compares against."""

    area_points: int
    point_cm: float
    resort_cm: float

    @classmethod
    def from_settings(
        cls,
        area_points: int | None = None,
        point_cm: float | None = None,
        resort_cm: float | None = None,
    ) -> Thresholds:
        """Return the thresholds: each given one, else its setting."""
        return cls(
            area_points=(
                settings.STORM_AREA_POINTS if area_points is None else area_points
            ),
            point_cm=settings.STORM_POINT_SNOW_CM if point_cm is None else point_cm,
            resort_cm=(
                settings.STORM_RESORT_SNOW_CM if resort_cm is None else resort_cm
            ),
        )


def grid_countries(country: str | None = None) -> dict[str, int]:
    """Return ``{country: grid points}`` for every country the grid covers.

    Detection runs on the whole grid and is not bounded by this
    (SNOW-1694); it names the countries whose resorts are counted, and
    ``ops_tools.storm_grid_forecast`` reads it per country.

    Args:
        country: Only this country, when given.

    Returns:
        The counts; points with no country are left out.

    """
    points = GridPoint.objects.exclude(country="")
    if country:
        points = points.filter(country=country.upper())
    return dict(Counter(points.values_list("country", flat=True)))


def find_storms(
    grid: Mapping[int, GridSpot],
    run: GridRun,
    run_day: datetime.date,
    thresholds: Thresholds,
) -> list[Found]:
    """Return a run's windows on the whole grid, described, before persistence.

    Args:
        grid: Every grid point.
        run: The run's records by day and point.
        run_day: The run.
        thresholds: The figures to compare against.

    Returns:
        The windows found, oldest first.

    """
    windows = stormy_windows(
        run,
        run_day,
        grid_adjacency(grid),
        len(grid),
        area_points=thresholds.area_points,
        point_cm=thresholds.point_cm,
    )
    if not windows:
        return []
    resort_points = grid_resort_points({spot.country for spot in grid.values()} - {""})
    found = []
    for window in windows:
        direction = steering_direction(run, window)
        found.append(
            Found(
                countries=window_countries(window, grid),
                forecast_on=run_day,
                window=window,
                pattern=label_pattern(direction),
                points_total=len(grid),
                steering_direction_deg=direction,
                freezing_level_drop_m=freezing_level_drop(run, window),
                resorts=link_resorts(
                    resort_points, window.days, run_day, thresholds.resort_cm
                ),
                threshold_cm=thresholds.resort_cm,
            )
        )
    return found


def reconcile(run_day: datetime.date, found: Sequence[Found], *, commit: bool) -> int:
    """Make the run's candidates exactly ``found``.

    With ``commit``, in one transaction: each window is written by
    ``update_or_create`` on (run, first day), and every other candidate of
    the run is deleted. Without, nothing is touched and the deletions are
    only counted. Re-running a run is idempotent.

    Args:
        run_day: The run.
        found: Its windows, linked to the previous run.
        commit: Write when True.

    Returns:
        The stale candidates removed, or that would be.

    """
    held = StormCandidate.objects.filter(forecast_on=run_day)
    stale = held.exclude(first_day__in=[item.first_day for item in found])
    if not commit:
        return stale.count()
    with transaction.atomic():
        for item in found:
            StormCandidate.objects.update_or_create(
                forecast_on=run_day,
                first_day=item.first_day,
                defaults=item.defaults(),
            )
        removed, _ = stale.delete()
    return removed


def detect_storms(
    run_day: datetime.date,
    *,
    thresholds: Thresholds | None = None,
    commit: bool = False,
) -> Detection:
    """Find the storms in one run of the grid forecast, on the whole grid.

    The run is reconciled as a whole, a run with no storm included, so a
    window a later run of the same day no longer sees is removed. A run
    with no grid records at all is left untouched: it has not landed, and
    an empty forecast is not a clear one.

    The previous run's candidates are read for persistence, so rebuilding
    several runs goes oldest first.

    Args:
        run_day: The run: the UTC day the grid was fetched.
        thresholds: The figures to compare against; the settings' when None.
        commit: Write the candidates and remove stale ones when True.

    Returns:
        What was found, the records read and the candidates removed.

    """
    thresholds = thresholds or Thresholds.from_settings()
    run, read = load_run(run_day)
    detection = Detection(run_day=run_day, records=read)
    if not read:
        # No record at all means the run has not landed, not that the sky
        # is clear: reconciling would remove every candidate it holds.
        logger.warning("detect_storms: no grid records for the %s run", run_day)
        return detection
    found = find_storms(load_grid(), run, run_day, thresholds)
    yesterday = run_day - datetime.timedelta(days=1)
    apply_persistence(found, StormCandidate.objects.filter(forecast_on=yesterday))
    detection.removed = reconcile(run_day, found, commit=commit)
    detection.found = found
    logger.info(
        "detect_storms: run=%s records=%d found=%d confirmed=%d removed=%d commit=%s",
        run_day,
        read,
        len(detection.found),
        detection.confirmed,
        detection.removed,
        commit,
    )
    return detection
