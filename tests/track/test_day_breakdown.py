"""
tests/track/test_day_breakdown.py — Tests for track.day_breakdown (SNOW-1545).

A recorded day cut into lift, climb, descent and stop rows, on small timed
tracks built here and on the real Verbier day: a lift laid before the legs
it cuts, a stop clipped clear of a ride it touches, a stop inside a leg
splitting it, a stop inside a ride dropped, a stop at a station sitting
between the rows, a leg's remnant beside a lift giving the lift its ground
and a leg row its seconds, no lift gain in a climb, the line rows tiling
every segment once, the rows'
durations and moving times adding up to the timing summary's exactly, the
rows indexed as the wire's legs and rides are, and an untimed day's rows
being its legs with no time, a copy's lift rides taken out of them
(SNOW-1736). ``time_at`` is checked as ``metres_at``'s inverse.
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from apps.routes.services.canonical import recording_documents
from apps.routes.services.gpx import parse_gpx
from tests.track import gapped
from track.day_breakdown import LEFTOVER_MIN_SEGMENTS, day_breakdown, time_at
from track.geo import EARTH_RADIUS_M
from track.lifts import metres_at, ride_ranges_m
from track.render import build_track_render
from track.slope_samples import cumulative_distances
from track.timing import strip_time
from track.timing_summary import timing_summary

_M_PER_DEG = EARTH_RADIUS_M * math.pi / 180
_LON = 7.0


def _lat(metres: float) -> float:
    """Return the latitude ``metres`` north of 46°N on the test meridian."""
    return 46.0 + metres / _M_PER_DEG


def _track(*stretches: tuple[float, float, float, float]) -> list[list[Any]]:
    """Return a timed track north along a meridian, one point every 25 m.

    Each stretch is ``(metres, height_change, seconds, …)`` run from where
    the last ended: ``(length_m, rise_m, duration_s, wait_s)``; a wait is
    a second point at the stretch's end, ``wait_s`` later (a pause).
    """
    points: list[list[Any]] = [[_LON, _lat(0.0), 2000.0, 0]]
    along, height, t = 0.0, 2000.0, 0.0
    for length_m, rise_m, duration_s, wait_s in stretches:
        steps = max(int(length_m // 25), 1)
        for step in range(1, steps + 1):
            share = step / steps
            points.append(
                [
                    _LON,
                    _lat(along + length_m * share),
                    round(height + rise_m * share, 1),
                    int(round(t + duration_s * share)),
                ]
            )
        along, height, t = along + length_m, height + rise_m, t + duration_s
        if wait_s:
            t += wait_s
            points.append([_LON, _lat(along), round(height, 1), int(round(t))])
    return points


def _at(points: list[list[Any]], t: float) -> tuple[float, float]:
    """Return ``(lon, lat)`` of the last point at or before ``t``."""
    point = [p for p in points if p[3] <= t][-1]
    return float(point[0]), float(point[1])


def _ride(points: list[list[Any]], t_from: float, t_to: float) -> list[Any]:
    """Return a stored ride, its two station anchors read off the track."""
    return [t_from, t_to, "gondola", *_at(points, t_from), *_at(points, t_to)]


def _record(
    points: list[list[Any]],
    pauses: list[tuple[float, float]],
    lifts: list[list[Any]],
) -> dict[str, Any]:
    """Return a timing record with the pauses, each anchored on the track."""
    return {
        "v": 1,
        "pauses": [[t_from, t_to, *_at(points, t_from)] for t_from, t_to in pauses],
        "gaps": [],
        "lifts": lifts,
    }


def _breakdown(
    points: list[list[Any]], timing: dict[str, Any] | None
) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any] | None]:
    """Return the rows, the render and the summary for a timed track."""
    rides = ride_ranges_m(points, (timing or {}).get("lifts"))
    render = build_track_render(
        strip_time(points), None, ascent_m=None, descent_m=None, lifts=rides
    )
    summary = timing_summary(points, timing)
    rows = day_breakdown(points, render, samples=None, timing=timing, summary=summary)
    return rows, render, summary


def _kinds(rows: list[dict[str, Any]]) -> list[str]:
    """Return the rows' kinds, in order."""
    return [row["kind"] for row in rows]


