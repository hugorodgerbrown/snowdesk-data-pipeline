"""
scripts/front_study/rules.py — The two front rule sets SNOW-1675 tests.

The authority for every definition here is the "Definitions" section of
``docs/research/2026-12-front-detection/README.md``; this docstring repeats
it. Every figure sits in ``PARAMS``.

**Steps.** Rules run at 00, 06, 12 and 18 UTC (``STEP_HOURS``). A point and
step with any input its rule set needs missing is not evaluated, and counts
against the window's coverage.

**Freezing-level rules** (method ``freezing_level``), per point and step
``t``, reading the freezing level ``FL`` and the 700 hPa wind direction
(where it blows FROM):

* **Cold:** ``FL(t) − FL(t−6h) ≤ COLD_FL_DROP_M`` (−400 m), the wind at
  ``t`` lies in ``COLD_SECTOR`` (247.5°–337.5°), and it has veered since
  ``t−6h``.
* **Warm:** ``FL(t) − FL(t−24h) ≥ WARM_FL_RISE_M`` (+500 m), the wind lies
  in ``WARM_SECTOR`` (157.5°–247.5°), it has backed since ``t−6h``, and
  the rain share of the 6 hours to ``t`` is higher than that of the 6
  hours before. Rain share is ``1 − 0.1·snowfall_cm / precipitation_mm``
  over the 6 hours, undefined below ``RAIN_MIN_MM`` (0.2 mm); an
  undefined share on either side fails the comparison.
* **Occluded:** over the five steps ``t−24h … t``, some step ``p`` strictly
  between ``t−24h`` and ``t`` has risen ``OCC_RISE_MIN_M`` to
  ``OCC_RISE_MAX_M`` (100–300 m) from an earlier step of the five, and
  ``FL(t) − FL(p) ≤ OCC_FALL_M`` (−300 m); and the wind has veered by
  ``OCC_VEER_DEG`` (30°) or more since ``t−6h``.
* A sector holds its lower edge and not its upper one, so the two never
  overlap. The turn is the signed shortest angle from the wind at
  ``t−6h`` to the wind at ``t``: positive (clockwise) is veering, negative
  backing; no turn is neither.
* Inputs: ``FL`` at the five steps, the wind direction at ``t`` and
  ``t−6h``, and hourly precipitation and snowfall for the 12 hours to
  ``t``. The points of one kind form connected areas over the whole grid
  (``grid_areas.neighbours`` / ``connected_areas``); an area of
  ``MIN_POINTS`` (10) or more is one detection.

**850 hPa method** (method ``t850``):

* ΔT850 is each point's 6-hour change in the 850 hPa temperature; its
  inputs are the temperature at ``t`` and ``t−6h``.
* The change is smoothed ``SMOOTHING_PASSES`` times (1; 1 to 3), each pass
  the mean over the point and its neighbours; a neighbour with no change
  is left out (as in SNOW-1676's ``front_detection.smooth``).
* Points whose smoothed change is ``T850_DELTA_C`` (+1.6 °C) or more are
  warm, ``−T850_DELTA_C`` or less cold. Each kind's connected areas are the
  "contour"; an area of ``T850_MIN_POINTS`` (10) or more is one detection.
* Its leading edge is the members whose projection onto the area's mean
  wind-towards vector (the speed-weighted vector mean of the members'
  700 hPa winds, plus 180°) is at or above the ``LEADING_PERCENTILE``
  (75th) percentile of the members' projections, interpolated linearly.
  An area whose winds are missing or cancel keeps every member as its
  edge.
* The sign gives the kind. Occluded fronts are not classified.

Pure apart from logging: no Django. It imports only
``apps.ingest.normalise.weather``, ``apps.weather.services.grid_areas`` and
``apps.weather.services.climate_bands``.
"""

from __future__ import annotations

import datetime
import logging
import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from apps.ingest.normalise.weather import GridHour
from apps.weather.services.grid_areas import (
    KM_PER_DEGREE,
    Adjacency,
    connected_areas,
    neighbours,
)

logger = logging.getLogger(__name__)

