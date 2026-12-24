"""
tests/track/test_lifts.py — Tests for track.lifts (SNOW-994).

Every rule a ride is found by, on synthetic tracks built here one fix a
second: the speed band's two ends, the straightness floor, the 40 m climb,
a ride down held steady and a run that is not (SNOW-1559), a skin
climb that is not a ride, a signal gap that is one
and one that is not, two candidates joined across a short slow-down, and
the station-to-station ends, and the station anchors each ride carries
(SNOW-1546). Then the metres mapping — on a thinned line, each end placed
at its station by its anchor, and by time when it has none — and the pair
test, and the rides a saved day missed in a signal gap (SNOW-1740). The
calibration on the real Verbier day is in
``tests/routes/test_gpx.py``, where the file is parsed; here, only that
its rides' anchors are their first and last fixes on the lift.
"""

from __future__ import annotations

import math
from typing import Any

import pytest

from apps.routes.services import gpx
from apps.routes.services.canonical import recording_documents
from track.geo import EARTH_RADIUS_M, haversine_m
from track.lifts import (
    CLIMB_MIN_M,
    SPEED_MAX_MS,
    SPEED_MIN_MS,
    _one_per_second,
    anchored_metres,
    detect_lifts,
    metres_at,
    missed_rides,
    position_at,
    ride_ranges_m,
    within_ride,
)
from track.slope_samples import cumulative_distances

# Metres per degree of latitude on the sphere ``haversine_m`` measures on.
_M_PER_DEG = EARTH_RADIUS_M * math.pi / 180


def _times(rides: list[list[Any]]) -> list[list[Any]]:
    """Return each ride's ``[t_from, t_to]``, its anchors left off."""
    return [ride[:2] for ride in rides]


class _Track:
    """A synthetic recording, built leg by leg one fix a second."""

    def __init__(self) -> None:
        """Start at the origin, at 1,500 m, at t = 0."""
        self.north_m = 0.0
        self.east_m = 0.0
        self.ele = 1500.0
        self.t = 0
        self.points: list[list[Any]] = [self._fix()]

    def _fix(self) -> list[Any]:
        """Return the current position as ``[lon, lat, ele, t]``."""
        lat = 46.0 + self.north_m / _M_PER_DEG
        lon = 7.0 + self.east_m / (_M_PER_DEG * math.cos(math.radians(46.0)))
        return [lon, lat, round(self.ele, 1), self.t]

    def move(
        self,
        seconds: int,
        *,
        speed: float,
        climb_rate: float = 0.0,
        heading_deg: float = 0.0,
        wiggle_m: float = 0.0,
    ) -> _Track:
        """Move for ``seconds`` at ``speed`` m/s, logging a fix each second.

        Args:
            seconds: How long.
            speed: Ground speed, m/s.
            climb_rate: Vertical speed, m/s (negative descends).
            heading_deg: Bearing, degrees clockwise from north.
            wiggle_m: Amplitude of a sideways zigzag, metres, which makes
                the leg crooked.

        Returns:
            The track, for chaining.

        """
        heading = math.radians(heading_deg)
        for second in range(seconds):
            self.north_m += speed * math.cos(heading)
            self.east_m += speed * math.sin(heading)
            self.ele += climb_rate
            self.t += 1
            point = self._fix()
            if wiggle_m:
                side = wiggle_m * (1 if (second // 10) % 2 else -1)
                point[0] += side / (_M_PER_DEG * math.cos(math.radians(46.0)))
            self.points.append(point)
        return self

    def gap(self, seconds: int, *, north_m: float, climb_m: float) -> _Track:
        """Jump ``north_m`` and ``climb_m`` in one step ``seconds`` long.

        Args:
            seconds: The gap's length.
            north_m: Distance covered in it.
            climb_m: Height gained in it.

        Returns:
            The track, for chaining.

        """
        self.north_m += north_m
        self.ele += climb_m
        self.t += seconds
        self.points.append(self._fix())
        return self

    def stand(self, seconds: int) -> _Track:
        """Stand still for ``seconds``."""
        return self.move(seconds, speed=0.0)


class TestSpeedBand:
    """A ride's ground speed lies between 2 and 7 m/s."""

    def test_a_chair_at_4_m_s_is_a_ride(self) -> None:
        """A steady climbing chair is found, station to station."""
        track = _Track().stand(60).move(300, speed=4.0, climb_rate=1.0).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 360]]

    def test_the_bottom_of_the_band_counts(self) -> None:
        """Just over 2 m/s is still a lift."""
        track = _Track().stand(60)
        track.move(300, speed=SPEED_MIN_MS + 0.05, climb_rate=0.5).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 360]]

    def test_a_drag_at_2_3_m_s_is_a_ride(self) -> None:
        """SNOW-1561: the Bruson drag, 2.3 m/s and 0.5 m/s up, straight."""
        track = _Track().stand(60).move(300, speed=2.3, climb_rate=0.5).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 360]]

    def test_below_the_band_is_not(self) -> None:
        """1.8 m/s uphill is under the band, however straight."""
        track = _Track().stand(60).move(300, speed=1.8, climb_rate=0.5).stand(60)
        assert detect_lifts(track.points) == []

    def test_the_top_of_the_band_counts(self) -> None:
        """Just under 7 m/s is still a lift."""
        track = _Track().stand(60)
        track.move(200, speed=SPEED_MAX_MS - 0.05, climb_rate=2.0).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 260]]

    def test_above_the_band_is_not(self) -> None:
        """Faster than 7 m/s is a road, not a lift."""
        track = _Track().stand(60).move(200, speed=9.0, climb_rate=2.0).stand(60)
        assert detect_lifts(track.points) == []


