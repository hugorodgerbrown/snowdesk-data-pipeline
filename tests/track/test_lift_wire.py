"""
tests/track/test_lift_wire.py — a route's rides in wire indexes (SNOW-994).

A ride arrives in metres and leaves as two segment indexes (the profile's)
and two geometry indexes (the map's). The test that matters is the one the
metres exist for: inserting the terrain walk's boundary vertices into the
geometry moves every index, and the ride still lands on the same ground.
"""

from __future__ import annotations

import math
from typing import Any

from tests.track.gapped import FIRST, SECOND
from track.geo import EARTH_RADIUS_M
from track.lift_wire import join_lifts, wire_lifts, with_ride_stations
from track.slope_samples import cumulative_distances, stride_coordinates

_M_PER_DEG = EARTH_RADIUS_M * math.pi / 180


def _meridian(*metres: float) -> list[list[float | None]]:
    """Return a line north from the origin, one vertex at each distance."""
    return [[7.0, 46.0 + distance / _M_PER_DEG, 2000.0] for distance in metres]


def _ride(from_m: float, to_m: float, kind: Any = None) -> dict[str, Any]:
    """Return one ride in metres, as ``ride_ranges_m`` answers it."""
    return {"from_m": from_m, "to_m": to_m, "kind": kind, "duration_s": 300}


class TestIndexes:
    """Both index spaces, from metres."""

    def test_segments_and_vertices(self) -> None:
        """A ride from 100 m to 300 m on a 500 m line, unsampled."""
        line = _meridian(0, 100, 200, 300, 400, 500)
        wired = wire_lifts(line, None, [_ride(100.0, 300.0, "gondola")])

        assert wired == [
            {
                "i": 1,
                "from": 4,
                "to": 11,
                "point_from": 1,
                "point_to": 3,
                "kind": "gondola",
                "duration_s": 300,
            }
        ]

    def test_the_rides_are_numbered_in_order(self) -> None:
        """Two rides, ``i`` from 1."""
        line = _meridian(0, 100, 200, 300, 400, 500)
        wired = wire_lifts(line, None, [_ride(0.0, 100.0), _ride(300.0, 500.0)])

        assert [ride["i"] for ride in wired] == [1, 2]
        assert wired[1]["to"] == 19

    def test_inserted_boundary_vertices_keep_the_same_ground(self) -> None:
        """The terrain track's extra vertices move indexes, not the ride."""
        sparse = _meridian(0, 250, 500)
        boundaries: list[list[float | None]] = [
            [lon, lat, 2000.0] for lon, lat in stride_coordinates(sparse, 25.0)
        ]
        dense = sorted(
            {(point[0], point[1]): point for point in sparse + boundaries}.values(),
            key=lambda point: float(point[1] or 0.0),
        )
        ride = [_ride(100.0, 300.0)]

        on_sparse = wire_lifts(sparse, None, ride)[0]
        on_dense = wire_lifts(dense, None, ride)[0]

        assert (on_sparse["from"], on_sparse["to"]) == (
            on_dense["from"],
            on_dense["to"],
        )
        cumulative = cumulative_distances(dense)
        assert round(cumulative[on_dense["point_from"]]) == 100
        assert round(cumulative[on_dense["point_to"]]) == 300

    def test_a_sampled_record_sets_the_segments(self) -> None:
        """With the record's own segments, its stride places the cut."""
        line = _meridian(0, 100, 200, 300, 400, 500)
        record = {"stride_m": 50.0, "segments": [{}] * 10}

        wired = wire_lifts(line, record, [_ride(100.0, 300.0)])

        assert (wired[0]["from"], wired[0]["to"]) == (2, 5)


class TestNothingToSend:
    """No ride, no line, or a ride that collapses."""

    def test_no_rides(self) -> None:
        """None and empty both answer empty."""
        line = _meridian(0, 100, 200)
        assert wire_lifts(line, None, None) == []
        assert wire_lifts(line, None, []) == []

    def test_a_ride_on_one_vertex_is_dropped(self) -> None:
        """Nothing to slice the geometry into."""
        line = _meridian(0, 500, 1000)
        assert wire_lifts(line, None, [_ride(480.0, 520.0)]) == []

    def test_a_line_too_short_for_a_segment(self) -> None:
        """A single point has no length."""
        assert wire_lifts(_meridian(0), None, [_ride(0.0, 10.0)]) == []


class TestStations:
    """Each ride's two ends become vertices before anything indexes them."""

    def test_both_ends_between_two_vertices_keep_the_ride(self) -> None:
        """Codex's case: a 2-vertex, 1,112 m line, a ride from 111 m to 334 m."""
        line = _meridian(0, 1112)
        ride = [_ride(111.0, 334.0, "chair_lift")]
        assert wire_lifts(line, None, ride) == []

        stationed = with_ride_stations(line, ride)
        wired = wire_lifts(stationed, None, ride)

        assert len(stationed) == 4
        assert len(wired) == 1
        cumulative = cumulative_distances(stationed)
        assert round(cumulative[wired[0]["point_from"]]) == 111
        assert round(cumulative[wired[0]["point_to"]]) == 334
        assert stationed[wired[0]["point_from"]][2] == 2000.0

    def test_the_inserted_height_is_interpolated(self) -> None:
        """A quarter of the way up a 400 m rise is 100 m up it."""
        line: list[list[float | None]] = [
            [7.0, 46.0, 1000.0],
            [7.0, 46.0 + 1000 / _M_PER_DEG, 1400.0],
        ]
        stationed = with_ride_stations(line, [_ride(250.0, 1000.0)])

        assert [point[2] for point in stationed] == [1000.0, 1100.0, 1400.0]

    def test_a_missing_height_stays_missing(self) -> None:
        """No height either side, none invented."""
        line: list[list[float | None]] = [
            [7.0, 46.0, None],
            [7.0, 46.0 + 1000 / _M_PER_DEG, 1400.0],
        ]
        assert with_ride_stations(line, [_ride(250.0, 500.0)])[1][2] is None

    def test_an_end_on_a_vertex_inserts_nothing(self) -> None:
        """Ends already on vertices leave the very same list."""
        line = _meridian(0, 100, 200, 300)
        assert with_ride_stations(line, [_ride(100.0, 300.0)]) is line

    def test_no_ride_leaves_the_geometry(self) -> None:
        """None and empty both answer the same list."""
        line = _meridian(0, 100)
        assert with_ride_stations(line, None) is line
        assert with_ride_stations(line, []) is line


def test_join_lifts_keeps_each_ride_on_its_stretch() -> None:
    """SNOW-1732: a ride is re-indexed onto its stretch, numbered again."""
    ride = [{"from_m": 50.0, "to_m": 300.0, "kind": "gondola", "duration_s": 60}]
    first = wire_lifts(FIRST, None, ride)
    second = wire_lifts(SECOND, None, ride)
    joined = join_lifts([first, second], [0, 20], [0, 5])
    assert [item["i"] for item in joined] == [1, 2]
    assert joined[1]["point_from"] == first[0]["point_from"] + 5
    assert joined[1]["from"] == first[0]["from"] + 20
    assert joined[0]["point_to"] < 5
