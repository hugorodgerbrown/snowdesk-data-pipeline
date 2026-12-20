"""
apps/weather/services/front_detection.py — Find fronts on the storm grid (SNOW-1676).

Reads the storm grid's latest run hour by hour — the ``GridHourly`` rows
``fetch_storm_grid`` kept for one UTC day — and finds, on the whole grid,
the warm and cold fronts in each ``FRONT_STEP_HOURS`` snapshot of it, on
every day of the forecast. Each one found is a ``Front``. Nothing is sent
from it: this is a shadow run for staff to inspect.

  find_fronts(grid, hours, run_day, parameters)
      Pure: every snapshot's fronts, described.

  temperature_changes(hours, at, step_hours)
      Pure: each point's 850 hPa change over one snapshot.

  smooth(changes, adjacency, passes)
      Pure: the changes averaged over each point and its neighbours.

  downwind_neighbour(pk, grid, adjacency, wind)
      Pure: the neighbour the 700 hPa wind moves a point towards.

  movement_direction(from_deg)
      Pure: a FROM direction turned into the way the air moves.

  load_run_hours(run_day, step_hours)
      One run's hours, by snapshot time and point.

  reconcile_fronts(run_day, found, commit=…)
      Make the run's fronts exactly ``found``, and mark the run.

  detect_fronts(run_day, …)
      The whole pass; raises ``RunMissing`` when the run has no rows.

  storms_for_front(front) / fronts_for_storm(storm)
      The approximate link between a front and a storm.

**The rules**, and why
(``docs/decisions/fronts-are-stored-snapshots-of-the-latest-grid-run.md``):

* A snapshot at hour ``t`` (a multiple of ``FRONT_STEP_HOURS`` after the
  run day's midnight UTC) needs each point's 850 hPa temperature at ``t``
  and at ``t - FRONT_STEP_HOURS``; a point lacking either has no change
  and is dropped, and a snapshot with no change left is skipped.
* ``FRONT_SMOOTHING`` passes each replace a point's change with the mean
  of its own and its ``grid_areas.neighbours``' changes; a neighbour with
  no change is left out, and a point with none stays missing.
* A point is warm when its smoothed change is ``FRONT_DELTA_C`` or more,
  cold when it is ``-FRONT_DELTA_C`` or less.
* Within one kind, a point is dropped when its downwind neighbour is a
  point of the same kind, so only the leading edge is left. The downwind
  neighbour is the neighbour whose bearing lies within 45° of the way the
  700 hPa wind at that point and hour moves the air (its FROM direction
  plus 180°), the closest in angle, then the nearest, then the lowest
  (lat, lon). A point with no wind, a calm one, or no such neighbour is
  kept. The other kind neither links nor suppresses.
* The leading-edge points of each kind form connected areas
  (``grid_areas.connected_areas``); each of ``FRONT_AREA_POINTS`` or more
  is one front. Its direction is the speed-weighted vector mean of its
  points' winds (``forecast_record._wind_direction``, the helper behind
  ``storm_detection.steering_direction``) plus 180°; None when the winds
  are missing or cancel.
* Occluded fronts are off (``FRONT_OCCLUDED_ENABLED``) until SNOW-1675
  gives a rule; with the setting on, none is found yet and a warning says so.

**Snapshots, not tracks.** ``GridHourly`` keeps only the latest run, so a
run's fronts are rewritten whole and nothing links one snapshot to the
next. A snapshot is keyed by (run, ``valid_to``, kind, anchor), the
anchor its smallest (lat, lon): areas of one kind at one time are
disjoint, so their anchors differ.

**The storm link is approximate.** A front and a storm match when they
come from the same run, the front's ``valid_to`` UTC date falls in the
storm's days, and they share a country. No foreign key holds it.
"""

from __future__ import annotations

import datetime
import logging
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.db import transaction

from apps.weather.models import Front, FrontRun, GridHourly, StormCandidate
from apps.weather.services.forecast_record import _wind_direction
from apps.weather.services.grid_areas import (
    Adjacency,
    Coordinate,
    connected_areas,
    distance_km,
)
from apps.weather.services.storm_detection import GridSpot, grid_adjacency, load_grid

logger = logging.getLogger(__name__)

Kind = Front.Kind

# A neighbour is downwind when its bearing is within this of the movement.
DOWNWIND_CONE_DEG = 45.0