class TestShape:
    """A ride climbs, straight, at least 40 m."""

    def test_a_crooked_climb_is_not_a_ride(self) -> None:
        """A zigzag at lift speed falls below the straightness floor."""
        track = _Track().stand(60)
        track.move(300, speed=4.0, climb_rate=1.0, wiggle_m=25.0).stand(60)
        assert detect_lifts(track.points) == []

    def test_a_climb_under_40_m_is_not_a_ride(self) -> None:
        """A short rise at lift speed is a cat track, not a lift."""
        track = _Track().stand(60)
        track.move(30, speed=4.0, climb_rate=(CLIMB_MIN_M - 5) / 30).stand(60)
        assert detect_lifts(track.points) == []

    def test_a_climb_just_over_40_m_is_a_ride(self) -> None:
        """The floor itself counts."""
        track = _Track().stand(60)
        track.move(40, speed=4.0, climb_rate=(CLIMB_MIN_M + 2) / 40).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 100]]

    def test_a_steady_fall_is_a_ride_down(self) -> None:
        """SNOW-1559: a cabin held at 4 m/s on the way down is a ride."""
        track = _Track().stand(60).move(300, speed=4.0, climb_rate=-1.5).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 360]]

    def test_a_fall_whose_speed_swings_is_not_a_ride(self) -> None:
        """SNOW-1559: the same line skied, speed swinging ±40%, is a run."""
        track = _Track().stand(60)
        for _ in range(8):
            track.move(20, speed=4.5 * 1.4, climb_rate=-1.5)
            track.move(20, speed=4.5 * 0.6, climb_rate=-1.5)
        track.stand(60)
        assert detect_lifts(track.points) == []

    def test_a_skin_climb_is_not_a_ride(self) -> None:
        """A climb on foot at 0.1 m/s vertical is the skier's own."""
        track = _Track().move(3000, speed=0.6, climb_rate=0.1)
        assert detect_lifts(track.points) == []

    def test_an_unknown_height_is_not_a_ride(self) -> None:
        """No elevation, nothing to say it climbed."""
        track = _Track().stand(60).move(300, speed=4.0, climb_rate=1.0).stand(60)
        points = [[*point[:2], None, point[3]] for point in track.points]
        assert detect_lifts(points) == []