FREEZING_LEVEL = "freezing_level"
T850 = "t850"
METHODS: tuple[str, ...] = (FREEZING_LEVEL, T850)
METHOD_NAMES: dict[str, str] = {
    FREEZING_LEVEL: "Freezing-level rules",
    T850: "850 hPa method",
}

COLD = "cold"
WARM = "warm"
OCCLUDED = "occluded"
KINDS: tuple[str, ...] = (COLD, WARM, OCCLUDED)

# The kinds each method is judged on (Hugo, Q5: occlusions by the
# freezing-level rules only).
JUDGED_KINDS: dict[str, tuple[str, ...]] = {
    FREEZING_LEVEL: (COLD, WARM, OCCLUDED),
    T850: (COLD, WARM),
}

# Every figure the study compares against. ``score.py --calibrate`` sweeps
# the keys in ``SWEEP`` and writes its choice to ``data/params.json``.
PARAMS: dict[str, Any] = {
    # Steps.
    "STEP_HOURS": 6,
    # Freezing-level rules.
    "COLD_FL_DROP_M": -400.0,
    "COLD_SECTOR": (247.5, 337.5),
    "WARM_FL_RISE_M": 500.0,
    "WARM_SECTOR": (157.5, 247.5),
    "RAIN_MIN_MM": 0.2,
    "OCC_RISE_MIN_M": 100.0,
    "OCC_RISE_MAX_M": 300.0,
    "OCC_FALL_M": -300.0,
    "OCC_VEER_DEG": 30.0,
    "MIN_POINTS": 10,
    # 850 hPa method.
    "T850_DELTA_C": 1.6,
    "SMOOTHING_PASSES": 1,
    "T850_MIN_POINTS": 10,
    "LEADING_PERCENTILE": 75.0,
    # Passages (passages.py).
    "MERGE_HOURS": 12,
    "SIDE_SHARE": 0.25,
    # Scoring (score.py).
    "MATCH_HOURS": 6,
    "COVERAGE_MIN": 0.95,
}

# What ``score.py --calibrate`` sweeps, per method, over the calibrate
# windows only. Every other key stays as ``PARAMS`` has it.
SWEEP: dict[str, dict[str, tuple[Any, ...]]] = {
    FREEZING_LEVEL: {
        "COLD_FL_DROP_M": (-300.0, -400.0, -500.0),
        "WARM_FL_RISE_M": (400.0, 500.0, 600.0),
        "OCC_FALL_M": (-200.0, -300.0, -400.0),
        "MIN_POINTS": (5, 10, 20),
    },
    T850: {
        "T850_DELTA_C": (1.2, 1.6, 2.0),
        "SMOOTHING_PASSES": (1, 2, 3),
        "T850_MIN_POINTS": (5, 10, 20),
    },
}


@dataclass(frozen=True)
class GridPoint:
    """One storm-grid point, as ``data/grid_points.csv`` holds it."""

    id: int
    latitude: float
    longitude: float
    country: str
    region_id: str
    band: str


@dataclass(frozen=True)
class Detection:
    """One connected area of one kind at one step.

    ``edge`` is the members that place the front: the leading edge for the
    850 hPa method, every member for the freezing-level rules.
    """

    method: str
    kind: str
    time: datetime.datetime
    members: frozenset[int]
    edge: frozenset[int]


@dataclass(frozen=True)
class FreezingLevelSignal:
    """One point's freezing-level inputs at one step, already differenced.

    ``levels`` are the freezing level at ``t−24h, t−18h, t−12h, t−6h, t``.
    """

    levels: tuple[float, float, float, float, float]
    wind_now: float
    wind_turn: float
    rain_share_now: float | None
    rain_share_before: float | None

    @property
    def change_6h(self) -> float:
        """Return ``FL(t) − FL(t−6h)``."""
        return self.levels[4] - self.levels[3]

    @property
    def change_24h(self) -> float:
        """Return ``FL(t) − FL(t−24h)``."""
        return self.levels[4] - self.levels[0]