# What staff read beside every front-storm link.
LINK_LABEL = "approximate: same run, same day, shared country"


class RunMissing(Exception):
    """The run asked for has no grid hours: it has not landed."""


@dataclass(frozen=True)
class PointHour:
    """One grid point's values at one hour: what front detection reads."""

    temperature_850_c: float | None
    wind_direction_700_deg: float | None
    wind_speed_700_kmh: float | None


# {snapshot time (UTC): {grid point pk: its hour}}.
RunHours = dict[datetime.datetime, dict[int, PointHour]]


@dataclass(frozen=True)
class FrontParameters:
    """The figures front detection compares against."""

    delta_c: float
    smoothing: int
    area_points: int
    step_hours: int
    occluded_enabled: bool = False

    @classmethod
    def from_settings(
        cls,
        delta_c: float | None = None,
        area_points: int | None = None,
        smoothing: int | None = None,
    ) -> FrontParameters:
        """Return the parameters: each given one, else its setting."""
        return cls(
            delta_c=settings.FRONT_DELTA_C if delta_c is None else delta_c,
            smoothing=settings.FRONT_SMOOTHING if smoothing is None else smoothing,
            area_points=(
                settings.FRONT_AREA_POINTS if area_points is None else area_points
            ),
            step_hours=settings.FRONT_STEP_HOURS,
            occluded_enabled=settings.FRONT_OCCLUDED_ENABLED,
        )


@dataclass
class FrontFound:
    """One front snapshot found by a run, ready to be written."""

    forecast_on: datetime.date
    kind: str
    valid_from: datetime.datetime
    valid_to: datetime.datetime
    points: list[list[float]]
    countries: list[str]
    mean_direction_deg: float | None
    mean_change_c: float

    @property
    def anchor(self) -> tuple[float, float]:
        """Return its smallest (lat, lon) point."""
        latitude, longitude = self.points[0]
        return (latitude, longitude)

    def key(self) -> tuple[datetime.date, datetime.datetime, str, float, float]:
        """Return its snapshot key: run, ``valid_to``, kind and anchor."""
        return (self.forecast_on, self.valid_to, self.kind, *self.anchor)

    def lookup(self) -> dict[str, Any]:
        """Return its key as model field values."""
        latitude, longitude = self.anchor
        return {
            "forecast_on": self.forecast_on,
            "valid_to": self.valid_to,
            "kind": self.kind,
            "anchor_latitude": latitude,
            "anchor_longitude": longitude,
        }

    def defaults(self) -> dict[str, Any]:
        """Return its written fields, all but its key."""
        return {
            "valid_from": self.valid_from,
            "countries": self.countries,
            "points": self.points,
            "mean_direction_deg": self.mean_direction_deg,
            "mean_change_c": self.mean_change_c,
        }

    def to_string(self) -> str:
        """Return one line naming the front, its hours, countries and size."""
        where = ", ".join(self.countries) or "no country"
        heading = (
            "no direction"
            if self.mean_direction_deg is None
            else f"moving towards {self.mean_direction_deg:.0f}°"
        )
        return (
            f"{Kind(self.kind).label} {where} {self.valid_from:%m-%d %H:%M}.."
            f"{self.valid_to:%H:%M}: {len(self.points)} points, "
            f"{self.mean_change_c:+.1f} °C, {heading}"
        )


@dataclass
class FrontDetection:
    """What one run of ``detect_fronts`` found, and what it removed."""

    run_day: datetime.date
    rows: int = 0
    found: list[FrontFound] = field(default_factory=list)
    removed: int = 0

    def by_kind(self) -> dict[str, int]:
        """Return how many fronts of each kind were found, zeros included."""
        counts = dict.fromkeys(Kind.values, 0)
        for item in self.found:
            counts[item.kind] += 1
        return counts


# ---------------------------------------------------------------------------
# Pure: one snapshot
# ---------------------------------------------------------------------------


def temperature_changes(
    hours: Mapping[datetime.datetime, Mapping[int, PointHour]],
    at: datetime.datetime,
    step_hours: int,
) -> dict[int, float]:
    """Return each point's 850 hPa change from ``step_hours`` before ``at``.

    Args:
        hours: The run's hours by time and point.
        at: The snapshot's end, ``valid_to``.
        step_hours: The snapshot's length.

    Returns:
        ``{point pk: change in °C}``; a point lacking a temperature at
        either hour is left out.

    """
    now = hours.get(at, {})
    before = hours.get(at - datetime.timedelta(hours=step_hours), {})
    changes: dict[int, float] = {}
    for pk, hour in now.items():
        earlier = before.get(pk)
        if (
            hour.temperature_850_c is None
            or earlier is None
            or earlier.temperature_850_c is None
        ):
            continue
        changes[pk] = hour.temperature_850_c - earlier.temperature_850_c
    return changes


