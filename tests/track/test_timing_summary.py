"""
tests/track/test_timing_summary.py — Tests for track.timing_summary (SNOW-1537).

The total and moving time and the stops of a recorded route, read on the
real Verbier day (parsed here from its fixture) and on small records built
by hand: lifts left out of moving time when the record has them and not
when it does not, a pause and a ride that overlap counted once, an
untimed route with no summary, and a stop's metres the same along the
render geometry once vertices are added to it — on the Verbier day too,
with terrain-like vertices and the rides' stations inserted, each mark's
share of the densified line landing within a metre of its stop.
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.routes.services.canonical import recording_documents
from apps.routes.services.gpx import parse_gpx
from track.geo import haversine_m
from track.lift_wire import with_ride_stations
from track.lifts import ride_ranges_m
from track.slope_samples import cumulative_distances
from track.timing import stops, strip_time
from track.timing_summary import timing_summary


@pytest.fixture(scope="module")
def verbier() -> Any:
    """Return the Verbier day, parsed once for the module."""
    return parse_gpx(dict(recording_documents())["verbier-lift-served-day.gpx"])


def _record(pauses: list[list[Any]], lifts: list[list[Any]] | None) -> dict[str, Any]:
    """Return a timing record with the given pauses and, if any, lifts."""
    record: dict[str, Any] = {"v": 1, "pauses": pauses, "gaps": []}
    if lifts is not None:
        record["lifts"] = lifts
    return record


# Four points north along a meridian, an hour in all.
_POINTS = [
    [7.0, 46.0, 1500.0, 0],
    [7.0, 46.01, 1600.0, 1200],
    [7.0, 46.02, 1700.0, 2400],
    [7.0, 46.03, 1800.0, 3600],
]


class TestVerbierDay:
    """The real lift-served day."""

    def test_total_moving_and_stops(self, verbier: Any) -> None:
        """7h42 in all; 3h36 moving once pauses and rides are out; nine stops."""
        summary = timing_summary(verbier.points, verbier.timing)
        assert summary is not None
        assert summary["total_s"] == 27_726
        assert summary["moving_s"] == 12_980
        assert len(summary["stops"]) == 9
        assert all(stop["duration_s"] >= 600 for stop in summary["stops"])

    def test_stops_run_along_the_route_in_order(self, verbier: Any) -> None:
        """Each stop's metres lie on the route, later stops further along."""
        summary = timing_summary(verbier.points, verbier.timing)
        assert summary is not None
        along = [stop["along_m"] for stop in summary["stops"]]
        length = cumulative_distances(strip_time(verbier.points))[-1]
        assert along == sorted(along)
        assert 0 <= along[0] and along[-1] <= length

    def test_a_record_without_lifts_subtracts_pauses_only(self, verbier: Any) -> None:
        """Before SNOW-994's key, the rides count as moving."""
        timing = {k: v for k, v in verbier.timing.items() if k != "lifts"}
        summary = timing_summary(verbier.points, timing)
        assert summary is not None
        assert summary["moving_s"] == 27_726 - verbier.timing["paused_s"]


def _true_metres(stored: list[list[Any]], dense: list[list[Any]], t: float) -> float:
    """Return where time ``t`` falls, in metres along the densified geometry.

    Found independently of ``metres_at``: the point is placed on its stored
    segment by time, then measured along the dense line's own vertices up
    to it.
    """
    after = next(i for i, point in enumerate(stored) if point[3] > t)
    before = stored[after - 1]
    share = (t - before[3]) / (stored[after][3] - before[3])
    lon = before[0] + (stored[after][0] - before[0]) * share
    lat = before[1] + (stored[after][1] - before[1]) * share
    # The stored vertex behind it, found in the dense line, then every
    # inserted vertex on the same segment that still lies behind it.
    first = next(i for i, point in enumerate(dense) if point[:2] == before[:2])
    span_lon = stored[after][0] - before[0]
    span_lat = stored[after][1] - before[1]
    use_lon = abs(span_lon) >= abs(span_lat)

    def param(point: list[Any]) -> float:
        """Return how far along the stored segment a dense vertex lies."""
        if use_lon:
            return float((point[0] - before[0]) / span_lon)
        return float((point[1] - before[1]) / span_lat)

    last = first
    while dense[last + 1][:2] != stored[after][:2] and param(dense[last + 1]) <= share:
        last += 1
    cumulative = cumulative_distances(dense)
    return cumulative[last] + haversine_m(dense[last][1], dense[last][0], lat, lon)