class TestSignalGap:
    """A gap whose implied speed and climb fit is a ride."""

    def test_a_gap_up_a_cable_car_is_a_ride(self) -> None:
        """403 s, 2,800 m along and 640 m up: the Jumbo."""
        track = _Track().stand(60).gap(403, north_m=2800.0, climb_m=640.0)
        track.stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 463]]

    def test_a_gap_down_is_not_a_ride(self) -> None:
        """SNOW-1559: a gap has no speeds to test for steadiness, so stays up-only."""
        track = _Track().stand(60).gap(403, north_m=2800.0, climb_m=-640.0)
        track.stand(60)
        assert detect_lifts(track.points) == []

    def test_a_gap_standing_still_is_not(self) -> None:
        """A long gap in one place is a lost signal at lunch."""
        track = _Track().stand(60).gap(600, north_m=5.0, climb_m=1.0).stand(60)
        assert detect_lifts(track.points) == []

    def test_a_stale_fix_after_a_gap_is_left_out(self) -> None:
        """The Mont Gelée cable car (15 Dec 2026): the first fix out of the gap
        has the top's height but a position 220 m up the line, and the
        next is 600 m on 8 s later. The ride runs station to station.
        """
        track = _Track().stand(60).gap(235, north_m=220.0, climb_m=263.0)
        track.gap(8, north_m=600.0, climb_m=0.0).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 303]]

    def test_a_gap_with_a_queue_in_it_is_a_ride(self) -> None:
        """Five minutes queuing and four riding, all out of signal: 822 m in
        540 s is under the speed band, but 268 m up in it is no skinner.
        """
        track = _Track().stand(60).gap(540, north_m=822.0, climb_m=268.0)
        track.stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 600]]

    def test_a_long_queue_under_station_speed_is_still_a_ride(self) -> None:
        """400 m and 200 m up in 540 s: 0.74 m/s, under the station trim's
        floor, but a ride on its own, so it is not trimmed away.
        """
        track = _Track().stand(60).gap(540, north_m=400.0, climb_m=200.0)
        track.stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 600]]

    def test_a_gap_that_climbs_in_place_is_not_a_ride(self) -> None:
        """40 m up in 100 s at the same spot: a frozen position, not a cable."""
        track = _Track().stand(60).gap(100, north_m=1.0, climb_m=40.0)
        track.stand(60)
        assert detect_lifts(track.points) == []

    def test_a_slow_climb_out_of_signal_is_not_a_ride(self) -> None:
        """Twenty minutes skinning out of signal, 150 m up: 0.125 m/s."""
        track = _Track().stand(60).gap(1200, north_m=600.0, climb_m=150.0)
        track.stand(60)
        assert detect_lifts(track.points) == []

    def test_a_stale_fix_is_only_dropped_after_a_gap(self) -> None:
        """A jump with no gap before it is left alone: nothing is a ride."""
        track = _Track().stand(60).gap(8, north_m=600.0, climb_m=0.0).stand(60)
        assert detect_lifts(track.points) == []

    def test_a_gap_going_down_is_not(self) -> None:
        """A gap that loses height is not a lift."""
        track = _Track().stand(60).gap(400, north_m=2000.0, climb_m=-300.0)
        track.stand(60)
        assert detect_lifts(track.points) == []