def smooth(
    changes: Mapping[int, float], adjacency: Mapping[int, Iterable[int]], passes: int
) -> dict[int, float]:
    """Return the changes averaged over each point and its neighbours.

    Each pass replaces a point's value with the mean of its own and its
    neighbours' values from the pass before. A neighbour with no value is
    left out of the mean; a point with none of its own stays missing.

    Args:
        changes: ``{point pk: change}``.
        adjacency: Every point's neighbours, the point itself excluded.
        passes: How many passes; 0 leaves the changes as they are.

    Returns:
        The smoothed changes, for the same points.

    """
    current = dict(changes)
    for _ in range(max(passes, 0)):
        current = {
            pk: _mean(
                [value]
                + [
                    current[other]
                    for other in adjacency.get(pk, ())
                    if other in current
                ]
            )
            for pk, value in current.items()
        }
    return current


def _mean(values: Sequence[float]) -> float:
    """Return the arithmetic mean of a non-empty sequence."""
    return sum(values) / len(values)


def movement_direction(from_deg: float | None) -> float | None:
    """Return the way the air moves, from a direction it blows FROM.

    Args:
        from_deg: Where the wind blows from, in degrees, or None.

    Returns:
        ``(from + 180) mod 360``, or None when there is no direction.

    """
    if from_deg is None:
        return None
    return round((from_deg + 180.0) % 360.0, 1)


def bearing_deg(a: Coordinate, b: Coordinate) -> float:
    """Return the initial great-circle bearing from ``a`` to ``b``, in degrees.

    Args:
        a: The start's (latitude, longitude).
        b: The end's (latitude, longitude).

    Returns:
        The bearing in ``[0, 360)``, clockwise from north.

    """
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    d_lon = lon2 - lon1
    east = math.sin(d_lon) * math.cos(lat2)
    north = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(
        lat2
    ) * math.cos(d_lon)
    return math.degrees(math.atan2(east, north)) % 360.0


def _angle_between(a: float, b: float) -> float:
    """Return the smaller angle between two bearings, in degrees."""
    difference = abs(a - b) % 360.0
    return min(difference, 360.0 - difference)


def _point_movement(hour: PointHour | None) -> float | None:
    """Return the way one point's 700 hPa wind moves the air, or None when calm."""
    if hour is None:
        return None
    entry = {
        "wind_direction_700_deg": hour.wind_direction_700_deg,
        "wind_speed_700_kmh": hour.wind_speed_700_kmh,
    }
    return movement_direction(
        _wind_direction([entry], "wind_direction_700_deg", "wind_speed_700_kmh")
    )


def downwind_neighbour(
    pk: int,
    grid: Mapping[int, GridSpot],
    adjacency: Mapping[int, Iterable[int]],
    hour: PointHour | None,
) -> int | None:
    """Return the neighbour the 700 hPa wind moves a point's air towards.

    Of the neighbours whose bearing is within ``DOWNWIND_CONE_DEG`` of the
    movement, the closest in angle, then the nearest, then the lowest
    (lat, lon).

    Args:
        pk: The point.
        grid: Every grid point.
        adjacency: Every point's neighbours.
        hour: The point's values at the snapshot's hour.

    Returns:
        The neighbour's pk, or None with no wind, a calm one, or no
        neighbour in the cone.

    """
    movement = _point_movement(hour)
    if movement is None:
        return None
    here = (grid[pk].latitude, grid[pk].longitude)
    best: tuple[float, float, float, float] | None = None
    chosen: int | None = None
    for other in adjacency.get(pk, ()):
        there = (grid[other].latitude, grid[other].longitude)
        angle = _angle_between(bearing_deg(here, there), movement)
        if angle > DOWNWIND_CONE_DEG:
            continue
        rank = (angle, distance_km(here, there), there[0], there[1])
        if best is None or rank < best:
            best, chosen = rank, other
    return chosen


