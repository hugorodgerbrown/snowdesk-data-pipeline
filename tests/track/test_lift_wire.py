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

from track.geo import EARTH_RADIUS_M
from track.lift_wire import wire_lifts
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
