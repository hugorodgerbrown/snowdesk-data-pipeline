"""
tests/scripts/front_study/test_rules.py — The two front rule sets (SNOW-1675).

scripts/front_study/rules.py holds the freezing-level rules and the 850 hPa
method, each defined in docs/research/2026-12-front-detection/README.md.
Each threshold is tested on both sides, and the 850 hPa pieces SNOW-1676
also has (the 6-hour change, the smoothing, the ±1.6 °C split) are checked
against ``apps.weather.services.front_detection`` on one fixture.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from apps.ingest.normalise.weather import GridHour
from apps.weather.services import front_detection
from scripts.front_study import rules
from scripts.front_study.rules import (
    COLD,
    FREEZING_LEVEL,
    OCCLUDED,
    PARAMS,
    T850,
    WARM,
    FreezingLevelSignal,
    StepSignals,
)
from tests.scripts.front_study.helpers import T0, hours_for, lattice


def _signal(**overrides: Any) -> FreezingLevelSignal:
    """Return a freezing-level signal at ``T0`` built from ``hours_for``."""
    signal = rules.freezing_level_signal(hours_for(T0, **overrides), T0, PARAMS)
    assert signal is not None
    return signal


def _params(**overrides: Any) -> dict[str, Any]:
    """Return ``PARAMS`` with some figures changed."""
    return {**PARAMS, **overrides}


# ---------------------------------------------------------------------------
# Freezing-level rules
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("drop", "expected"), [(-399.0, False), (-400.0, True)])
def test_cold_fires_at_a_400_m_drop(drop: float, expected: bool) -> None:
    levels = (2000.0, 2000.0, 2000.0, 2000.0, 2000.0 + drop)
    signal = _signal(levels=levels, wind_before=270.0, wind_now=290.0)
    assert rules.is_cold(signal, PARAMS) is expected


@pytest.mark.parametrize(
    ("wind_now", "expected"),
    [(247.4, False), (247.5, True), (337.4, True), (337.5, False)],
)
def test_cold_sector_holds_its_lower_edge_only(wind_now: float, expected: bool) -> None:
    levels = (2000.0, 2000.0, 2000.0, 2000.0, 1500.0)
    signal = _signal(levels=levels, wind_before=wind_now - 10, wind_now=wind_now)
    assert rules.is_cold(signal, PARAMS) is expected


def test_cold_needs_the_wind_to_veer() -> None:
    levels = (2000.0, 2000.0, 2000.0, 2000.0, 1500.0)
    assert not rules.is_cold(
        _signal(levels=levels, wind_before=300, wind_now=290), PARAMS
    )
    assert not rules.is_cold(
        _signal(levels=levels, wind_before=290, wind_now=290), PARAMS
    )


def _warm(**overrides: Any) -> FreezingLevelSignal:
    """Return a signal that meets the warm rule unless overridden."""
    values: dict[str, Any] = {
        "levels": (1500.0, 1600.0, 1700.0, 1800.0, 2000.0),
        "wind_before": 220.0,
        "wind_now": 200.0,
        "precip_before": 6.0,
        "snow_before": 6.0,
        "precip_now": 6.0,
        "snow_now": 1.0,
    }
    return _signal(**{**values, **overrides})


@pytest.mark.parametrize(("rise", "expected"), [(499.0, False), (500.0, True)])
def test_warm_fires_at_a_500_m_rise_over_24_hours(rise: float, expected: bool) -> None:
    signal = _warm(levels=(1500.0, 1600.0, 1700.0, 1800.0, 1500.0 + rise))
    assert rules.is_warm(signal, PARAMS) is expected


@pytest.mark.parametrize(
    ("wind_now", "expected"),
    [(157.4, False), (157.5, True), (247.4, True), (247.5, False)],
)
def test_warm_sector_holds_its_lower_edge_only(wind_now: float, expected: bool) -> None:
    signal = _warm(wind_before=wind_now + 10, wind_now=wind_now)
    assert rules.is_warm(signal, PARAMS) is expected


def test_warm_needs_the_wind_to_back() -> None:
    assert not rules.is_warm(_warm(wind_before=190, wind_now=200), PARAMS)


def test_warm_needs_a_rising_rain_share() -> None:
    # 6 mm with 6 cm of snow before (share 0.9), 6 mm with 6 cm now: equal.
    assert not rules.is_warm(_warm(snow_now=6.0), PARAMS)


def test_rain_share_is_undefined_below_0_2_mm() -> None:
    assert rules.rain_share(0.19, 0.0, 0.2) is None
    assert rules.rain_share(0.2, 1.0, 0.2) == pytest.approx(0.5)
    # Dry before: the share cannot be compared, so the warm rule fails.
    signal = _warm(precip_before=0.1, snow_before=0.0)
    assert signal.rain_share_before is None
    assert not rules.is_warm(signal, PARAMS)


@pytest.mark.parametrize(
    ("levels", "veer", "expected"),
    [
        ((1000.0, 1200.0, 1200.0, 1100.0, 900.0), 30.0, True),  # +200, then −300
        ((1000.0, 1200.0, 1200.0, 1100.0, 901.0), 30.0, False),  # fall of 299
        ((1000.0, 1200.0, 1200.0, 1100.0, 900.0), 29.0, False),  # veer of 29°
        ((1000.0, 1099.0, 1099.0, 1000.0, 700.0), 30.0, False),  # rise of 99
        ((1000.0, 1300.0, 1300.0, 1300.0, 1000.0), 30.0, True),  # rise of 300
        ((1000.0, 1301.0, 1301.0, 1301.0, 1000.0), 30.0, False),  # rise of 301
    ],
)
def test_occluded_rise_then_fall_and_a_veer(
    levels: tuple[float, ...], veer: float, expected: bool
) -> None:
    signal = _signal(levels=levels, wind_before=260.0, wind_now=260.0 + veer)
    assert rules.is_occluded(signal, PARAMS) is expected


def test_turn_takes_the_short_way_round() -> None:
    assert rules.turn_deg(350.0, 10.0) == pytest.approx(20.0)
    assert rules.turn_deg(10.0, 350.0) == pytest.approx(-20.0)


def test_a_missing_input_leaves_the_point_unevaluated() -> None:
    assert rules.freezing_level_signal(hours_for(T0), T0, PARAMS) is not None
    no_rain = hours_for(T0)
    gap = T0 - datetime.timedelta(hours=3)
    no_rain[gap] = GridHour(time=gap, freezing_level_height=2000.0)
    assert rules.freezing_level_signal(no_rain, T0, PARAMS) is None
    no_level = hours_for(T0)
    del no_level[T0 - datetime.timedelta(hours=24)]
    assert rules.freezing_level_signal(no_level, T0, PARAMS) is None


def _cold_step(points: list[rules.GridPoint]) -> StepSignals:
    """Return a step where every given point meets the cold rule."""
    signal = _signal(
        levels=(2000.0, 2000.0, 2000.0, 2000.0, 1500.0),
        wind_before=270.0,
        wind_now=290.0,
    )
    return StepSignals(time=T0, freezing_level={p.id: signal for p in points})


@pytest.mark.parametrize(("size", "found"), [(9, 0), (10, 1)])
def test_an_area_needs_min_points(size: int, found: int) -> None:
    points = lattice(1, size)
    _coordinates, adjacency = rules.grid_adjacency(points)
    detections = rules.detect_freezing_level(_cold_step(points), adjacency, PARAMS)
    assert len(detections) == found
    assert all(d.kind == COLD and d.method == FREEZING_LEVEL for d in detections)


def test_an_area_across_a_border_is_one_detection() -> None:
    swiss = lattice(1, 5, country="CH")
    italian = lattice(1, 5, country="IT", first_id=6)
    italian = [
        rules.GridPoint(p.id, p.latitude, p.longitude + 5 * 0.2, p.country, "", "south")
        for p in italian
    ]
    points = swiss + italian
    _coordinates, adjacency = rules.grid_adjacency(points)
    detections = rules.detect_freezing_level(_cold_step(points), adjacency, PARAMS)
    assert len(detections) == 1
    assert detections[0].members == frozenset(p.id for p in points)


# ---------------------------------------------------------------------------
# 850 hPa method
# ---------------------------------------------------------------------------


def test_smoothing_a_known_3x3_field() -> None:
    points = lattice(3, 3)
    _coordinates, adjacency = rules.grid_adjacency(points)
    changes = {p.id: 0.0 for p in points}
    changes[5] = 9.0  # the centre
    smoothed = rules.smooth(changes, adjacency, 1)
    assert smoothed[5] == pytest.approx(9.0 / 5)  # itself and four neighbours
    assert smoothed[2] == pytest.approx(9.0 / 4)  # an edge: itself and three
    assert smoothed[1] == pytest.approx(0.0)  # a corner touches no centre


def test_smoothing_leaves_out_a_neighbour_with_no_change() -> None:
    points = lattice(1, 3)
    _coordinates, adjacency = rules.grid_adjacency(points)
    assert rules.smooth({1: 1.0, 2: 3.0}, adjacency, 1) == {1: 2.0, 2: 2.0}


def _t850_step(points: list[rules.GridPoint], change: float) -> StepSignals:
    """Return a step where every point changed by ``change`` with a southerly wind."""
    return StepSignals(
        time=T0,
        changes={p.id: change for p in points},
        winds={p.id: (180.0, 40.0) for p in points},
    )


@pytest.mark.parametrize(
    ("change", "kind"),
    [(1.59, None), (1.60, WARM), (-1.59, None), (-1.60, COLD)],
)
def test_the_1_6_degree_contour_and_its_kind(change: float, kind: str | None) -> None:
    points = lattice(1, 3)
    coordinates, adjacency = rules.grid_adjacency(points)
    params = _params(SMOOTHING_PASSES=0, T850_MIN_POINTS=3)
    found = rules.detect_t850(
        _t850_step(points, change), coordinates, adjacency, params
    )
    assert [d.kind for d in found] == ([kind] if kind else [])
    assert all(d.method == T850 for d in found)


def test_the_850_method_never_finds_an_occlusion() -> None:
    points = lattice(3, 3)
    coordinates, adjacency = rules.grid_adjacency(points)
    params = _params(T850_MIN_POINTS=1)
    for change in (-5.0, 5.0):
        found = rules.detect_t850(
            _t850_step(points, change), coordinates, adjacency, params
        )
        assert OCCLUDED not in {d.kind for d in found}


@pytest.mark.parametrize(("rows", "edge_rows"), [(4, {3}), (5, {3, 4})])
def test_leading_edge_is_the_75th_percentile_downwind(
    rows: int, edge_rows: set[int]
) -> None:
    # A column of points south to north; the wind blows from the south, so
    # it moves the air north and the northernmost points lead.
    points = lattice(rows, 1)
    coordinates, _adjacency = rules.grid_adjacency(points)
    winds = {p.id: (180.0, 30.0) for p in points}
    edge = rules.leading_edge(frozenset(p.id for p in points), coordinates, winds, 75)
    assert edge == frozenset(points[row].id for row in edge_rows)


def test_leading_edge_is_every_member_when_the_winds_cancel() -> None:
    points = lattice(2, 1)
    coordinates, _adjacency = rules.grid_adjacency(points)
    winds = {1: (0.0, 30.0), 2: (180.0, 30.0)}
    area = frozenset({1, 2})
    assert rules.leading_edge(area, coordinates, winds, 75) == area


def test_percentile_interpolates_linearly() -> None:
    assert rules.percentile([1.0, 2.0, 3.0, 4.0], 75) == pytest.approx(3.25)
    assert rules.percentile([5.0], 75) == 5.0


def test_step_times_fall_on_six_hourly_utc_steps() -> None:
    start = datetime.datetime(2026, 1, 15, 3, tzinfo=datetime.UTC)
    end = datetime.datetime(2026, 1, 16, 0, tzinfo=datetime.UTC)
    assert [t.hour for t in rules.step_times(start, end)] == [6, 12, 18, 0]


def test_prepare_window_counts_coverage_per_method() -> None:
    points = lattice(1, 2)
    hours = {1: hours_for(T0, t850_before=0.0, t850_now=2.0)}
    signals = rules.prepare_window(hours, points, [T0], PARAMS)
    assert signals.coverage(FREEZING_LEVEL) == 0.5
    assert signals.coverage(T850) == 0.5
    assert signals.steps[0].changes == {1: 2.0}


def test_detect_window_runs_every_step() -> None:
    points = lattice(1, 10)
    hours = {
        p.id: hours_for(
            T0,
            levels=(2000.0, 2000.0, 2000.0, 2000.0, 1500.0),
            wind_before=270.0,
            wind_now=290.0,
        )
        for p in points
    }
    signals = rules.prepare_window(hours, points, [T0], PARAMS)
    found = rules.detect_window(signals, FREEZING_LEVEL, PARAMS)
    assert [(d.kind, d.time) for d in found] == [(COLD, T0)]
    assert rules.detect_window(signals, T850, PARAMS) == []


# ---------------------------------------------------------------------------
# Parity with SNOW-1676 (apps/weather/services/front_detection.py)
# ---------------------------------------------------------------------------


def test_parity_with_snow_1676_on_the_850_hpa_change_and_smoothing() -> None:
    """The change, smoothing and ±1.6 °C split agree with SNOW-1676's.

    front_detection reads Django settings and models, so rules.py mirrors
    it; this test runs the pure helpers of both on one fixture. The leading
    edge differs by design (SNOW-1676 drops a point whose downwind neighbour
    is a member; the study keeps the 75th percentile) and is not compared.
    """
    points = lattice(4, 4)
    temperatures = {p.id: (0.5 * p.id, 0.5 * p.id + (p.id % 5) * 0.9) for p in points}
    before = T0 - datetime.timedelta(hours=6)
    theirs_hours = {
        when: {
            pk: front_detection.PointHour(values[index], 270.0, 30.0)
            for pk, values in temperatures.items()
        }
        for index, when in ((0, before), (1, T0))
    }
    ours_hours = {
        pk: {
            before: GridHour(time=before, temperature_850hpa=values[0]),
            T0: GridHour(time=T0, temperature_850hpa=values[1]),
        }
        for pk, values in temperatures.items()
    }
    _coordinates, adjacency = rules.grid_adjacency(points)
    theirs = front_detection.temperature_changes(theirs_hours, T0, 6)
    ours = {pk: rules.temperature_change(ours_hours[pk], T0, 6) for pk in temperatures}
    assert ours == pytest.approx(theirs)
    for passes in (1, 2, 3):
        their_smooth = front_detection.smooth(theirs, adjacency, passes)
        our_smooth = rules.smooth(
            {pk: v for pk, v in ours.items() if v is not None}, adjacency, passes
        )
        assert our_smooth == pytest.approx(their_smooth)
        delta = PARAMS["T850_DELTA_C"]
        assert {pk for pk, v in our_smooth.items() if v >= delta} == {
            pk for pk, v in their_smooth.items() if v >= delta
        }