def leading_edge(
    members: frozenset[int],
    grid: Mapping[int, GridSpot],
    adjacency: Mapping[int, Iterable[int]],
    hour_points: Mapping[int, PointHour],
) -> frozenset[int]:
    """Return the members whose downwind neighbour is not a member.

    Args:
        members: One kind's front points at one snapshot.
        grid: Every grid point.
        adjacency: Every point's neighbours.
        hour_points: Every point's values at the snapshot's hour.

    Returns:
        The leading-edge points.

    """
    return frozenset(
        pk
        for pk in members
        if downwind_neighbour(pk, grid, adjacency, hour_points.get(pk)) not in members
    )


def front_direction(
    area: Iterable[int], hour_points: Mapping[int, PointHour]
) -> float | None:
    """Return the way a front moves: its points' mean 700 hPa wind plus 180°.

    Args:
        area: The front's points.
        hour_points: Every point's values at the snapshot's hour.

    Returns:
        The direction in ``[0, 360)``, or None when the winds are missing
        or cancel.

    """
    entries = [
        {
            "wind_direction_700_deg": hour.wind_direction_700_deg,
            "wind_speed_700_kmh": hour.wind_speed_700_kmh,
        }
        for pk in area
        if (hour := hour_points.get(pk)) is not None
    ]
    return movement_direction(
        _wind_direction(entries, "wind_direction_700_deg", "wind_speed_700_kmh")
    )


def snapshot_times(
    hours: Iterable[datetime.datetime], run_day: datetime.date, step_hours: int
) -> list[datetime.datetime]:
    """Return the times a snapshot can end at: a step after an earlier one.

    A snapshot starts no earlier than the run's midnight. Since SNOW-1708
    a run's hours also hold the day before it, for the weather map's
    air-change wash; those hours start no snapshot, so the stored fronts
    are what they were.

    Args:
        hours: The run's hours.
        run_day: The run.
        step_hours: The snapshot's length.

    Returns:
        Sorted times ``t`` held with ``t - step_hours`` also held, and
        ``t - step_hours`` on or after the run's midnight.

    """
    held = set(hours)
    step = datetime.timedelta(hours=step_hours)
    midnight = datetime.datetime.combine(run_day, datetime.time(), tzinfo=datetime.UTC)
    return sorted(
        t
        for t in held
        if _aligned(t, run_day, step_hours)
        and t - step in held
        and t - step >= midnight
    )


def _aligned(at: datetime.datetime, run_day: datetime.date, step_hours: int) -> bool:
    """Return whether ``at`` is a whole number of steps after the run's midnight."""
    midnight = datetime.datetime.combine(run_day, datetime.time(), tzinfo=datetime.UTC)
    seconds = (at - midnight).total_seconds()
    return seconds % (step_hours * 3600) == 0


def find_fronts(
    grid: Mapping[int, GridSpot],
    hours: RunHours,
    run_day: datetime.date,
    parameters: FrontParameters,
    adjacency: Adjacency | None = None,
) -> list[FrontFound]:
    """Return every snapshot's fronts in one run, on the whole grid.

    Args:
        grid: Every grid point.
        hours: The run's hours by time and point.
        run_day: The run.
        parameters: The figures to compare against.
        adjacency: Every point's neighbours; computed from ``grid`` when None.

    Returns:
        The fronts found, by ``valid_to``, then kind, then anchor.

    """
    if parameters.occluded_enabled:
        logger.warning(
            "find_fronts: FRONT_OCCLUDED_ENABLED is on, but there is no occluded "
            "rule yet (SNOW-1675); none are found"
        )
    adjacency = grid_adjacency(grid) if adjacency is None else adjacency
    step = datetime.timedelta(hours=parameters.step_hours)
    found: list[FrontFound] = []
    for at in snapshot_times(hours, run_day, parameters.step_hours):
        changes = temperature_changes(hours, at, parameters.step_hours)
        if not changes:
            continue
        smoothed = smooth(changes, adjacency, parameters.smoothing)
        kinds = {
            Kind.WARM: frozenset(
                pk for pk, value in smoothed.items() if value >= parameters.delta_c
            ),
            Kind.COLD: frozenset(
                pk for pk, value in smoothed.items() if value <= -parameters.delta_c
            ),
        }
        for kind, members in kinds.items():
            edge = leading_edge(members, grid, adjacency, hours[at])
            for area in connected_areas(edge, adjacency):
                if len(area) < parameters.area_points:
                    continue
                found.append(
                    _describe(
                        area,
                        kind,
                        grid,
                        smoothed,
                        hours[at],
                        run_day,
                        valid_from=at - step,
                        valid_to=at,
                    )
                )
    return sorted(found, key=lambda item: (item.valid_to, item.kind, item.anchor))