# A 1 km climb in 40 min, then a 1 km descent in 5 min.
_CLIMB_DESCENT = ((1000.0, 300.0, 2400.0, 0.0), (1000.0, -300.0, 300.0, 0.0))


class TestTimeAt:
    """``time_at`` is ``metres_at`` run backwards."""

    _TIMES = [0.0, 100.0, 400.0, 400.0, 1000.0]
    _CUMULATIVE = [0.0, 100.0, 200.0, 200.0, 500.0]

    @pytest.mark.parametrize("t", [0.0, 50.0, 250.0, 700.0, 1000.0])
    def test_inverts_metres_at(self, t: float) -> None:
        """Back and forth lands on the same time on a moving stretch."""
        metres = metres_at(self._TIMES, self._CUMULATIVE, t)
        assert time_at(self._TIMES, self._CUMULATIVE, metres) == pytest.approx(t)

    def test_clamped_to_the_ends(self) -> None:
        """Before the start is the start, past the end the end."""
        assert time_at(self._TIMES, self._CUMULATIVE, -5.0) == 0.0
        assert time_at(self._TIMES, self._CUMULATIVE, 900.0) == 1000.0

    def test_standing_still_answers_the_earlier_time(self) -> None:
        """Two points at the same metres: when the track first got there."""
        assert time_at([0.0, 300.0, 900.0], [0.0, 100.0, 100.0], 100.0) == 300.0


class TestClimbAndDescent:
    """A day with no lift and no stop is its legs, each with its time."""

    def test_rows_follow_the_legs(self) -> None:
        """One climb, one descent, timed and measured."""
        points = _track(*_CLIMB_DESCENT)
        rows, render, _summary = _breakdown(points, _record(points, [], []))

        assert _kinds(rows) == ["climb", "descent"]
        climb, descent = rows
        assert climb["ascent_m"] == pytest.approx(300.0, abs=1.0)
        assert descent["descent_m"] == pytest.approx(300.0, abs=1.0)
        assert climb["duration_s"] == pytest.approx(2400, abs=30)
        assert descent["moving_s"] == pytest.approx(300, abs=30)
        assert climb["distance_m"] + descent["distance_m"] == pytest.approx(
            2000.0, abs=1.0
        )

    def test_rows_are_indexed_as_the_wire_legs(self) -> None:
        """Each row's segments and vertices are its leg's."""
        points = _track(*_CLIMB_DESCENT)
        rows, render, _summary = _breakdown(points, _record(points, [], []))

        legs = render["legs"]
        assert [(r["from"], r["to"]) for r in rows] == [
            (leg["from"], leg["to"]) for leg in legs
        ]
        assert [(r["point_from"], r["point_to"]) for r in rows] == [
            (leg["point_from"], leg["point_to"]) for leg in legs
        ]


class TestStops:
    """A stop is a row of its own, with no length and no moving time."""

    def test_a_stop_at_the_top_sits_between_the_legs(self) -> None:
        """Twenty minutes at the col: climb, stop, descent."""
        points = _track((1000.0, 300.0, 2400.0, 1200.0), (1000.0, -300.0, 300.0, 0))
        rows, _render, _summary = _breakdown(
            points, _record(points, [(2400, 3600)], [])
        )

        assert _kinds(rows) == ["climb", "stop", "descent"]
        stop = rows[1]
        assert stop["duration_s"] == 1200
        assert stop["moving_s"] == 0
        assert stop["distance_m"] == 0.0
        assert stop["along_m"] == pytest.approx(1000.0, abs=1.0)
        assert stop["from"] == stop["to"]
        assert stop["point_from"] == stop["point_to"]
        # The segment after the boundary nearest the stop: the descent's first.
        assert stop["from"] == rows[2]["from"] == rows[0]["to"] + 1

    def test_a_stop_inside_a_leg_splits_it(self) -> None:
        """Halfway up for twenty minutes: climb, stop, climb, descent."""
        points = _track(
            (500.0, 150.0, 1200.0, 1200.0),
            (500.0, 150.0, 1200.0, 0.0),
            (1000.0, -300.0, 300.0, 0.0),
        )
        rows, _render, _summary = _breakdown(
            points, _record(points, [(1200, 2400)], [])
        )

        assert _kinds(rows) == ["climb", "stop", "climb", "descent"]
        assert rows[0]["moving_s"] == pytest.approx(1200, abs=30)
        assert rows[2]["moving_s"] == pytest.approx(1200, abs=30)
        assert rows[0]["to_m"] == rows[1]["from_m"] == rows[2]["from_m"]

    def test_a_short_pause_is_no_row_but_comes_off_moving_time(self) -> None:
        """Five minutes is a pause, not a stop: in the climb, not moving."""
        points = _track((1000.0, 300.0, 2400.0, 300.0), (1000.0, -300.0, 300.0, 0))
        rows, _render, _summary = _breakdown(
            points, _record(points, [(2400, 2700)], [])
        )

        assert _kinds(rows) == ["climb", "descent"]
        assert (
            sum(row["duration_s"] for row in rows)
            - sum(row["moving_s"] for row in rows)
            == 300
        )