@dataclass
class StepSignals:
    """Every point's inputs at one step, for both rule sets."""

    time: datetime.datetime
    freezing_level: dict[int, FreezingLevelSignal] = field(default_factory=dict)
    changes: dict[int, float] = field(default_factory=dict)
    winds: dict[int, tuple[float, float]] = field(default_factory=dict)
    smoothed: dict[int, dict[int, float]] = field(default_factory=dict)


@dataclass
class WindowSignals:
    """One window's signals at every step, and its coverage per method."""

    steps: list[StepSignals]
    points: int
    coordinates: dict[int, tuple[float, float]]
    adjacency: Adjacency

    def coverage(self, method: str) -> float:
        """Return the share of point-steps the method could evaluate."""
        total = self.points * len(self.steps)
        if total == 0:
            return 0.0
        if method == FREEZING_LEVEL:
            evaluated = sum(len(step.freezing_level) for step in self.steps)
        else:
            evaluated = sum(len(step.changes) for step in self.steps)
        return evaluated / total


# Hours by point, then UTC time.
Hours = Mapping[int, Mapping[datetime.datetime, GridHour]]


# ---------------------------------------------------------------------------
# Time and angles
# ---------------------------------------------------------------------------


def step_times(
    start: datetime.datetime, end: datetime.datetime, step_hours: int = 6
) -> list[datetime.datetime]:
    """Return the steps from ``start`` to ``end``, both included.

    Args:
        start: The first moment, timezone-aware.
        end: The last moment, timezone-aware.
        step_hours: The step; steps fall on whole multiples of it after
            midnight UTC.

    Returns:
        The UTC steps, earliest first.

    """
    start = start.astimezone(datetime.UTC)
    end = end.astimezone(datetime.UTC)
    midnight = datetime.datetime.combine(start.date(), datetime.time(), datetime.UTC)
    step = datetime.timedelta(hours=step_hours)
    at = midnight
    while at < start:
        at += step
    steps: list[datetime.datetime] = []
    while at <= end:
        steps.append(at)
        at += step
    return steps


def turn_deg(before: float, now: float) -> float:
    """Return the signed shortest turn from ``before`` to ``now``, in degrees.

    Args:
        before: The earlier direction.
        now: The later direction.

    Returns:
        In ``[−180, 180)``: positive is clockwise (veering), negative
        anticlockwise (backing).

    """
    return ((now - before + 180.0) % 360.0) - 180.0


def in_sector(direction: float, sector: Sequence[float]) -> bool:
    """Return whether a direction lies in a sector, lower edge in, upper out.

    Args:
        direction: Degrees.
        sector: ``(lower, upper)`` degrees, clockwise from lower to upper.

    Returns:
        True inside the sector.

    """
    lower, upper = sector
    width = (upper - lower) % 360.0
    return (direction - lower) % 360.0 < width


def rain_share(
    precipitation_mm: float, snowfall_cm: float, minimum_mm: float
) -> float | None:
    """Return ``1 − 0.1·snowfall/precipitation``, or None below ``minimum_mm``.

    Args:
        precipitation_mm: The period's precipitation.
        snowfall_cm: The period's snowfall.
        minimum_mm: The least precipitation that defines a share.

    Returns:
        The rain share, or None when too little fell.

    """
    if precipitation_mm < minimum_mm:
        return None
    return 1.0 - 0.1 * snowfall_cm / precipitation_mm


# ---------------------------------------------------------------------------
# Signals
# ---------------------------------------------------------------------------


def _sum_hours(
    series: Mapping[datetime.datetime, GridHour],
    end: datetime.datetime,
    attribute: str,
) -> float | None:
    """Return one variable summed over the 6 hours ending at ``end``, or None."""
    total = 0.0
    for back in range(6):
        hour = series.get(end - datetime.timedelta(hours=back))
        value = None if hour is None else getattr(hour, attribute)
        if value is None:
            return None
        total += float(value)
    return total