def _describe(
    area: frozenset[int],
    kind: str,
    grid: Mapping[int, GridSpot],
    smoothed: Mapping[int, float],
    hour_points: Mapping[int, PointHour],
    run_day: datetime.date,
    *,
    valid_from: datetime.datetime,
    valid_to: datetime.datetime,
) -> FrontFound:
    """Return one area of leading-edge points as a front snapshot."""
    points = sorted([grid[pk].latitude, grid[pk].longitude] for pk in area)
    countries = sorted({grid[pk].country for pk in area} - {""})
    return FrontFound(
        forecast_on=run_day,
        kind=str(kind),
        valid_from=valid_from,
        valid_to=valid_to,
        points=points,
        countries=countries,
        mean_direction_deg=front_direction(area, hour_points),
        mean_change_c=round(_mean([smoothed[pk] for pk in area]), 2),
    )


# ---------------------------------------------------------------------------
# Reading and writing a run
# ---------------------------------------------------------------------------


def _column(hours: Mapping[str, Any], name: str, index: int) -> float | None:
    """Return one column's value at ``index``, or None when it is not there."""
    values = hours.get(name)
    if not isinstance(values, list) or index >= len(values):
        return None
    value = values[index]
    return None if value is None else float(value)


def load_run_hours(run_day: datetime.date, step_hours: int) -> tuple[RunHours, int]:
    """Return one run's hours, by snapshot time and point.

    Only ``GridHourly`` rows of that run are read: a point whose row holds
    an older run takes no part. Only hours a whole number of steps after
    the run's midnight are kept.

    Args:
        run_day: The run: the UTC day of the grid's hours.
        step_hours: The snapshot's length.

    Returns:
        ``{time: {point pk: PointHour}}`` and the rows read.

    """
    run: RunHours = defaultdict(dict)
    read = 0
    rows = GridHourly.objects.filter(forecast_on=run_day).values_list(
        "grid_point_id", "hours"
    )
    for point_id, hours in rows:
        read += 1
        times = hours.get("time") if isinstance(hours, dict) else None
        if not isinstance(times, list):
            continue
        for index, stamp in enumerate(times):
            at = datetime.datetime.fromisoformat(stamp).astimezone(datetime.UTC)
            if not _aligned(at, run_day, step_hours):
                continue
            run[at][point_id] = PointHour(
                temperature_850_c=_column(hours, "temperature_850hpa", index),
                wind_direction_700_deg=_column(hours, "wind_direction_700hpa", index),
                wind_speed_700_kmh=_column(hours, "wind_speed_700hpa", index),
            )
    return dict(run), read


def _front_key(
    front: Front,
) -> tuple[datetime.date, datetime.datetime, str, float, float]:
    """Return a stored front's snapshot key."""
    return (
        front.forecast_on,
        front.valid_to,
        front.kind,
        front.anchor_latitude,
        front.anchor_longitude,
    )


def reconcile_fronts(
    run_day: datetime.date, found: Sequence[FrontFound], *, commit: bool
) -> int:
    """Make the run's fronts exactly ``found``, and mark the run.

    With ``commit``, in one transaction: the run's ``FrontRun`` marker is
    written with how many fronts it holds, each front by
    ``update_or_create`` on its snapshot key, and every other front of the
    run is deleted. Without, nothing is touched and the deletions are only
    counted. Re-running a run is idempotent.

    Args:
        run_day: The run.
        found: Its fronts.
        commit: Write when True.

    Returns:
        The stale fronts removed, or that would be.

    """
    wanted = {item.key() for item in found}
    stale = [
        front.pk
        for front in Front.objects.for_run(run_day).only(
            "pk",
            "forecast_on",
            "valid_to",
            "kind",
            "anchor_latitude",
            "anchor_longitude",
        )
        if _front_key(front) not in wanted
    ]
    if not commit:
        return len(stale)
    with transaction.atomic():
        FrontRun.objects.update_or_create(
            forecast_on=run_day, defaults={"fronts_found": len(found)}
        )
        for item in found:
            Front.objects.update_or_create(**item.lookup(), defaults=item.defaults())
        removed, _ = Front.objects.filter(pk__in=stale).delete()
    return removed