class TestJoin:
    """Two candidates close together and still straight are one ride."""

    def test_a_short_slow_down_joins(self) -> None:
        """A chair slowing for 10 s at a pylon stays one ride."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=1.0)
        track.move(10, speed=1.0, climb_rate=0.2)
        track.move(200, speed=4.0, climb_rate=1.0).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 470]]

    def test_two_lifts_with_a_ski_between_stay_two(self) -> None:
        """A run down between two lifts parts them."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=1.0)
        track.move(120, speed=8.0, climb_rate=-1.5, heading_deg=180.0)
        track.stand(60).move(200, speed=4.0, climb_rate=1.0).stand(60)
        rides = detect_lifts(track.points)
        assert len(rides) == 2
        assert rides[0][:2] == [60, 260]

    def test_a_cabin_stopped_on_the_way_down_joins(self) -> None:
        """SNOW-1559: 100 s stood still mid-line is one ride down."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=-1.0)
        track.stand(100).move(200, speed=4.0, climb_rate=-1.0).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 560]]

    def test_a_long_stop_on_the_way_down_parts_the_rides(self) -> None:
        """Beyond ``HALT_S`` the two falls stay two."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=-1.0)
        track.stand(300).move(200, speed=4.0, climb_rate=-1.0).stand(60)
        assert len(detect_lifts(track.points)) == 2

    def test_a_walk_between_two_falls_parts_them(self) -> None:
        """Ends further apart than ``HALT_M`` are two places, not one cabin."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=-1.0)
        track.move(60, speed=0.8).move(200, speed=4.0, climb_rate=-1.0).stand(60)
        assert len(detect_lifts(track.points)) == 2

    def test_a_dog_leg_on_the_way_down_parts_the_rides(self) -> None:
        """A stop between two falls at right angles is two lifts."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=-1.0)
        track.stand(100)
        track.move(200, speed=4.0, climb_rate=-1.0, heading_deg=90.0).stand(60)
        assert len(detect_lifts(track.points)) == 2

    def test_a_short_ride_down_with_a_stop_is_timed_on_the_move(self) -> None:
        """SNOW-1559: two 60 s halves and a 100 s stop are still one ride.

        Timed end to end, 480 m in 220 s is under the speed band; the
        stop is left out of the time.
        """
        track = _Track().stand(60).move(60, speed=4.0, climb_rate=-1.0)
        track.stand(100).move(60, speed=4.0, climb_rate=-1.0).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 280]]

    def test_a_run_straight_off_a_lift_keeps_the_lift(self) -> None:
        """SNOW-1559: a ride up and an unsteady run down are not one candidate."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=1.0)
        track.stand(15)
        for _ in range(5):
            track.move(20, speed=6.3, climb_rate=-1.0)
            track.move(20, speed=2.7, climb_rate=-1.0)
        track.stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 260]]

    def test_a_stop_between_two_rides_up_is_left_alone(self) -> None:
        """The standstill join is for rides down; rides up are as before."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=1.0)
        track.stand(100).move(200, speed=4.0, climb_rate=1.0).stand(60)
        assert len(detect_lifts(track.points)) == 2