def freezing_level_signal(
    series: Mapping[datetime.datetime, GridHour],
    at: datetime.datetime,
    params: Mapping[str, Any],
) -> FreezingLevelSignal | None:
    """Return one point's freezing-level inputs at ``at``, or None if any is missing.

    Args:
        series: The point's hours by UTC time.
        at: The step.
        params: The study's figures.

    Returns:
        The signal, or None when an input is missing.

    """
    step = datetime.timedelta(hours=params["STEP_HOURS"])
    levels: list[float] = []
    for back in (4, 3, 2, 1, 0):
        hour = series.get(at - back * step)
        if hour is None or hour.freezing_level_height is None:
            return None
        levels.append(float(hour.freezing_level_height))
    now, before = series.get(at), series.get(at - step)
    if (
        now is None
        or before is None
        or now.wind_direction_700hpa is None
        or before.wind_direction_700hpa is None
    ):
        return None
    sums: list[float] = []
    for end in (at, at - step):
        for attribute in ("precipitation", "snowfall"):
            value = _sum_hours(series, end, attribute)
            if value is None:
                return None
            sums.append(value)
    precip_now, snow_now, precip_before, snow_before = sums
    minimum = params["RAIN_MIN_MM"]
    return FreezingLevelSignal(
        levels=(levels[0], levels[1], levels[2], levels[3], levels[4]),
        wind_now=float(now.wind_direction_700hpa),
        wind_turn=turn_deg(
            float(before.wind_direction_700hpa), float(now.wind_direction_700hpa)
        ),
        rain_share_now=rain_share(precip_now, snow_now, minimum),
        rain_share_before=rain_share(precip_before, snow_before, minimum),
    )


def temperature_change(
    series: Mapping[datetime.datetime, GridHour],
    at: datetime.datetime,
    step_hours: int,
) -> float | None:
    """Return a point's 850 hPa change over the step ending at ``at``, or None.

    Args:
        series: The point's hours by UTC time.
        at: The step.
        step_hours: The step's length.

    Returns:
        ``T850(t) − T850(t−step)`` in °C, or None when either is missing.

    """
    now = series.get(at)
    before = series.get(at - datetime.timedelta(hours=step_hours))
    if (
        now is None
        or before is None
        or now.temperature_850hpa is None
        or before.temperature_850hpa is None
    ):
        return None
    return float(now.temperature_850hpa) - float(before.temperature_850hpa)


def grid_adjacency(
    points: Iterable[GridPoint],
) -> tuple[dict[int, tuple[float, float]], Adjacency]:
    """Return the grid's coordinates and each point's neighbours.

    Args:
        points: Every grid point.

    Returns:
        ``({pk: (lat, lon)}, {pk: neighbours})``.

    """
    coordinates = {point.id: (point.latitude, point.longitude) for point in points}
    return coordinates, neighbours(coordinates)


def prepare_window(
    hours: Hours,
    points: Sequence[GridPoint],
    steps: Sequence[datetime.datetime],
    params: Mapping[str, Any],
    adjacency: tuple[dict[int, tuple[float, float]], Adjacency] | None = None,
) -> WindowSignals:
    """Return one window's inputs at every step, for both rule sets.

    Computed once per window, so a calibration sweep re-thresholds without
    re-reading the hours.

    Args:
        hours: Every point's hours by UTC time.
        points: Every grid point.
        steps: The window's steps.
        params: The study's figures (``STEP_HOURS``, ``RAIN_MIN_MM``).
        adjacency: The grid's coordinates and neighbours; computed when None.

    Returns:
        The window's signals.

    """
    coordinates, adjacent = adjacency or grid_adjacency(points)
    prepared: list[StepSignals] = []
    for at in steps:
        signals = StepSignals(time=at)
        for point in points:
            series = hours.get(point.id, {})
            signal = freezing_level_signal(series, at, params)
            if signal is not None:
                signals.freezing_level[point.id] = signal
            change = temperature_change(series, at, params["STEP_HOURS"])
            if change is not None:
                signals.changes[point.id] = change
            hour = series.get(at)
            if (
                hour is not None
                and hour.wind_direction_700hpa is not None
                and hour.wind_speed_700hpa is not None
            ):
                signals.winds[point.id] = (
                    float(hour.wind_direction_700hpa),
                    float(hour.wind_speed_700hpa),
                )
        prepared.append(signals)
    return WindowSignals(
        steps=prepared,
        points=len(points),
        coordinates=coordinates,
        adjacency=adjacent,
    )