def _lift_day(walk_m: float, lunch_s: float = 0.0) -> list[list[Any]]:
    """Return a descent, a walk of ``walk_m`` up to a lift, the ride and a descent.

    The walk climbs gently, so it is part of the ride's climbing leg. The
    ride runs 900–1300 s; ``lunch_s`` is a wait at its top station.
    """
    return _track(
        (1000.0, -300.0, 300.0, 0.0),
        (walk_m, 20.0, 600.0, 0.0),
        (1500.0, 500.0, 400.0, lunch_s),
        (1000.0, -300.0, 300.0, 0.0),
    )


class TestLifts:
    """A ride is laid first, and the legs fill the time around it."""

    def test_a_ride_cuts_its_climbing_leg(self) -> None:
        """Descent, the walk to the cabin, the lift, descent."""
        points = _lift_day(400.0)
        timing = _record(points, [], [_ride(points, 900, 1300)])
        rows, _render, _summary = _breakdown(points, timing)

        assert _kinds(rows) == ["descent", "climb", "lift", "descent"]
        lift = rows[2]
        assert lift["duration_s"] == 400
        assert lift["moving_s"] == 0
        assert lift["lift_kind"] == "gondola"
        assert lift["ascent_m"] == pytest.approx(500.0, abs=1.0)

    def test_the_lift_row_is_indexed_as_the_wire_ride(self) -> None:
        """The same segments and stations the profile and map draw."""
        points = _lift_day(400.0)
        timing = _record(points, [], [_ride(points, 900, 1300)])
        rows, render, _summary = _breakdown(points, timing)

        (wired,) = render["lift_ranges"]
        (lift,) = [row for row in rows if row["kind"] == "lift"]
        assert (lift["from"], lift["to"]) == (wired["from"], wired["to"])
        assert (lift["point_from"], lift["point_to"]) == (
            wired["point_from"],
            wired["point_to"],
        )

    def test_a_short_remnant_joins_the_lift(self) -> None:
        """A walk shorter than two segments is the shuffle to the cabin."""
        assert LEFTOVER_MIN_SEGMENTS == 2
        points = _lift_day(25.0)
        timing = _record(points, [], [_ride(points, 900, 1300)])
        rows, _render, _summary = _breakdown(points, timing)

        assert _kinds(rows) == ["descent", "lift", "descent"]
        first, lift, last = rows
        # The lift takes the walk's ground but carries its ride's time only;
        # the walk's ten minutes go to the nearest descent, counted once.
        assert lift["duration_s"] == 400
        assert lift["moving_s"] == 0
        assert lift["from_m"] == pytest.approx(1000.0, abs=1.0)
        assert first["duration_s"] + last["duration_s"] == 300 + 600 + 300
        assert first["moving_s"] + last["moving_s"] == 300 + 600 + 300

    def test_a_lift_row_never_carries_moving_time(self) -> None:
        """Every lift row, remnant joined or not, moves for 0 s."""
        for walk_m in (25.0, 400.0):
            points = _lift_day(walk_m)
            timing = _record(points, [], [_ride(points, 900, 1300)])
            rows, _render, _summary = _breakdown(points, timing)

            lifts = [row for row in rows if row["kind"] == "lift"]
            assert [row["moving_s"] for row in lifts] == [0]
            assert [row["duration_s"] for row in lifts] == [400]

    def test_no_lift_gain_counts_in_any_climb(self) -> None:
        """The ride's 500 m is the lift row's; the climbs hold the walk's 20 m."""
        points = _lift_day(400.0)
        timing = _record(points, [], [_ride(points, 900, 1300)])
        rows, _render, _summary = _breakdown(points, timing)

        climbs = [row for row in rows if row["kind"] == "climb"]
        (lift,) = [row for row in rows if row["kind"] == "lift"]
        assert sum(row["ascent_m"] for row in climbs) == pytest.approx(20.0, abs=1.0)
        assert lift["ascent_m"] == pytest.approx(500.0, abs=1.0)
        for climb in climbs:
            assert climb["to"] < lift["from"] or climb["from"] > lift["to"]

    def test_a_stop_wholly_inside_a_ride_is_dropped(self) -> None:
        """A pause the ride's time covers (a cabin halted) is no stop row."""
        points = _lift_day(400.0, lunch_s=900.0)
        timing = _record(points, [(1000, 1700)], [_ride(points, 900, 1900)])
        rows, _render, summary = _breakdown(points, timing)

        assert summary is not None and len(summary["stops"]) == 1
        assert "stop" not in _kinds(rows)

    def test_a_stop_at_a_top_station_sits_between_the_rows(self) -> None:
        """Lunch at the top: lift, stop, descent, with no row split."""
        points = _track(
            (1000.0, -300.0, 300.0, 0.0),
            (1500.0, 500.0, 400.0, 1200.0),
            (1000.0, -300.0, 300.0, 0.0),
        )
        timing = _record(points, [(700, 1900)], [_ride(points, 300, 700)])
        rows, _render, _summary = _breakdown(points, timing)

        assert _kinds(rows) == ["descent", "lift", "stop", "descent"]
        lift, stop, descent = rows[1:]
        assert stop["from"] == stop["to"] == descent["from"] == lift["to"] + 1

    def test_a_stop_running_into_a_ride_ends_where_the_ride_starts(self) -> None:
        """The queue at the bottom station: a stop, then the lift, whole."""
        points = _track(
            (1000.0, -300.0, 300.0, 1200.0),
            (1500.0, 500.0, 400.0, 0.0),
            (1000.0, -300.0, 300.0, 0.0),
        )
        timing = _record(points, [(300, 1560)], [_ride(points, 1500, 1900)])
        rows, _render, _summary = _breakdown(points, timing)

        assert _kinds(rows) == ["descent", "stop", "lift", "descent"]
        stop, lift = rows[1], rows[2]
        assert stop["duration_s"] == 1200
        assert lift["duration_s"] == 400
        assert lift["moving_s"] == 0

    def test_a_pause_holding_a_ride_leaves_a_stop_each_side(self) -> None:
        """A wait, a short ride, a wait: one pause, two stops round the lift."""
        points = _track(
            (1000.0, -300.0, 300.0, 600.0),
            (1500.0, 500.0, 60.0, 600.0),
            (1000.0, -300.0, 300.0, 0.0),
        )
        timing = _record(points, [(300, 1560)], [_ride(points, 900, 960)])
        rows, _render, summary = _breakdown(points, timing)

        assert summary is not None and len(summary["stops"]) == 1
        assert _kinds(rows) == ["descent", "stop", "lift", "stop", "descent"]
        before, lift, after = rows[1:4]
        assert (before["duration_s"], lift["duration_s"], after["duration_s"]) == (
            600,
            60,
            600,
        )
        assert before["along_m"] == pytest.approx(1000.0, abs=1.0)
        assert after["along_m"] == pytest.approx(lift["to_m"], abs=0.1)
        assert after["lat"] == pytest.approx(_lat(2500.0), abs=1e-4)
        assert sum(row["duration_s"] for row in rows) == summary["total_s"]


