"""
tests/track/test_day_legs.py — the pieces Edit recording lists (SNOW-1741).

A synthetic day on one meridian: a lift up, a descent, a skin up, then a
short roll down. The pieces cover the whole line; they split at every
lift's ends, every kept window's ends and any edge named; a lift carries
the climbs and descents under it; a gapped original is read stretch by
stretch; a line without heights is not ready.
"""

from __future__ import annotations

from typing import Any

import pytest

from track.day_legs import (
    ADDED,
    CLIMB,
    DESCENT,
    DETECTED,
    LIFT,
    MIN_RUN_VERTICAL_M,
    LiftSpan,
    day_legs,
    place_m,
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


def _at(points: list[list[Any]], index: int) -> float:
    """Return a stored point's distance along the track."""
    return cumulative_distances(points)[index]


def _covers(pieces: list[Any], length_m: float) -> None:
    """Assert the pieces run end to end over the whole line."""
    assert pieces[0].from_m == pytest.approx(0.0, abs=0.1)
    assert pieces[-1].to_m == pytest.approx(length_m, abs=0.1)
    for before, after in zip(pieces, pieces[1:], strict=False):
        assert after.from_m == pytest.approx(before.to_m, abs=0.1)


def test_untimed_day_is_every_climb_and_descent() -> None:
    """Without lifts the pieces are the legs: climb, descent, climb, descent."""
    points = _day(PROFILE)

    answer = day_legs(points, None)

    assert answer.ready is True
    assert [piece.kind for piece in answer.pieces] == [CLIMB, DESCENT, CLIMB, DESCENT]
    assert all(piece.t_from is None for piece in answer.pieces)
    assert all(piece.kept for piece in answer.pieces)
    _covers(answer.pieces, cumulative_distances(points)[-1])


def test_the_short_roll_is_still_a_piece() -> None:
    """The 40 m roll is a piece of its own: the panel decides its row."""
    answer = day_legs(_day(PROFILE), None)

    roll = answer.pieces[-1]
    assert roll.kind == DESCENT
    assert roll.vertical_m < MIN_RUN_VERTICAL_M


def test_a_lift_carries_the_pieces_under_it() -> None:
    """A detected ride is one lift piece, the climb it covers under it."""
    points = _day(PROFILE, timed=True)
    lift = LiftSpan(0.0, _at(points, 30), DETECTED, "gondola")

    answer = day_legs(points, None, lifts=[lift])

    first = answer.pieces[0]
    assert first.kind == LIFT
    assert first.lift == lift
    assert first.vertical_m == pytest.approx(300.0, abs=5)
    assert [piece.kind for piece in first.under] == [CLIMB]
    assert first.under[0].lift is None
    assert [piece.kind for piece in answer.pieces[1:]] == [DESCENT, CLIMB, DESCENT]
    # The original's own times, seconds from its start.
    descent = answer.pieces[1]
    assert descent.t_from == pytest.approx(300, abs=20)
    assert descent.t_from is not None and descent.t_to is not None
    assert descent.t_to > descent.t_from
    _covers(answer.pieces, cumulative_distances(points)[-1])


def test_an_added_lift_splits_the_legs_it_crosses() -> None:
    """A lift marked over the end of the descent and the climb splits both."""
    points = _day(PROFILE)
    lift = LiftSpan(_at(points, 45), _at(points, 75), ADDED, None)

    answer = day_legs(points, None, lifts=[lift])

    kinds = [piece.kind for piece in answer.pieces]
    assert kinds == [CLIMB, DESCENT, LIFT, CLIMB, DESCENT]
    lift_piece = answer.pieces[2]
    assert lift_piece.from_m == pytest.approx(_at(points, 45), abs=0.1)
    assert [piece.kind for piece in lift_piece.under] == [DESCENT, CLIMB]
    assert lift_piece.under[0].from_m == lift_piece.from_m
    assert lift_piece.under[-1].to_m == lift_piece.to_m


def test_kept_edges_split_and_mark_hidden_pieces() -> None:
    """A window ending mid-descent splits it; the rest is hidden."""
    points = _day(PROFILE)
    cut = _at(points, 45)

    answer = day_legs(points, None, kept=[[0.0, cut]])

    descents = [piece for piece in answer.pieces if piece.kind == DESCENT]
    assert descents[0].to_m == pytest.approx(cut, abs=0.1)
    assert descents[0].kept is True
    assert descents[1].kept is False
    assert all(not piece.kept for piece in answer.pieces if piece.from_m >= cut)


def test_a_hidden_part_of_a_lift_is_its_own_lift_piece() -> None:
    """A kept edge inside a ride splits it into two lift pieces."""
    points = _day(PROFILE, timed=True)
    lift = LiftSpan(0.0, _at(points, 30), DETECTED, None)

    answer = day_legs(points, None, lifts=[lift], kept=[[_at(points, 15), 99999.0]])

    assert [piece.kind for piece in answer.pieces[:2]] == [LIFT, LIFT]
    assert [piece.kept for piece in answer.pieces[:2]] == [False, True]
    assert answer.pieces[0].lift == answer.pieces[1].lift == lift


def test_edges_split_without_changing_kind() -> None:
    """A named edge (a removed ride's end) splits the leg it falls in."""
    points = _day(PROFILE)

    answer = day_legs(points, None, edges=[_at(points, 15)])

    assert [piece.kind for piece in answer.pieces[:2]] == [CLIMB, CLIMB]
    assert answer.pieces[0].to_m == pytest.approx(_at(points, 15), abs=0.1)


def test_a_piece_carries_its_line_to_draw() -> None:
    """Each piece's line is [lon, lat] points."""
    answer = day_legs(_day(PROFILE), None)

    line = answer.pieces[1].line
    assert len(line) > 2
    assert all(len(point) == 2 for point in line)


def test_no_heights_is_not_ready() -> None:
    """A line with no height and no terrain record has no pieces yet."""
    points = [[7.0, 46.0 + _STEP_DEG * index, None] for index in range(40)]

    answer = day_legs(points, None)

    assert answer.ready is False
    assert answer.pieces == []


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
    """Once the terrain walk lands, its heights find the legs."""
    points = [[7.0, 46.0 + _STEP_DEG * index, None] for index in range(80)]
    count = len(stride_coordinates(points, SAMPLE_STRIDE_M))
    half = count // 2
    heights = [2000.0 + 8 * index for index in range(half)] + [
        2000.0 + 8 * half - 8 * index for index in range(count - half)
    ]

    answer = day_legs(points, _terrain(points, heights))

    assert answer.ready is True
    assert [piece.kind for piece in answer.pieces] == [CLIMB, DESCENT]


def test_gapped_original_places_pieces_in_kept_metres() -> None:
    """A second stretch's pieces start at the first's length, no gap added."""
    first = _day([(30, -300.0)])
    second = _day([(30, -300.0)], lon=7.1)
    points = first + second

    answer = day_legs(points, None, breaks=[len(first)])

    first_m = cumulative_distances(first)[-1]
    assert [piece.kind for piece in answer.pieces] == [DESCENT, DESCENT]
    assert answer.pieces[1].from_m == pytest.approx(first_m, abs=0.1)
    _covers(answer.pieces, first_m + cumulative_distances(second)[-1])


def test_gapped_terrain_record_is_split_per_stretch() -> None:
    """A joined record reads each stretch on its own heights."""
    first = [[7.0, 46.0 + _STEP_DEG * index, None] for index in range(40)]
    second = [[7.1, 46.0 + _STEP_DEG * index, None] for index in range(40)]

    def falling(track: list[list[Any]]) -> dict[str, Any]:
        count = len(stride_coordinates(track, SAMPLE_STRIDE_M))
        return _terrain(track, [2500.0 - 10 * index for index in range(count)])

    record = join_records([falling(first), falling(second)])

    answer = day_legs(first + second, record, breaks=[len(first)])

    assert [piece.kind for piece in answer.pieces] == [DESCENT, DESCENT]


def test_a_heightless_stretch_reads_as_flat_descents() -> None:
    """A stretch with no heights beside one with them is a 0 m descent."""
    first = _day([(30, -300.0)])
    second = [[7.1, 46.0 + _STEP_DEG * index, None] for index in range(30)]

    answer = day_legs(first + second, None, breaks=[len(first)])

    assert answer.ready is True
    assert answer.pieces[-1].kind == DESCENT
    assert answer.pieces[-1].vertical_m == 0.0


def test_place_m_interpolates_time_and_place() -> None:
    """Half way between two timed points is half their time."""
    points = _day(PROFILE, timed=True)
    middle = (_at(points, 10) + _at(points, 11)) / 2

    placed = place_m(points, None, middle)

    assert placed is not None
    assert placed[3] == pytest.approx(105.0, abs=0.5)
    assert placed[1] == pytest.approx((points[10][1] + points[11][1]) / 2)


def test_place_m_reads_the_right_stretch_and_clamps() -> None:
    """A distance past the first stretch lies on the second; past the end, its end."""
    first = _day([(10, -100.0)], timed=True)
    second = _day([(10, -100.0)], lon=7.1, timed=True)
    first_m = cumulative_distances(first)[-1]

    placed = place_m(first + second, [len(first)], first_m + 1.0)

    assert placed is not None and placed[0] == pytest.approx(7.1)
    assert place_m(first, None, 1e9) == first[-1]
    assert place_m([], None, 0.0) is None