# ---------------------------------------------------------------------------
# Freezing-level rules
# ---------------------------------------------------------------------------


def is_cold(signal: FreezingLevelSignal, params: Mapping[str, Any]) -> bool:
    """Return whether a point meets the cold rule."""
    return (
        signal.change_6h <= params["COLD_FL_DROP_M"]
        and in_sector(signal.wind_now, params["COLD_SECTOR"])
        and signal.wind_turn > 0
    )


def is_warm(signal: FreezingLevelSignal, params: Mapping[str, Any]) -> bool:
    """Return whether a point meets the warm rule."""
    return (
        signal.change_24h >= params["WARM_FL_RISE_M"]
        and in_sector(signal.wind_now, params["WARM_SECTOR"])
        and signal.wind_turn < 0
        and signal.rain_share_now is not None
        and signal.rain_share_before is not None
        and signal.rain_share_now > signal.rain_share_before
    )


def is_occluded(signal: FreezingLevelSignal, params: Mapping[str, Any]) -> bool:
    """Return whether a point meets the occluded rule (a first-pass reading)."""
    if signal.wind_turn < params["OCC_VEER_DEG"]:
        return False
    levels = signal.levels
    for peak in (1, 2, 3):
        if levels[4] - levels[peak] > params["OCC_FALL_M"]:
            continue
        for start in range(peak):
            rise = levels[peak] - levels[start]
            if params["OCC_RISE_MIN_M"] <= rise <= params["OCC_RISE_MAX_M"]:
                return True
    return False


FREEZING_LEVEL_RULES = {COLD: is_cold, WARM: is_warm, OCCLUDED: is_occluded}


def detect_freezing_level(
    step: StepSignals, adjacency: Adjacency, params: Mapping[str, Any]
) -> list[Detection]:
    """Return the freezing-level rules' detections at one step.

    Args:
        step: Every point's signals at the step.
        adjacency: Every point's neighbours.
        params: The study's figures.

    Returns:
        One detection per connected area of ``MIN_POINTS`` or more, per kind.

    """
    found: list[Detection] = []
    for kind, rule in FREEZING_LEVEL_RULES.items():
        members = [
            pk for pk, signal in step.freezing_level.items() if rule(signal, params)
        ]
        for area in connected_areas(members, adjacency):
            if len(area) >= params["MIN_POINTS"]:
                found.append(Detection(FREEZING_LEVEL, kind, step.time, area, area))
    return found


# ---------------------------------------------------------------------------
# 850 hPa method
# ---------------------------------------------------------------------------


def smooth(
    changes: Mapping[int, float], adjacency: Mapping[int, Iterable[int]], passes: int
) -> dict[int, float]:
    """Return the changes averaged over each point and its neighbours.

    Each pass replaces a point's value with the mean of its own and its
    neighbours' values from the pass before; a neighbour with no value is
    left out, and a point with none of its own stays missing.

    Args:
        changes: ``{point: change}``.
        adjacency: Every point's neighbours, the point itself excluded.
        passes: How many passes; 0 leaves the changes as they are.

    Returns:
        The smoothed changes, for the same points.

    """
    current = dict(changes)
    for _ in range(max(passes, 0)):
        smoothed: dict[int, float] = {}
        for pk, value in current.items():
            values = [value] + [
                current[other] for other in adjacency.get(pk, ()) if other in current
            ]
            smoothed[pk] = sum(values) / len(values)
        current = smoothed
    return current


def mean_towards(
    members: Iterable[int], winds: Mapping[int, tuple[float, float]]
) -> float | None:
    """Return the way the members' mean 700 hPa wind moves the air.

    Args:
        members: The area's points.
        winds: ``{point: (from-direction, speed)}``.

    Returns:
        The speed-weighted vector mean's direction plus 180°, in
        ``[0, 360)``; None when no member has a wind or they cancel.

    """
    east = north = 0.0
    for pk in members:
        if pk not in winds:
            continue
        direction, speed = winds[pk]
        east += speed * math.sin(math.radians(direction))
        north += speed * math.cos(math.radians(direction))
    if math.hypot(east, north) < 1e-9:
        return None
    return (math.degrees(math.atan2(east, north)) + 180.0) % 360.0