class TestTimeInvariants:
    """The rows tile the day: their times add up to the summary's."""

    @pytest.mark.parametrize("walk_m", [25.0, 400.0])
    def test_durations_and_moving_times_add_up(self, walk_m: float) -> None:
        """Total and moving, exactly, with a lift, a stop and a pause."""
        points = _lift_day(walk_m, lunch_s=900.0)
        timing = _record(points, [(1300, 2200)], [_ride(points, 900, 1300)])
        timing["pauses"].insert(0, [310, 460, 7.0, 46.0])
        rows, _render, summary = _breakdown(points, timing)

        assert summary is not None
        assert sum(row["duration_s"] for row in rows) == summary["total_s"]
        assert sum(row["moving_s"] for row in rows) == summary["moving_s"]

    def test_line_rows_tile_every_segment_once_in_order(self) -> None:
        """Lifts, climbs and descents cover 0 … N−1 with no gap or overlap."""
        points = _lift_day(400.0, lunch_s=900.0)
        timing = _record(points, [(1300, 2200)], [_ride(points, 900, 1300)])
        rows, render, _summary = _breakdown(points, timing)

        line = [row for row in rows if row["kind"] != "stop"]
        assert line[0]["from"] == 0
        assert line[-1]["to"] == render["legs"][-1]["to"]
        for before, after in zip(line, line[1:], strict=False):
            assert after["from"] == before["to"] + 1

    def test_rows_run_along_the_line_in_order(self) -> None:
        """Each row starts where the one before ended."""
        points = _lift_day(400.0, lunch_s=900.0)
        timing = _record(points, [(1300, 2200)], [_ride(points, 900, 1300)])
        rows, _render, _summary = _breakdown(points, timing)

        for before, after in zip(rows, rows[1:], strict=False):
            assert after["from_m"] == pytest.approx(before["to_m"], abs=0.2)
        assert rows[0]["from_m"] == 0.0
        assert rows[-1]["to_m"] == pytest.approx(
            cumulative_distances(strip_time(points))[-1], abs=0.2
        )