class TestAnchors:
    """Each ride carries its two stations' positions (SNOW-1546)."""

    def test_the_anchors_are_the_first_and_last_fix_on_the_lift(self) -> None:
        """``[t_from, t_to, lon_from, lat_from, lon_to, lat_to]``."""
        track = _Track().stand(60).move(300, speed=4.0, climb_rate=1.0).stand(60)
        rides = detect_lifts(track.points)
        bottom, top = track.points[60], track.points[360]
        assert rides == [[60, 360, bottom[0], bottom[1], top[0], top[1]]]

    def test_a_gap_ride_is_anchored_either_side_of_it(self) -> None:
        """The Jumbo's stations are the fixes before and after the dropout."""
        track = _Track().stand(60).gap(403, north_m=2800.0, climb_m=640.0)
        track.stand(60)
        bottom, top = track.points[60], track.points[61]
        assert detect_lifts(track.points)[0][2:] == [
            bottom[0],
            bottom[1],
            top[0],
            top[1],
        ]

    def test_the_verbier_rides_are_anchored_on_their_fixes(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """On the real day each anchor is within 5 m of its ride's end fix."""
        seen: list[tuple[list[Any], list[list[Any]]]] = []

        def recording(points: list[Any]) -> list[list[Any]]:
            """Detect as the ingest does, keeping the series and the rides."""
            rides = detect_lifts(points)
            seen.append((list(points), rides))
            return rides

        monkeypatch.setattr(gpx, "detect_lifts", recording)
        gpx.parse_gpx(dict(recording_documents())["verbier-lift-served-day.gpx"])

        series, rides = seen[0]
        assert len(rides) == 5
        by_time: dict[int, list[Any]] = {}
        for fix in series:
            by_time.setdefault(int(fix[3]), fix)
        for t_from, t_to, lon_from, lat_from, lon_to, lat_to in rides:
            bottom, top = by_time[t_from], by_time[t_to]
            assert haversine_m(lat_from, lon_from, bottom[1], bottom[0]) <= 5.0
            assert haversine_m(lat_to, lon_to, top[1], top[0]) <= 5.0


class TestDegenerate:
    """Short or crowded series."""

    def test_one_fix_has_no_ride(self) -> None:
        """Nothing to read."""
        assert detect_lifts([[7.0, 46.0, 1000.0, 0]]) == []

    def test_many_fixes_in_one_second_are_read_once(self) -> None:
        """A logger stuck on one second cannot crowd a window."""
        points = [[7.0, 46.0, 1000.0, 5]] * 50 + [[7.0, 46.0, 1000.0, 6]]
        assert len(_one_per_second(points)) == 2


class TestWithinRide:
    """The ingest's test for a pair of fixes on a lift."""

    def test_a_pair_inside_a_ride_is_on_it(self) -> None:
        """Both fixes inside the window."""
        assert within_ride([[10, 100, None]], 10, 100)

    def test_a_pair_crossing_the_end_is_not(self) -> None:
        """One fix after the ride is the skier's own."""
        assert not within_ride([[10, 100, None]], 99, 101)


class TestRideRangesM:
    """Rides land on the stored track in along-track metres."""

    def _line(self) -> list[list[Any]]:
        """Return a straight north line, a stored point every 100 m and 25 s."""
        return [[7.0, 46.0 + 100 * k / _M_PER_DEG, 1000.0, 25 * k] for k in range(11)]

    def test_times_interpolate_to_metres(self) -> None:
        """A ride from 25 s to 62.5 s runs from 100 m to 250 m."""
        ranges = ride_ranges_m(self._line(), [[25, 62.5, "gondola"]])
        assert ranges == [
            {"from_m": 100.0, "to_m": 250.0, "kind": "gondola", "duration_s": 37}
        ]

    def test_metres_are_the_samplers(self) -> None:
        """The far end of the track is the sampler's own length."""
        line = self._line()
        ranges = ride_ranges_m(line, [[0, 250, None]])
        assert ranges[0]["to_m"] == round(cumulative_distances(line)[-1], 1)

    def test_a_ride_beyond_the_track_is_clamped_or_dropped(self) -> None:
        """Past the end clamps to it; wholly past it collapses and goes."""
        line = self._line()
        assert ride_ranges_m(line, [[300, 400, None]]) == []
        assert ride_ranges_m(line, [[200, 400, None]])[0]["from_m"] == 800.0

    def test_an_untimed_track_has_no_range(self) -> None:
        """No time on the points, nowhere to put a ride."""
        line = [point[:3] for point in self._line()]
        assert ride_ranges_m(line, [[25, 50, None]]) == []

    def test_no_lifts_no_range(self) -> None:
        """A record without rides answers nothing."""
        assert ride_ranges_m(self._line(), None) == []


class TestRideRangesOnAThinnedLine:
    """A ride's ends land at its stations however thin the line (SNOW-1546).

    The full series walks 150 m to the bottom station, waits 200 s, rides
    1,000 m up in 250 s, waits 200 s at the top and walks 150 m on. The
    stored line keeps only the walk's ends, the start of the bottom wait
    and the end of the top one, so a ride placed by time alone starts
    mid-wait, hundreds of metres short of the cable.
    """

    def _series(self) -> _Track:
        """Return the full-resolution recording."""
        track = _Track().move(100, speed=1.5).stand(200)
        return (
            track.move(250, speed=4.0, climb_rate=1.0).stand(200).move(100, speed=1.5)
        )

    def _thinned(self, track: _Track) -> list[list[Any]]:
        """Return the stored line: t = 0, 100 (wait starts), 750, 850."""
        return [track.points[t] for t in (0, 100, 750, 850)]

    def test_the_ride_starts_and_ends_at_its_stations(self) -> None:
        """From 150 m to 1,150 m, within a metre."""
        track = self._series()
        rides = detect_lifts(track.points)
        assert _times(rides) == [[300, 550]]
        stored = [[*ride[:2], None, *ride[2:]] for ride in rides]
        (ride,) = ride_ranges_m(self._thinned(track), stored)
        assert ride["from_m"] == pytest.approx(150.0, abs=1.0)
        assert ride["to_m"] == pytest.approx(1150.0, abs=1.0)
        assert ride["duration_s"] == 250

    def test_a_ride_with_no_anchors_is_placed_by_time(self) -> None:
        """A three-item ride keeps today's numbers."""
        line = self._thinned(self._series())
        times = [float(point[3]) for point in line]
        cumulative = cumulative_distances(line)
        (ride,) = ride_ranges_m(line, [[300, 550, "chairlift"]])
        assert ride == {
            "from_m": round(metres_at(times, cumulative, 300), 1),
            "to_m": round(metres_at(times, cumulative, 550), 1),
            "kind": "chairlift",
            "duration_s": 250,
        }
        # Mid-wait, well short of the station: what the anchors put right.
        assert ride["from_m"] > 400.0

    def test_a_null_end_falls_back_for_that_end_only(self) -> None:
        """A trim's cut start is placed by time; the top keeps its station."""
        track = self._series()
        (anchored,) = detect_lifts(track.points)
        line = self._thinned(track)
        times = [float(point[3]) for point in line]
        cumulative = cumulative_distances(line)
        ride = [300, 550, None, None, None, anchored[4], anchored[5]]
        (placed,) = ride_ranges_m(line, [ride])
        assert placed["from_m"] == round(metres_at(times, cumulative, 300), 1)
        assert placed["to_m"] == pytest.approx(1150.0, abs=1.0)


class TestAnchoredMetres:
    """The one projection a stop and a ride's station share."""

    def test_no_anchor_is_placed_by_time(self) -> None:
        """None interpolates the window's start."""
        line: list[list[Any]] = [[7.0, 46.0, 1000.0, 0], [7.0, 46.01, 1000.0, 100]]
        cumulative = cumulative_distances(line)
        assert anchored_metres(line, [0.0, 100.0], cumulative, 50, 50, None) == (
            pytest.approx(cumulative[-1] / 2)
        )

    def test_no_overlapping_segment_is_placed_by_time(self) -> None:
        """A window past the line's end clamps by time, whatever the anchor."""
        line: list[list[Any]] = [[7.0, 46.0, 1000.0, 0], [7.0, 46.01, 1000.0, 100]]
        cumulative = cumulative_distances(line)
        placed = anchored_metres(line, [0.0, 100.0], cumulative, 200, 200, (7.0, 46.0))
        assert placed == cumulative[-1]


class TestPositionAt:
    """Where a stored timed track was at a time."""

    def test_between_two_points(self) -> None:
        """Half way in time is half way along."""
        line = [[7.0, 46.0, 1000.0, 0], [7.2, 46.2, 1000.0, 100]]
        lon, lat = position_at(line, 50) or (0.0, 0.0)
        assert (round(lon, 6), round(lat, 6)) == (7.1, 46.1)

    def test_clamped_to_the_ends(self) -> None:
        """Before the start is the start; after the end is the end."""
        line = [[7.0, 46.0, 1000.0, 10], [7.2, 46.2, 1000.0, 100]]
        assert position_at(line, 0) == (7.0, 46.0)
        assert position_at(line, 500) == (7.2, 46.2)

    def test_an_untimed_track_has_no_position(self) -> None:
        """No clock to read."""
        assert position_at([[7.0, 46.0, 1000.0]], 0) is None
        assert position_at([], 0) is None


class TestEndsAtTheTop:
    """SNOW-1561: a ride up ends at its top, not in the run down off it."""

    def test_a_tail_down_past_the_noise_is_cut(self) -> None:
        """A window into the run still climbs on balance; its tail goes."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=1.0)
        track.move(20, speed=6.0, climb_rate=-1.0).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 260]]

    def test_station_noise_under_the_tolerance_stays(self) -> None:
        """A metre's dip at the top is the height's noise, not a run."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=1.0)
        track.move(2, speed=4.0, climb_rate=-0.5).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 262]]