class TestVerbierRenderGeometry:
    """A stop's metres hold on the geometry the profile is drawn from."""

    def test_each_mark_sits_on_its_stop_within_a_metre(self, verbier: Any) -> None:
        """Terrain-like vertices every 37 m and the rides' stations added."""
        summary = timing_summary(verbier.points, verbier.timing)
        assert summary is not None
        stored = strip_time(verbier.points)
        length = cumulative_distances(stored)[-1]
        # Vertices on the stored segments, as the terrain walk adds them
        # (boundaries a fixed stride apart), then the lift stations.
        boundaries = [
            {"from_m": float(d), "to_m": float(d) + 18.5}
            for d in range(10, int(length) - 20, 37)
        ]
        dense = with_ride_stations(stored, boundaries)
        dense = with_ride_stations(
            dense, ride_ranges_m(verbier.points, verbier.timing["lifts"])
        )
        assert len(dense) > len(stored) * 2
        dense_length = cumulative_distances(dense)[-1]
        assert dense_length == pytest.approx(length, abs=1.0)

        for stop, pause in zip(summary["stops"], stops(verbier.timing), strict=True):
            true_m = _true_metres(verbier.points, dense, float(pause[0]))
            # The profile places the mark at along_m's share of its own
            # length, drawn from this geometry: within a metre of the stop.
            fraction = stop["along_m"] / dense_length
            assert fraction * dense_length == pytest.approx(true_m, abs=1.0)


class TestMovingTime:
    """Moving time is the total less pauses and rides, never double counted."""

    def test_pauses_come_off(self) -> None:
        """A ten-minute pause leaves fifty minutes moving."""
        summary = timing_summary(_POINTS, _record([[600, 1200, 7.0, 46.005]], None))
        assert summary is not None
        assert summary["total_s"] == 3600
        assert summary["moving_s"] == 3000

    def test_lifts_come_off_when_present(self) -> None:
        """A ride in the record is not moving time."""
        summary = timing_summary(_POINTS, _record([], [[1200, 2400, "gondola"]]))
        assert summary is not None
        assert summary["moving_s"] == 2400

    def test_an_overlap_counts_once(self) -> None:
        """A pause running into a ride by 60 s takes those 60 s off once."""
        summary = timing_summary(
            _POINTS,
            _record([[1000, 1260, 7.0, 46.01]], [[1200, 2400, None]]),
        )
        assert summary is not None
        assert summary["moving_s"] == 3600 - (2400 - 1000)

    def test_never_below_zero(self) -> None:
        """Spans covering the whole route leave no moving time, not less."""
        summary = timing_summary(
            _POINTS, _record([[0, 3600, 7.0, 46.0]], [[0, 3600, None]])
        )
        assert summary is not None
        assert summary["moving_s"] == 0


class TestStops:
    """A stop is a pause of ten minutes or more, placed on the line."""

    def test_short_pauses_are_not_stops(self) -> None:
        """A 599 s pause is moving-time arithmetic, not a stop."""
        summary = timing_summary(_POINTS, _record([[0, 599, 7.0, 46.0]], None))
        assert summary is not None
        assert summary["stops"] == []
        assert summary["moving_s"] == 3600 - 599

    def test_a_stop_carries_its_anchor_metres_and_length(self) -> None:
        """Its anchor as stored, its start placed by time, its length."""
        summary = timing_summary(_POINTS, _record([[1800, 2400, 7.0, 46.015]], None))
        assert summary is not None
        (stop,) = summary["stops"]
        assert stop["lon"] == 7.0
        assert stop["lat"] == 46.015
        assert stop["duration_s"] == 600
        halfway = cumulative_distances(strip_time(_POINTS))[-1] / 2
        assert stop["along_m"] == pytest.approx(halfway, abs=0.1)

    def test_along_m_holds_on_the_render_geometry(self) -> None:
        """Vertices added on stored segments leave the stop's metres alone."""
        summary = timing_summary(_POINTS, _record([[1500, 2400, 7.0, 46.0125]], None))
        assert summary is not None
        along = summary["stops"][0]["along_m"]
        stored = strip_time(_POINTS)
        # The render's own insertion: a vertex at the stop and two others.
        render = with_ride_stations(
            stored,
            [
                {"from_m": 400.0, "to_m": along},
                {"from_m": 2500.0, "to_m": 3000.0},
            ],
        )
        assert len(render) == len(stored) + 4
        cumulative = cumulative_distances(render)
        assert cumulative[-1] == pytest.approx(
            cumulative_distances(stored)[-1], abs=0.01
        )
        nearest = min(cumulative, key=lambda d: abs(d - along))
        assert nearest == pytest.approx(along, abs=0.1)


class TestUntimed:
    """No times, no summary."""

    def test_no_record(self) -> None:
        """A route with no timing record has none."""
        assert timing_summary(_POINTS, None) is None

    def test_three_ordinate_points(self) -> None:
        """A record over untimed points has nowhere to place a time."""
        assert timing_summary(strip_time(_POINTS), _record([], None)) is None

    def test_too_short(self) -> None:
        """One point is not a route."""
        assert timing_summary(_POINTS[:1], _record([], None)) is None
