"""
apps/weather/services/storm_detection.py — Find incoming storms on the grid (SNOW-1642).

Reads one run of the storm grid's forecast — the ``ForecastRecord`` rows
``fetch_storm_grid`` wrote on one UTC day — and finds, country by country,
the storms one to four days ahead. Each one found is a ``StormCandidate``.
Nothing is sent from it: this is a shadow run for staff to inspect.

  detect_storms(run_day, …)
      The whole pass: read the run, find each country's windows, label
      them, count the resorts they hit, link them to the previous run's
      and, with ``commit``, reconcile the run's candidates in one
      transaction per country.

  stormy_windows(snow_by_day, points_total, …)
      Pure: the runs of consecutive stormy days.

  label_pattern(direction, drop)
      Pure: a storm's pattern from its steering wind and freezing-level
      drop.

  link_resorts(points, days, run_day, threshold)
      How many of a country's resorts a window brings the threshold to, and
      the avalanche regions they lie in.

  apply_persistence(found, previous)
      Pure: which of the previous run's candidates each window carries on.

**The rules.** A grid point is *significant* on a day when its snowfall is
at least the point threshold; a day is *stormy* in a country when the
significant points are at least the breadth share of all the country's
grid points. Consecutive stormy days at leads 1–4 make one window; lead 0,
the run day itself, is read only as the freezing-level baseline. A point
with no country (outside every region we hold) is never read. Only live
records are read: a backfilled one has no freezing level or 700 hPa wind
at leads 1–6, and its run is not a fetch day.

**Steering wind** is the speed-weighted vector mean of the 700 hPa wind
over every significant point on every day of the window, the same maths
as a record's own daily direction (``forecast_record._wind_direction``).

**Freezing-level drop** is the median lowest freezing level of the
window's significant points on the day before the window, less the lowest
of the window's daily medians over the same points. No baseline gives no
drop, and then the storm cannot be a cold front.

**Persistence.** The previous run is the day before, strictly: a run that
found nothing leaves no row, so "the latest run with candidates" could
skip a quiet day and link two separate storms. A window carries on the
previous run's candidate whose days overlap it most; ties go to the one
seen more often, then the earlier.

**Resorts** are counted as ``forecast_history`` counts them: ski resorts
in the country, each at the one point ``resort_count_points`` gives it. A
resort counts when that run forecast it the resort threshold or more on
any day of the window. M is the resorts that have a point.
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

logger = logging.getLogger(__name__)

# The leads a storm is looked for at: one to four days after the run.
FIRST_LEAD = 1
LAST_LEAD = 4

# A drop of the freezing level this large, in metres, makes a cold front
# whatever the wind (checked first).
COLD_FRONT_DROP_M = 800.0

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


# {day: {grid point pk: its record}} for one country.
CountryRun = dict[datetime.date, dict[int, PointDay]]


@dataclass(frozen=True)
class Window:
    """A run of consecutive stormy days and its significant points per day."""

    first_day: datetime.date
    last_day: datetime.date
    significant: Mapping[datetime.date, frozenset[int]]
    grid_share: float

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

    country: str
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
        return (
            f"{self.country} {self.first_day}..{self.last_day} {label}: "
            f"{self.window.grid_share:.0%} of {self.points_total} grid points, "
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


def load_run(
    run_day: datetime.date, countries: Iterable[str]
) -> tuple[dict[str, CountryRun], int]:
    """Return one run's grid records, by country, day and point.

    Only live records of grid points with a country, at leads 0 to 4.

    Args:
        run_day: The run: the UTC day the grid was fetched.
        countries: The countries to read.

    Returns:
        ``{country: {day: {point pk: PointDay}}}`` and the records read.

    """
    by_country: dict[str, CountryRun] = defaultdict(lambda: defaultdict(dict))
    rows = ForecastRecord.objects.filter(
        source=ForecastRecord.Source.LIVE,
        forecast_on=run_day,
        lead_days__gte=0,
        lead_days__lte=LAST_LEAD,
        grid_point__country__in=list(countries),
    ).values_list(
        "grid_point__country",
        "grid_point_id",
        "observed_on",
        "snowfall_cm",
        "freezing_level_min_m",
        "wind_direction_700_deg",
        "wind_speed_700_kmh",
    )
    read = 0
    for country, point_id, day, snow, freezing, direction, speed in rows:
        by_country[country][day][point_id] = PointDay(snow, freezing, direction, speed)
        read += 1
    return by_country, read


def _significant(points: Mapping[int, PointDay], point_cm: float) -> frozenset[int]:
    """Return the points forecast at least ``point_cm``; a null never counts."""
    return frozenset(
        pk
        for pk, record in points.items()
        if record.snowfall_cm is not None and record.snowfall_cm >= point_cm
    )


def stormy_windows(
    run: CountryRun,
    run_day: datetime.date,
    points_total: int,
    *,
    breadth: float,
    point_cm: float,
) -> list[Window]:
    """Return the runs of consecutive stormy days at leads 1 to 4.

    Args:
        run: One country's records by day and point.
        run_day: The run's day, lead 0.
        points_total: All the country's grid points, the share's base.
        breadth: The share (0–1) of points that makes a day stormy.
        point_cm: The snowfall that makes a point significant.

    Returns:
        The windows, oldest first.

    """
    if points_total <= 0:
        return []
    windows: list[Window] = []
    current: dict[datetime.date, frozenset[int]] = {}
    share = 0.0
    for lead in range(FIRST_LEAD, LAST_LEAD + 1):
        day = run_day + datetime.timedelta(days=lead)
        significant = _significant(run.get(day, {}), point_cm)
        day_share = len(significant) / points_total
        if significant and day_share >= breadth:
            current[day] = significant
            share = max(share, day_share)
            continue
        if current:
            windows.append(_window(current, share))
        current, share = {}, 0.0
    if current:
        windows.append(_window(current, share))
    return windows


def _window(significant: dict[datetime.date, frozenset[int]], share: float) -> Window:
    """Return a window over the stormy days collected."""
    days = sorted(significant)
    return Window(
        first_day=days[0],
        last_day=days[-1],
        significant=dict(significant),
        grid_share=share,
    )


# ---------------------------------------------------------------------------
# Describing a window
# ---------------------------------------------------------------------------


def steering_direction(run: CountryRun, window: Window) -> float | None:
    """Return the speed-weighted vector mean of the significant points' 700 hPa wind.

    Args:
        run: One country's records by day and point.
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