class TestUntimed:
    """No times: the legs, with every time field None."""

    def test_rows_are_the_legs(self) -> None:
        """Climb and descent, measured, untimed, in the legs' indices."""
        points = strip_time(_track(*_CLIMB_DESCENT))
        render = build_track_render(points, None, ascent_m=None, descent_m=None)
        rows = day_breakdown(points, render, samples=None, timing=None, summary=None)

        assert _kinds(rows) == ["climb", "descent"]
        assert all(row["duration_s"] is None for row in rows)
        assert all(row["moving_s"] is None for row in rows)
        assert [(r["from"], r["to"]) for r in rows] == [
            (leg["from"], leg["to"]) for leg in render["legs"]
        ]

    def test_a_copys_rides_are_taken_out_of_the_legs(self) -> None:
        """SNOW-1736: the walk to the cabin is a climb; the ride is none."""
        points = strip_time(_lift_day(400.0))
        ride = {"from_m": 1400.0, "to_m": 2900.0, "kind": None, "duration_s": None}
        render = build_track_render(
            points, None, ascent_m=None, descent_m=None, lifts=[ride]
        )
        rows = day_breakdown(points, render, samples=None, timing=None, summary=None)

        assert _kinds(rows) == ["descent", "climb", "descent"]
        climb = rows[1]
        assert climb["from_m"] == pytest.approx(1000.0, abs=0.5)
        assert climb["to_m"] == pytest.approx(1400.0, abs=0.5)
        assert climb["ascent_m"] == pytest.approx(20.0, abs=0.5)
        assert sum(row["ascent_m"] for row in rows) == pytest.approx(20.0, abs=0.5)

    def test_a_ride_inside_a_leg_splits_it(self) -> None:
        """The leg either side of the ride is a row of its own, not dropped."""
        points = strip_time(_lift_day(400.0))
        ride = {"from_m": 1500.0, "to_m": 2500.0, "kind": None, "duration_s": None}
        render = build_track_render(
            points, None, ascent_m=None, descent_m=None, lifts=[ride]
        )
        rows = day_breakdown(points, render, samples=None, timing=None, summary=None)

        assert _kinds(rows) == ["descent", "climb", "climb", "descent"]
        before, after = rows[1], rows[2]
        assert before["to_m"] == pytest.approx(1500.0, abs=0.5)
        assert after["from_m"] == pytest.approx(2500.0, abs=0.5)
        assert after["to_m"] == pytest.approx(2900.0, abs=0.5)
        assert all(row["duration_s"] is None for row in rows)
        # The leg no ride touches keeps the leg's own indices.
        assert (rows[0]["from"], rows[0]["to"]) == (
            render["legs"][0]["from"],
            render["legs"][0]["to"],
        )

    def test_a_line_with_one_point_has_no_rows(self) -> None:
        """Nothing to cut."""
        render = {"geometry": [[_LON, 46.0, 2000.0]]}
        assert day_breakdown([], render, samples=None, timing=None, summary=None) == []


