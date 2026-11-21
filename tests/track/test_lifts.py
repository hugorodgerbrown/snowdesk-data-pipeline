"""
tests/track/test_lifts.py — Tests for track.lifts (SNOW-994).

Every rule a ride is found by, on synthetic tracks built here one fix a
second: the speed band's two ends, the straightness floor, the 40 m climb,
a descent and a skin climb that are not rides, a signal gap that is one
and one that is not, two candidates joined across a short slow-down, and
the station-to-station ends. Then the metres mapping and the pair test.
The calibration on the real Verbier day is in ``tests/routes/test_gpx.py``,
where the file is parsed.
"""

from __future__ import annotations

import math
from typing import Any

from track.geo import EARTH_RADIUS_M
from track.lifts import (
    CLIMB_MIN_M,
    SPEED_MAX_MS,
    SPEED_MIN_MS,
    _one_per_second,
    detect_lifts,
    position_at,
    ride_ranges_m,
    within_ride,
)
from track.slope_samples import cumulative_distances

# Metres per degree of latitude on the sphere ``haversine_m`` measures on.
_M_PER_DEG = EARTH_RADIUS_M * math.pi / 180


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
    """A ride's ground speed lies between 2.5 and 7 m/s."""

    def test_a_chair_at_4_m_s_is_a_ride(self) -> None:
        """A steady climbing chair is found, station to station."""
        track = _Track().stand(60).move(300, speed=4.0, climb_rate=1.0).stand(60)
        assert detect_lifts(track.points) == [[60, 360]]

    def test_the_bottom_of_the_band_counts(self) -> None:
        """Just over 2.5 m/s is still a lift."""
        track = _Track().stand(60)
        track.move(300, speed=SPEED_MIN_MS + 0.05, climb_rate=0.5).stand(60)
        assert detect_lifts(track.points) == [[60, 360]]

    def test_below_the_band_is_not(self) -> None:
        """2.3 m/s uphill is a fast skinner, not a lift."""
        track = _Track().stand(60).move(300, speed=2.3, climb_rate=0.5).stand(60)
        assert detect_lifts(track.points) == []

    def test_the_top_of_the_band_counts(self) -> None:
        """Just under 7 m/s is still a lift."""
        track = _Track().stand(60)
        track.move(200, speed=SPEED_MAX_MS - 0.05, climb_rate=2.0).stand(60)
        assert detect_lifts(track.points) == [[60, 260]]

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
        assert detect_lifts(track.points) == [[60, 100]]

    def test_a_straight_descent_is_not_a_ride(self) -> None:
        """A schuss at lift speed goes down, not up."""
        track = _Track().stand(60).move(300, speed=6.0, climb_rate=-1.5).stand(60)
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
        assert detect_lifts(track.points) == [[60, 463]]

    def test_a_gap_standing_still_is_not(self) -> None:
        """A long gap in one place is a lost signal at lunch."""
        track = _Track().stand(60).gap(600, north_m=5.0, climb_m=1.0).stand(60)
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
        assert detect_lifts(track.points) == [[60, 470]]

    def test_two_lifts_with_a_ski_between_stay_two(self) -> None:
        """A run down between two lifts parts them."""
        track = _Track().stand(60).move(200, speed=4.0, climb_rate=1.0)
        track.move(120, speed=8.0, climb_rate=-1.5, heading_deg=180.0)
        track.stand(60).move(200, speed=4.0, climb_rate=1.0).stand(60)
        rides = detect_lifts(track.points)
        assert len(rides) == 2
        assert rides[0] == [60, 260]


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
