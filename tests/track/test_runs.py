"""
tests/track/test_runs.py — the runs Choose runs offers (SNOW-1732).

A synthetic day on one meridian: a lift up, a descent, a skin up, then a
short roll down. With times the lift ride is cut out; without them every
climb and descent is offered; a roll under ``MIN_RUN_VERTICAL_M`` never
is. Heights come from the terrain record where there is one, and a line
with neither is not ready.
"""

from __future__ import annotations

from typing import Any

import pytest

from track.runs import (
    CLIMB,
    DESCENT,
    MIN_RUN_VERTICAL_M,
    _subtract,
    day_runs,
)
from track.slope_samples import (
    SAMPLE_STRIDE_M,
    cumulative_distances,
    join_records,
    stride_coordinates,
)

#: Degrees of latitude between two points: about 22 m.
_STEP_DEG = 0.0002


def _day(
    profile: list[tuple[int, float]], *, lon: float = 7.0, timed: bool = False
) -> list[list[Any]]:
    """Return a track that walks a height profile north along a meridian.

    Args:
        profile: ``(points, metres)`` legs: how many points each leg adds
            and the height each climbs (negative to descend).
        lon: The meridian.
        timed: Give every point a time, ten seconds apart.

    Returns:
        ``[lon, lat, ele]`` (or ``[…, t]``) points.

    """
    height = 2000.0
    points: list[list[Any]] = [[lon, 46.0, height]]
    for count, climb in profile:
        for _ in range(count):
            height += climb / count
            points.append([lon, 46.0 + _STEP_DEG * len(points), round(height, 1)])
    if timed:
        for index, point in enumerate(points):
            point.append(index * 10)
    return points


#: Lift 300 m up, ski 300 m down, skin 200 m up, roll 40 m down.
PROFILE = [(30, 300.0), (30, -300.0), (30, 200.0), (6, -40.0)]


def _lift_m(points: list[list[Any]]) -> tuple[float, float]:
    """Return the first leg (the lift) as metres along the track."""
    cumulative = cumulative_distances(points)
    return (0.0, cumulative[30])


def test_untimed_day_offers_every_climb_and_descent() -> None:
    """Without times nothing is a lift: climb, descent, climb."""
    answer = day_runs(_day(PROFILE), None)

    assert answer.ready is True
    assert [run.kind for run in answer.runs] == [CLIMB, DESCENT, CLIMB]
    assert [run.t_from for run in answer.runs] == [None, None, None]


def test_timed_day_leaves_the_lift_out() -> None:
    """With times the lift ride is cut out of the climb it was."""
    points = _day(PROFILE, timed=True)

    answer = day_runs(points, None, lifts_m=[_lift_m(points)])

    assert [run.kind for run in answer.runs] == [DESCENT, CLIMB]
    lift_end = _lift_m(points)[1]
    assert all(run.from_m >= lift_end - 1 for run in answer.runs)
    descent = answer.runs[0]
    assert descent.descent_m == pytest.approx(300.0, abs=5)
    assert descent.vertical_m == descent.descent_m
    # The original's own times, seconds from its start.
    assert descent.t_from is not None and descent.t_to is not None
    assert descent.t_from == pytest.approx(300, abs=20)
    assert descent.t_to > descent.t_from


def test_runs_under_the_threshold_are_hidden() -> None:
    """The 40 m roll at the end is never offered."""
    answer = day_runs(_day(PROFILE), None)

    assert all(run.vertical_m >= MIN_RUN_VERTICAL_M for run in answer.runs)
    assert answer.runs[-1].to_m < cumulative_distances(_day(PROFILE))[-1] - 50


def test_a_run_carries_its_line_to_draw() -> None:
    """Each run's line lies between its ends, two decimals of a metre."""
    answer = day_runs(_day(PROFILE), None)

    line = answer.runs[1].line
    assert len(line) > 2
    assert all(len(point) == 2 for point in line)


def test_no_heights_is_not_ready() -> None:
    """A line with no height and no terrain record has no runs yet."""
    points = [[7.0, 46.0 + _STEP_DEG * index, None] for index in range(40)]

    answer = day_runs(points, None)

    assert answer.ready is False
    assert answer.runs == []


def _terrain(points: list[list[Any]], heights: list[float]) -> dict[str, Any]:
    """Return a slope record for ``points`` with the given boundary heights."""
    boundaries = stride_coordinates(points, SAMPLE_STRIDE_M)
    return {
        "window_m": 10.0,
        "stride_m": SAMPLE_STRIDE_M,
        "grid": "test-grid",
        "points": [[round(lon, 6), round(lat, 6)] for lon, lat in boundaries],
        "segments": [{"angle_deg": 20.0, "aspect_deg": 0.0} for _ in boundaries[1:]],
        "heights": heights[: len(boundaries)],
    }


def test_terrain_heights_make_a_heightless_line_ready() -> None:
    """Once the terrain walk lands, its heights find the runs."""
    points = [[7.0, 46.0 + _STEP_DEG * index, None] for index in range(80)]
    count = len(stride_coordinates(points, SAMPLE_STRIDE_M))
    half = count // 2
    heights = [2000.0 + 8 * index for index in range(half)] + [
        2000.0 + 8 * half - 8 * index for index in range(count - half)
    ]

    answer = day_runs(points, _terrain(points, heights))

    assert answer.ready is True
    assert [run.kind for run in answer.runs] == [CLIMB, DESCENT]


def test_gapped_original_places_runs_in_kept_metres() -> None:
    """A second stretch's runs start past the first's length, no gap added."""
    first = _day([(30, -300.0)])
    second = _day([(30, -300.0)], lon=7.1)
    points = first + second

    answer = day_runs(points, None, breaks=[len(first)])

    first_m = cumulative_distances(first)[-1]
    assert [run.kind for run in answer.runs] == [DESCENT, DESCENT]
    assert answer.runs[1].from_m == pytest.approx(first_m, abs=25)
    assert answer.runs[1].to_m <= first_m + cumulative_distances(second)[-1] + 1


def test_gapped_terrain_record_is_split_per_stretch() -> None:
    """A joined record reads each stretch on its own heights."""
    first = [[7.0, 46.0 + _STEP_DEG * index, None] for index in range(40)]
    second = [[7.1, 46.0 + _STEP_DEG * index, None] for index in range(40)]

    def falling(track: list[list[Any]]) -> dict[str, Any]:
        count = len(stride_coordinates(track, SAMPLE_STRIDE_M))
        return _terrain(track, [2500.0 - 10 * index for index in range(count)])

    record = join_records([falling(first), falling(second)])

    answer = day_runs(first + second, record, breaks=[len(first)])

    assert [run.kind for run in answer.runs] == [DESCENT, DESCENT]


def test_subtract_cuts_holes_and_drops_slivers() -> None:
    """A hole splits a span; a piece under a metre is dropped."""
    assert _subtract((0.0, 100.0), [(40.0, 60.0)]) == [(0.0, 40.0), (60.0, 100.0)]
    assert _subtract((0.0, 100.0), [(0.5, 100.0)]) == []
    assert _subtract((0.0, 100.0), [(200.0, 300.0)]) == [(0.0, 100.0)]