def freezing_level_drop(run: CountryRun, window: Window) -> float | None:
    """Return how far the freezing level falls into the window, in metres.

    The day before the window's median over the window's significant
    points, less the lowest of the window's daily medians over the same
    points. Positive when it falls.

    Args:
        run: One country's records by day and point.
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


def label_pattern(direction: float | None, drop: float | None) -> str:
    """Return a storm's pattern from its steering wind and freezing-level drop.

    A cold front first: a drop of ``COLD_FRONT_DROP_M`` or more, whatever
    the wind. Otherwise the steering wind's sector: north-west to north is
    a Nordstau, west a Westlage, south to south-west a Südstau; any other
    direction, or none, is other.

    Args:
        direction: The steering wind (from), in degrees, or None.
        drop: The freezing-level drop in metres, or None.

    Returns:
        A ``StormCandidate.Pattern`` value.

    """
    if drop is not None and drop >= COLD_FRONT_DROP_M:
        return Pattern.COLD_FRONT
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


def country_resort_points(country: str) -> dict[int, int]:
    """Return ``{resort pk: location pk}`` for a country's ski resorts.

    The same resorts and points as ``forecast_history``.

    Args:
        country: An ISO-3166-1 alpha-2 code.

    Returns:
        One point per resort that has one.

    """
    resort_ids = (
        Resort.objects.resorts()
        .filter(region__subregion__major__country__iexact=country)
        .values_list("pk", flat=True)
    )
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
        found: One country's windows from this run. Updated in place.
        previous: That country's candidates from the run the day before.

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

    breadth: float
    point_cm: float
    resort_cm: float

    @classmethod
    def from_settings(
        cls,
        breadth: float | None = None,
        point_cm: float | None = None,
        resort_cm: float | None = None,
    ) -> Thresholds:
        """Return the thresholds: each given one, else its setting."""
        return cls(
            breadth=settings.STORM_BREADTH_SHARE if breadth is None else breadth,
            point_cm=settings.STORM_POINT_SNOW_CM if point_cm is None else point_cm,
            resort_cm=(
                settings.STORM_RESORT_SNOW_CM if resort_cm is None else resort_cm
            ),
        )


def grid_countries(country: str | None = None) -> dict[str, int]:
    """Return ``{country: grid points}`` for every country the grid covers.

    Args:
        country: Only this country, when given.

    Returns:
        The counts; points with no country are left out.

    """
    points = GridPoint.objects.exclude(country="")
    if country:
        points = points.filter(country=country.upper())
    return dict(Counter(points.values_list("country", flat=True)))


def find_country(
    country: str,
    run: CountryRun,
    run_day: datetime.date,
    points_total: int,
    thresholds: Thresholds,
) -> list[Found]:
    """Return one country's windows for a run, described, before persistence.

    Args:
        country: The country.
        run: Its records by day and point.
        run_day: The run.
        points_total: Its grid points.
        thresholds: The figures to compare against.

    Returns:
        The windows found, oldest first.

    """
    windows = stormy_windows(
        run,
        run_day,
        points_total,
        breadth=thresholds.breadth,
        point_cm=thresholds.point_cm,
    )
    if not windows:
        return []
    resort_points = country_resort_points(country)
    found = []
    for window in windows:
        direction = steering_direction(run, window)
        drop = freezing_level_drop(run, window)
        found.append(
            Found(
                country=country,
                forecast_on=run_day,
                window=window,
                pattern=label_pattern(direction, drop),
                points_total=points_total,
                steering_direction_deg=direction,
                freezing_level_drop_m=drop,
                resorts=link_resorts(
                    resort_points, window.days, run_day, thresholds.resort_cm
                ),
                threshold_cm=thresholds.resort_cm,
            )
        )
    return found


def reconcile(
    country: str, run_day: datetime.date, found: Sequence[Found], *, commit: bool
) -> int:
    """Make the run's candidates for a country exactly ``found``.

    With ``commit``, in one transaction: each window is written by
    ``update_or_create`` on (country, run, first day), and every other
    candidate of the run in that country is deleted. Without, nothing is
    touched and the deletions are only counted.

    Args:
        country: The country.
        run_day: The run.
        found: Its windows, linked to the previous run.
        commit: Write when True.

    Returns:
        The stale candidates removed, or that would be.

    """
    held = StormCandidate.objects.filter(country=country, forecast_on=run_day)
    stale = held.exclude(first_day__in=[item.first_day for item in found])
    if not commit:
        return stale.count()
    with transaction.atomic():
        for item in found:
            StormCandidate.objects.update_or_create(
                country=country,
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
    country: str | None = None,
    commit: bool = False,
) -> Detection:
    """Find the storms in one run of the grid forecast, country by country.

    Every country the grid covers is reconciled, a country with no storm
    included, so a window a later run of the same day no longer sees is
    removed. A run with no grid records at all is left untouched: it has
    not landed, and an empty forecast is not a clear one.

    Args:
        run_day: The run: the UTC day the grid was fetched.
        thresholds: The figures to compare against; the settings' when None.
        country: Only this country, when given.
        commit: Write the candidates and remove stale ones when True.

    Returns:
        What was found, the records read and the candidates removed.

    """
    thresholds = thresholds or Thresholds.from_settings()
    totals = grid_countries(country)
    countries = set(totals)
    held = StormCandidate.objects.filter(forecast_on=run_day)
    if country:
        held = held.filter(country=country.upper())
    countries |= set(held.values_list("country", flat=True))
    runs, read = load_run(run_day, countries)
    detection = Detection(run_day=run_day, records=read)
    if not read:
        # No record at all means the run has not landed, not that the sky
        # is clear: reconciling would remove every candidate it holds.
        logger.warning("detect_storms: no grid records for the %s run", run_day)
        return detection
    yesterday = run_day - datetime.timedelta(days=1)
    for code in sorted(countries):
        found = find_country(
            code, runs.get(code, {}), run_day, totals.get(code, 0), thresholds
        )
        apply_persistence(
            found,
            StormCandidate.objects.filter(country=code, forecast_on=yesterday),
        )
        detection.removed += reconcile(code, run_day, found, commit=commit)
        detection.found.extend(found)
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