@pytest.fixture(scope="module")
def verbier() -> Any:
    """Return the Verbier day, parsed once for the module."""
    return parse_gpx(dict(recording_documents())["verbier-lift-served-day.gpx"])


class TestVerbierDay:
    """The canonical lift-served day."""

    def test_five_lifts_nine_stops_and_the_summary_s_times(self, verbier: Any) -> None:
        """Every ride and stop is a row, and the times add up."""
        rows, _render, summary = _breakdown(verbier.points, verbier.timing)

        assert summary is not None
        assert _kinds(rows).count("lift") == 5
        assert _kinds(rows).count("stop") == 9
        assert sum(row["duration_s"] for row in rows) == summary["total_s"]
        assert sum(row["moving_s"] for row in rows) == summary["moving_s"]
        assert all(row["moving_s"] == 0 for row in rows if row["kind"] == "stop")
        assert all(row["moving_s"] == 0 for row in rows if row["kind"] == "lift")

    def test_each_stop_is_on_the_segment_after_its_boundary(self, verbier: Any) -> None:
        """A stop's segment is the next row's first, wherever it falls."""
        rows, _render, _summary = _breakdown(verbier.points, verbier.timing)

        for index, row in enumerate(rows[:-1]):
            if row["kind"] == "stop":
                assert row["from"] == row["to"] == rows[index + 1]["from"]

    def test_line_rows_tile_every_segment_once(self, verbier: Any) -> None:
        """The real day's line rows cover 0 … N−1 in order."""
        rows, render, _summary = _breakdown(verbier.points, verbier.timing)

        line = [row for row in rows if row["kind"] != "stop"]
        assert line[0]["from"] == 0
        assert line[-1]["to"] == render["legs"][-1]["to"]
        for before, after in zip(line, line[1:], strict=False):
            assert after["from"] == before["to"] + 1


class TestAKeptLineWithGaps:
    """SNOW-1732: a gapped day is cut stretch by stretch."""

    FIRST = gapped.stretch(7.0, 2000.0, t0=0)
    SECOND = gapped.stretch(7.1, 3000.0, t0=3600)
    LINE = FIRST + SECOND

    def test_no_row_runs_across_the_gap_and_none_holds_its_time(self) -> None:
        """Two climbs, one per stretch, eight minutes between them."""
        timing = {"pauses": [], "gaps": [], "paused_s": 0}
        record = gapped.joined_record()
        render = build_track_render(
            strip_time(self.LINE),
            record,
            ascent_m=None,
            descent_m=None,
            breaks=gapped.BREAKS,
        )
        summary = timing_summary(self.LINE, timing, gapped.BREAKS)
        rows = day_breakdown(
            self.LINE,
            render,
            samples=record,
            timing=timing,
            summary=summary,
            breaks=gapped.BREAKS,
        )
        assert [row["kind"] for row in rows] == ["climb", "climb"]
        assert sum(row["duration_s"] for row in rows) == 480
        assert sum(row["moving_s"] for row in rows) == 480
        first, second = rows
        assert first["point_to"] < render["breaks"][0] <= second["point_from"]
        assert second["from"] == render["slope"]["gaps"][0] + 1
        assert second["from_m"] == pytest.approx(first["to_m"], abs=0.2)
        # No climb across the gap: 40 m a stretch.
        assert first["ascent_m"] + second["ascent_m"] == pytest.approx(80.0, abs=1)

    def test_an_untimed_gapped_day_is_its_legs(self) -> None:
        """No clock: each stretch's legs, untimed."""
        line = strip_time(self.LINE)
        render = build_track_render(
            line, None, ascent_m=None, descent_m=None, breaks=gapped.BREAKS
        )
        rows = day_breakdown(line, render, samples=None, timing=None, summary=None)
        assert len(rows) == 2
        assert rows[1]["point_from"] == render["breaks"][0]
        assert all(row["duration_s"] is None for row in rows)