def percentile(values: Sequence[float], q: float) -> float:
    """Return the ``q``-th percentile of ``values``, interpolated linearly.

    Args:
        values: A non-empty sequence.
        q: The percentile, 0 to 100.

    Returns:
        The value at rank ``(n − 1)·q/100`` of the sorted values.

    """
    ordered = sorted(values)
    rank = (len(ordered) - 1) * q / 100.0
    low = math.floor(rank)
    high = min(low + 1, len(ordered) - 1)
    fraction = rank - low
    return ordered[low] + (ordered[high] - ordered[low]) * fraction


def leading_edge(
    area: frozenset[int],
    coordinates: Mapping[int, tuple[float, float]],
    winds: Mapping[int, tuple[float, float]],
    percentile_q: float,
) -> frozenset[int]:
    """Return the members furthest along the area's mean wind-towards vector.

    Args:
        area: The connected area.
        coordinates: ``{point: (lat, lon)}``.
        winds: ``{point: (from-direction, speed)}``.
        percentile_q: The percentile a member's projection must reach.

    Returns:
        The members at or above the percentile; every member when the
        winds are missing or cancel.

    """
    towards = mean_towards(area, winds)
    if towards is None:
        return area
    east = math.sin(math.radians(towards))
    north = math.cos(math.radians(towards))
    mean_lat = sum(coordinates[pk][0] for pk in area) / len(area)
    squeeze = math.cos(math.radians(mean_lat))
    projections = {
        pk: KM_PER_DEGREE
        * (coordinates[pk][1] * squeeze * east + coordinates[pk][0] * north)
        for pk in area
    }
    threshold = percentile(list(projections.values()), percentile_q)
    return frozenset(
        pk for pk, value in projections.items() if value >= threshold - 1e-9
    )


def detect_t850(
    step: StepSignals,
    coordinates: Mapping[int, tuple[float, float]],
    adjacency: Adjacency,
    params: Mapping[str, Any],
) -> list[Detection]:
    """Return the 850 hPa method's detections at one step.

    Args:
        step: Every point's signals at the step; its smoothed changes are
            cached on it per number of passes.
        coordinates: ``{point: (lat, lon)}``.
        adjacency: Every point's neighbours.
        params: The study's figures.

    Returns:
        One warm or cold detection per connected area of
        ``T850_MIN_POINTS`` or more, with its leading edge.

    """
    passes = int(params["SMOOTHING_PASSES"])
    if passes not in step.smoothed:
        step.smoothed[passes] = smooth(step.changes, adjacency, passes)
    smoothed = step.smoothed[passes]
    delta = params["T850_DELTA_C"]
    kinds = {
        WARM: [pk for pk, value in smoothed.items() if value >= delta],
        COLD: [pk for pk, value in smoothed.items() if value <= -delta],
    }
    found: list[Detection] = []
    for kind, members in kinds.items():
        for area in connected_areas(members, adjacency):
            if len(area) < params["T850_MIN_POINTS"]:
                continue
            edge = leading_edge(
                area, coordinates, step.winds, params["LEADING_PERCENTILE"]
            )
            found.append(Detection(T850, kind, step.time, area, edge))
    return found


def detect_window(
    signals: WindowSignals, method: str, params: Mapping[str, Any]
) -> list[Detection]:
    """Return one method's detections at every step of a window.

    Args:
        signals: The window's prepared signals.
        method: ``FREEZING_LEVEL`` or ``T850``.
        params: The study's figures.

    Returns:
        The detections, by step.

    """
    found: list[Detection] = []
    for step in signals.steps:
        if method == FREEZING_LEVEL:
            found.extend(detect_freezing_level(step, signals.adjacency, params))
        else:
            found.extend(
                detect_t850(step, signals.coordinates, signals.adjacency, params)
            )
    return found