class TestMissedRides:
    """SNOW-1740: a ride up a signal gap that a stored day does not hold."""

    def _stale_fix_day(self) -> _Track:
        """Return the Mont Gelée shape: a 235 s gap ending on a stale fix."""
        track = _Track().stand(60).gap(235, north_m=220.0, climb_m=263.0)
        return track.gap(8, north_m=600.0, climb_m=0.0).stand(60)

    def _thinned(self, track: _Track, times: tuple[int, ...]) -> list[list[Any]]:
        """Return the stored line: only the fixes at ``times``."""
        return [point for point in track.points if point[3] in times]

    def test_a_stale_fix_ride_on_a_thinned_line_is_found(self) -> None:
        """The stored line keeps the wait, the stale fix and the top."""
        line = self._thinned(self._stale_fix_day(), (0, 30, 60, 295, 303, 333, 363))
        (found,) = missed_rides(line, None, [[60, 295]], [], overlap_m=0.5)
        assert found["ride"][:2] == [60, 303]
        assert found["from_m"] == pytest.approx(0.0, abs=1.0)
        assert found["to_m"] == pytest.approx(820.0, abs=1.0)

    def test_the_mont_gele_ride_as_it_was_saved_is_found(self) -> None:
        """Hugo's 15 Dec 2026 day, its stored points around the cable car.

        The upload recorded a 235 s gap from 969 s; the fix that ends it
        is stale. The ride runs from the bottom station to the top.
        """
        line = [
            [7.268467, 46.099595, 2715, 789],
            [7.26855, 46.099548, 2714.6, 832],
            [7.268572, 46.099495, 2714.6, 834],
            [7.26845, 46.099325, 2716.4, 880],
            [7.268473, 46.099217, 2718.2, 894],
            [7.268487, 46.099202, 2718.8, 897],
            [7.268575, 46.099192, 2720.4, 911],
            [7.26863, 46.099165, 2720.2, 919],
            [7.268682, 46.099077, 2720.6, 969],
            [7.271405, 46.098377, 2983, 1204],
            [7.278825, 46.096518, 2982.8, 1212],
            [7.278935, 46.096473, 2984, 1232],
            [7.278973, 46.096465, 2984, 1234],
            [7.279078, 46.096488, 2993, 1447],
        ]
        (found,) = missed_rides(line, None, [[969, 1204]], [], overlap_m=0.5)
        assert found["ride"][:2] == [969, 1212]
        # Had the file recorded a gap only after the top, the bare stretch
        # up the cable would be the thinning's, and no ride is taken.
        assert missed_rides(line, None, [[1234, 1447]], [], overlap_m=0.5) == []

    def test_a_queued_gap_ride_is_found(self) -> None:
        """Five minutes queuing and four riding, all out of signal."""
        track = _Track().stand(60).gap(540, north_m=822.0, climb_m=268.0)
        line = self._thinned(track.stand(60), (0, 60, 600, 660))
        (found,) = missed_rides(line, [], [[60, 600]], [], overlap_m=0.5)
        assert found["ride"][:2] == [60, 600]

    def test_a_ride_down_is_not(self) -> None:
        """A steady cabin down is a ride, but only a climb is missed in a gap."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=-1.0).stand(60)
        assert detect_lifts(track.points) != []
        assert missed_rides(track.points, None, [[100, 161]], [], overlap_m=0.5) == []

    def test_a_wide_spacing_with_no_recorded_gap_is_not(self) -> None:
        """The thinning left 403 s between two points; the file had no gap."""
        track = _Track().stand(60).move(403, speed=5.0, climb_rate=1.5).stand(60)
        line = self._thinned(track, (0, 60, 463, 523))
        assert detect_lifts(line) != []
        assert missed_rides(line, None, [[500, 520]], [], overlap_m=0.5) == []

    def test_a_gap_under_half_the_climb_is_not(self) -> None:
        """A chair seen climbing 200 m, then 70 m up a short gap at the top."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=1.0)
        track.gap(70, north_m=280.0, climb_m=70.0).stand(60)
        assert _times(detect_lifts(track.points)) == [[60, 330]]
        assert missed_rides(track.points, None, [[260, 330]], [], overlap_m=0.5) == []

    def test_a_gap_holding_most_of_the_climb_is(self) -> None:
        """The same chair seen for 50 m and out of signal for 210 m."""
        track = _Track().stand(60).move(50, speed=4.0, climb_rate=1.0)
        track.gap(210, north_m=840.0, climb_m=210.0).stand(60)
        found = missed_rides(track.points, None, [[110, 320]], [], overlap_m=0.5)
        assert [entry["ride"][:2] for entry in found] == [[60, 320]]

    def test_a_ride_over_a_taken_range_is_not(self) -> None:
        """A stored ride, or a lift the owner marked, already covers it."""
        line = self._thinned(self._stale_fix_day(), (0, 30, 60, 295, 303, 333, 363))
        (found,) = missed_rides(line, None, [[60, 295]], [], overlap_m=0.5)
        taken = [[found["from_m"] + 10.0, found["to_m"] + 50.0]]
        assert missed_rides(line, None, [[60, 295]], taken, overlap_m=0.5) == []

    def test_a_range_touching_it_by_less_than_the_tolerance_is_not_taken(
        self,
    ) -> None:
        """A neighbouring ride that meets it at a station leaves it found."""
        line = self._thinned(self._stale_fix_day(), (0, 30, 60, 295, 303, 333, 363))
        (found,) = missed_rides(line, None, [[60, 295]], [], overlap_m=0.5)
        taken = [[found["to_m"] - 0.2, found["to_m"] + 100.0]]
        assert missed_rides(line, None, [[60, 295]], taken, overlap_m=0.5) == [found]

    def test_a_ride_in_a_later_stretch_is_placed_along_the_kept_line(self) -> None:
        """A break adds no metres: the second stretch starts where the first ends."""
        walk = _Track().move(100, speed=1.0)
        first = self._thinned(walk, (0, 100))
        second = [
            [point[0], point[1], point[2], point[3] + 1000]
            for point in self._thinned(
                self._stale_fix_day(), (0, 30, 60, 295, 303, 333, 363)
            )
        ]
        found = missed_rides(
            first + second, [len(first)], [[1060, 1295]], [], overlap_m=0.5
        )
        assert [entry["ride"][:2] for entry in found] == [[1060, 1303]]
        assert found[0]["from_m"] == pytest.approx(100.0, abs=1.0)

    def test_an_untimed_line_or_no_gaps_finds_nothing(self) -> None:
        """No clock, or no recorded gap, to judge a ride by."""
        line = self._thinned(self._stale_fix_day(), (0, 30, 60, 295, 303, 333, 363))
        assert missed_rides(line, None, [], [], overlap_m=0.5) == []
        untimed = [point[:3] for point in line]
        assert missed_rides(untimed, None, [[60, 295]], [], overlap_m=0.5) == []

    def test_a_stretch_of_one_point_adds_no_metres(self) -> None:
        """A lone point before a break is no line, and moves nothing on."""
        line = self._thinned(self._stale_fix_day(), (0, 30, 60, 295, 303, 333, 363))
        lone = [[6.9, 45.9, 1000.0, -100]]
        (found,) = missed_rides(lone + line, [1], [[60, 295]], [], overlap_m=0.5)
        assert found["from_m"] == pytest.approx(0.0, abs=1.0)

    def test_a_missing_height_finds_nothing(self) -> None:
        """A gap whose end has no height cannot say how much it climbed."""
        line = self._thinned(self._stale_fix_day(), (0, 30, 60, 295, 303, 333, 363))
        gaps: list[list[Any]] = [[60, 295], ["x", None], [60]]
        assert len(missed_rides(line, None, gaps, [], overlap_m=0.5)) == 1
        line[3] = [*line[3][:2], None, line[3][3]]
        assert missed_rides(line, None, [[60, 295]], [], overlap_m=0.5) == []
