"""
tests/scripts/front_study/test_passages.py — Detections merged into passages (SNOW-1675).

scripts/front_study/passages.py merges one method's detections of one kind
that are no more than 12 hours apart and touch, picks the step with the
most members as the event time, and reads the side from the climate bands
of the placing members.
"""

from __future__ import annotations

import datetime

import pytest

from scripts.front_study import rules
from scripts.front_study.passages import (
    build_passages,
    event_time,
    passage_bands,
    side_accepts,
)
from scripts.front_study.rules import (
    COLD,
    FREEZING_LEVEL,
    PARAMS,
    T850,
    WARM,
    Detection,
)
from tests.scripts.front_study.helpers import T0, lattice

POINTS = lattice(3, 10)
_COORDINATES, ADJACENCY = rules.grid_adjacency(POINTS)
BANDS = {p.id: p.band for p in POINTS}


def _at(hours: float) -> datetime.datetime:
    """Return ``T0`` plus some hours."""
    return T0 + datetime.timedelta(hours=hours)


def _detection(
    hours: float,
    members: set[int],
    *,
    kind: str = COLD,
    method: str = FREEZING_LEVEL,
    edge: set[int] | None = None,
) -> Detection:
    """Return a detection at ``T0 + hours``."""
    return Detection(
        method, kind, _at(hours), frozenset(members), frozenset(edge or members)
    )


def test_a_front_over_five_steps_is_one_passage() -> None:
    # Moving one column east every six hours: each step touches the last.
    detections = [_detection(6 * step, {1 + step, 11 + step}) for step in range(5)]
    passages = build_passages(detections, ADJACENCY, BANDS, PARAMS)
    assert len(passages) == 1
    assert len(passages[0].detections) == 5


def test_two_fronts_18_hours_apart_are_two_passages() -> None:
    detections = [_detection(0, {1, 2}), _detection(18, {1, 2})]
    passages = build_passages(detections, ADJACENCY, BANDS, PARAMS)
    assert [p.time for p in passages] == [_at(0), _at(18)]
    assert [p.id for p in passages] == [1, 2]


@pytest.mark.parametrize(("gap", "count"), [(12, 1), (18, 2)])
def test_a_12_hour_gap_merges_and_an_18_hour_gap_does_not(gap: int, count: int) -> None:
    detections = [_detection(0, {1}), _detection(gap, {2})]  # neighbours
    assert len(build_passages(detections, ADJACENCY, BANDS, PARAMS)) == count


def test_detections_that_neither_share_nor_neighbour_stay_apart() -> None:
    detections = [_detection(0, {1}), _detection(6, {5})]  # 60 km apart
    assert len(build_passages(detections, ADJACENCY, BANDS, PARAMS)) == 2


def test_kinds_and_methods_never_merge() -> None:
    detections = [
        _detection(0, {1, 2}),
        _detection(0, {1, 2}, kind=WARM),
        _detection(0, {1, 2}, method=T850),
    ]
    assert len(build_passages(detections, ADJACENCY, BANDS, PARAMS)) == 3


def test_event_time_is_the_step_with_most_members() -> None:
    detections = [_detection(0, {1}), _detection(6, {1, 2, 3}), _detection(12, {2})]
    assert event_time(detections) == _at(6)


def test_event_time_tie_goes_to_the_earliest_step() -> None:
    detections = [_detection(12, {2, 3}), _detection(6, {1, 2})]
    assert event_time(detections) == _at(6)


def test_event_time_counts_every_detection_at_a_step() -> None:
    detections = [
        _detection(0, {1, 2, 3}),
        _detection(6, {1, 2}),
        _detection(6, {5, 6}),
    ]
    assert event_time(detections) == _at(6)


def _banded(bands: dict[int, str], members: set[int]) -> frozenset[str]:
    """Return the bands of a passage of one detection at ``T0``."""
    return passage_bands([_detection(0, members)], T0, bands, PARAMS["SIDE_SHARE"])


def test_a_band_needs_a_quarter_of_the_members() -> None:
    bands = {1: "north", 2: "north", 3: "north", 4: "south"}
    assert _banded(bands, {1, 2, 3, 4}) == {"north", "south"}  # 25% is enough
    bands[5] = "north"
    assert _banded(bands, {1, 2, 3, 4, 5}) == {"north"}  # 20% is not


def test_points_with_no_band_are_left_out_of_the_share() -> None:
    assert _banded({1: "south", 2: "", 3: ""}, {1, 2, 3}) == {"south"}
    assert _banded({1: ""}, {1}) == frozenset()


def test_the_850_method_places_the_side_with_its_leading_edge() -> None:
    bands = {1: "north", 2: "north", 3: "north", 4: "south"}
    detection = _detection(0, {1, 2, 3, 4}, method=T850, edge={4})
    assert passage_bands([detection], T0, bands, 0.25) == {"south"}


@pytest.mark.parametrize(
    ("reference", "bands", "expected"),
    [
        ("north", {"north"}, True),
        ("north", {"south"}, False),
        ("south", {"inner"}, True),  # the Inner Alps count as either side
        ("north", {"inner"}, True),
        ("both", {"north"}, True),  # "both" is found on either side
        ("both", {"south"}, True),
        ("both", set(), False),
        ("south", set(), False),
    ],
)
def test_side_accepts(reference: str, bands: set[str], expected: bool) -> None:
    assert side_accepts(reference, frozenset(bands)) is expected


def test_an_area_across_a_border_is_one_passage_on_both_sides() -> None:
    north = lattice(1, 4, band="north", country="CH")
    south = [
        rules.GridPoint(p.id, p.latitude, p.longitude + 0.8, "IT", "", "south")
        for p in lattice(1, 4, first_id=5)
    ]
    points = north + south
    _coordinates, adjacency = rules.grid_adjacency(points)
    bands = {p.id: p.band for p in points}
    members = {p.id for p in points}
    passages = build_passages([_detection(0, members)], adjacency, bands, PARAMS)
    assert len(passages) == 1
    assert passages[0].bands == {"north", "south"}
