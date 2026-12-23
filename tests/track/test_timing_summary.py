"""
tests/track/test_timing_summary.py — Tests for track.timing_summary (SNOW-1537, SNOW-1545).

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

import math
from typing import Any

import pytest

from apps.routes.services.canonical import recording_documents
from apps.routes.services.gpx import parse_gpx
from tests.track import gapped
from track.geo import haversine_m
from track.lift_wire import with_ride_stations
from track.lifts import ride_ranges_m
from track.slope_samples import cumulative_distances
from track.timing import stops, strip_time
from track.timing_summary import merged_s, timing_summary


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
        """7h42 in all; 3h30 moving once pauses and rides are out; nine stops.

        SNOW-1559: the ride down into the village is out too.
        """
        summary = timing_summary(verbier.points, verbier.timing)
        assert summary is not None
        assert summary["total_s"] == 27_726
        assert summary["moving_s"] == 12_606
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


def _true_metres(
    stored: list[list[Any]], dense: list[list[Any]], pause: list[Any]
) -> float:
    """Return where a pause's anchor lies, in metres along the dense geometry.

    Found by brute force, independently of ``timing_summary``: every dense
    sub-segment on a stored segment whose time span overlaps the pause is
    sampled finely, and the sample nearest the anchor (great-circle) wins.
    """
    t_from, t_to, lon, lat = (float(value) for value in pause[:4])
    overlapping = {
        index
        for index in range(len(stored) - 1)
        if stored[index][3] <= t_to and stored[index + 1][3] >= t_from
    }
    cumulative = cumulative_distances(dense)
    best_m, best_off = 0.0, math.inf
    segment = -1
    for index in range(len(dense) - 1):
        if segment + 1 < len(stored) and dense[index][:2] == stored[segment + 1][:2]:
            segment += 1
        if segment not in overlapping:
            continue
        first, second = dense[index], dense[index + 1]
        piece = cumulative[index + 1] - cumulative[index]
        for step in range(201):
            share = step / 200
            point_lon = first[0] + (second[0] - first[0]) * share
            point_lat = first[1] + (second[1] - first[1]) * share
            off = haversine_m(lat, lon, point_lat, point_lon)
            if off < best_off:
                best_off, best_m = off, cumulative[index] + piece * share
    return best_m


class TestVerbierRenderGeometry:
    """A stop's metres hold on the geometry the profile is drawn from."""

    def test_each_mark_sits_on_its_stop_within_a_metre(self, verbier: Any) -> None:
        """Terrain-like vertices every 37 m and the rides' stations added.

        The truth is the anchor's nearest place on the dense line within the
        stop's time window, found by sampling it.
        """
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
            true_m = _true_metres(verbier.points, dense, pause)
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


class TestMergedS:
    """``merged_s``, public since SNOW-1545: the seconds a set of spans covers."""

    def test_overlapping_spans_count_once(self) -> None:
        """Two spans sharing a minute cover their union."""
        assert merged_s([(0, 120), (60, 180)], 0, 3600) == 180

    def test_spans_are_clipped_to_the_window(self) -> None:
        """Only the seconds inside the window count."""
        assert merged_s([(0, 600), (1000, 1200)], 300, 1100) == 400

    def test_no_span_covers_nothing(self) -> None:
        """An empty set, or spans outside the window, cover nothing."""
        assert merged_s([], 0, 3600) == 0
        assert merged_s([(4000, 5000)], 0, 3600) == 0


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

    def test_a_stop_is_placed_by_its_anchor_not_its_time(self) -> None:
        """Codex's case: thinned to its ends, the stop still sits halfway.

        A straight line reaches its midpoint at 1,000 s, stops there until
        2,200 s and finishes at 3,200 s. Interpolating 1,000 s between the
        two surviving ends would put the stop at 31.25% of the line.
        """
        points = [[7.0, 46.0, 1500.0, 0], [7.0, 46.02, 1700.0, 3200]]
        summary = timing_summary(points, _record([[1000, 2200, 7.0, 46.01]], None))
        assert summary is not None
        length = cumulative_distances(strip_time(points))[-1]
        assert summary["stops"][0]["along_m"] == pytest.approx(length / 2, abs=1.0)

    def test_an_out_and_back_stop_lands_on_the_leg_it_was_made_on(self) -> None:
        """The anchor is near both legs; the time window picks the return."""
        points = [
            [7.0, 46.0, 1500.0, 0],
            [7.0, 46.02, 1700.0, 1000],
            [7.0, 46.0, 1500.0, 2000],
        ]
        out_and_back = cumulative_distances(strip_time(points))
        leg = out_and_back[1]
        # Halfway back down, stopped for ten minutes.
        summary = timing_summary(points, _record([[1500, 2100, 7.0, 46.01]], None))
        assert summary is not None
        assert summary["stops"][0]["along_m"] == pytest.approx(leg * 1.5, abs=1.0)
        # The same spot on the way up lands on the way up.
        summary = timing_summary(points, _record([[300, 900, 7.0, 46.01]], None))
        assert summary is not None
        assert summary["stops"][0]["along_m"] == pytest.approx(leg * 0.5, abs=1.0)

    def test_a_stop_off_every_segment_s_time_falls_back_to_its_time(self) -> None:
        """No overlapping segment: the start time is placed on the line."""
        summary = timing_summary(_POINTS, _record([[4000, 4800, 7.0, 46.0]], None))
        assert summary is not None
        assert summary["stops"][0]["along_m"] == pytest.approx(
            cumulative_distances(strip_time(_POINTS))[-1], abs=0.1
        )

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


class TestAGapIsNoTime:
    """SNOW-1732: total and moving time are the stretches' own."""

    FIRST = gapped.stretch(7.0, 2000.0, t0=0)
    SECOND = gapped.stretch(7.1, 3000.0, t0=3600)

    def test_the_time_a_gap_stood_for_counts_in_neither(self) -> None:
        """Two four-minute stretches an hour apart are eight minutes."""
        timing = {"pauses": [], "gaps": [], "paused_s": 0}
        summary = timing_summary(self.FIRST + self.SECOND, timing, gapped.BREAKS)
        assert summary is not None
        assert summary["total_s"] == 480
        assert summary["moving_s"] == 480
        # Without the break, the hour between them would be the day's.
        plain = timing_summary(self.FIRST + self.SECOND, timing)
        assert plain is not None
        assert plain["total_s"] == 3840

    def test_a_stop_in_a_stretch_is_off_its_moving_time(self) -> None:
        """A stop counts against the stretch it was made on, placed past the gap."""
        second = gapped.stretch(7.1, 3000.0, t0=3600)
        # A twelve-minute stop at the second stretch's second point.
        for point in second[2:]:
            point[3] += 720
        timing = {
            "pauses": [[3660, 4380, 7.1, 46.001]],
            "gaps": [],
            "paused_s": 720,
            "grain": {"pause_s": 120, "gap_s": 60},
        }
        summary = timing_summary(self.FIRST + second, timing, gapped.BREAKS)
        assert summary is not None
        assert summary["total_s"] == 240 + 960
        assert summary["moving_s"] == 480
        (stop,) = summary["stops"]
        first_m = cumulative_distances(self.FIRST)[-1]
        assert stop["along_m"] == pytest.approx(first_m + 111.2, abs=1.0)