def latest_run() -> datetime.date | None:
    """Return the newest run any grid point holds hours for, or None."""
    return (
        GridHourly.objects.order_by("-forecast_on")
        .values_list("forecast_on", flat=True)
        .first()
    )


def _has_a_change(hours: RunHours, step_hours: int) -> bool:
    """Return whether any point has a temperature at both ends of a snapshot.

    Args:
        hours: One run's hours, by snapshot time and point.
        step_hours: The snapshot's length.

    Returns:
        True when at least one 6-hour change can be computed.

    """
    step = datetime.timedelta(hours=step_hours)
    for at, points in hours.items():
        before = hours.get(at - step)
        if not before:
            continue
        for point_id, now in points.items():
            then = before.get(point_id)
            if (
                then is not None
                and now.temperature_850_c is not None
                and then.temperature_850_c is not None
            ):
                return True
    return False


def detect_fronts(
    run_day: datetime.date,
    *,
    parameters: FrontParameters | None = None,
    commit: bool = False,
) -> FrontDetection:
    """Find the fronts in one run of the grid's hours, on the whole grid.

    The run is reconciled as a whole, a run with no front included, so a
    front a refined run no longer has is removed.

    Args:
        run_day: The run: the UTC day of the grid's hours.
        parameters: The figures to compare against; the settings' when None.
        commit: Write the fronts and remove stale ones when True.

    Returns:
        What was found, the rows read and the fronts removed.

    Raises:
        RunMissing: No grid point has an 850 hPa temperature at both ends
            of any snapshot (no rows, no times on the step grid, or no
            temperatures), so nothing is written: an empty forecast is not
            a calm one.

    """
    parameters = parameters or FrontParameters.from_settings()
    hours, read = load_run_hours(run_day, parameters.step_hours)
    if not _has_a_change(hours, parameters.step_hours):
        raise RunMissing(f"no usable grid hours for the {run_day} run")
    found = find_fronts(load_grid(), hours, run_day, parameters)
    detection = FrontDetection(run_day=run_day, rows=read, found=found)
    detection.removed = reconcile_fronts(run_day, found, commit=commit)
    logger.info(
        "detect_fronts: run=%s rows=%d found=%d removed=%d commit=%s",
        run_day,
        read,
        len(found),
        detection.removed,
        commit,
    )
    return detection


# ---------------------------------------------------------------------------
# The approximate link to storms
# ---------------------------------------------------------------------------


def _shares_country(a: Iterable[str] | None, b: Iterable[str] | None) -> bool:
    """Return whether two country lists have a code in common."""
    return bool(set(a or []) & set(b or []))


def storms_for_front(front: Front) -> list[StormCandidate]:
    """Return the storms a front approximately crosses.

    Same run, the front's ``valid_to`` UTC date within the storm's days,
    and a shared country (``LINK_LABEL``).

    Args:
        front: The front.

    Returns:
        The matching storms, earliest first; none for a front outside
        every storm's days.

    """
    day = front.valid_to.astimezone(datetime.UTC).date()
    storms = StormCandidate.objects.filter(
        forecast_on=front.forecast_on, first_day__lte=day, last_day__gte=day
    ).order_by("first_day")
    return [
        storm for storm in storms if _shares_country(storm.countries, front.countries)
    ]


def fronts_for_storm(storm: StormCandidate) -> list[Front]:
    """Return the fronts that approximately cross a storm.

    The inverse of ``storms_for_front``: same run, a ``valid_to`` whose
    UTC date is within the storm's days, and a shared country.

    Args:
        storm: The storm candidate.

    Returns:
        The matching fronts, earliest first.

    """
    start = datetime.datetime.combine(
        storm.first_day, datetime.time(), tzinfo=datetime.UTC
    )
    end = datetime.datetime.combine(
        storm.last_day + datetime.timedelta(days=1),
        datetime.time(),
        tzinfo=datetime.UTC,
    )
    fronts = (
        Front.objects.for_run(storm.forecast_on)
        .filter(valid_to__gte=start, valid_to__lt=end)
        .order_by("valid_to", "kind")
    )
    return [
        front for front in fronts if _shares_country(front.countries, storm.countries)
    ]
