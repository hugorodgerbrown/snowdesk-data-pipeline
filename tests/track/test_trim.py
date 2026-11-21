"""
tests/track/test_trim.py — Tests for track.trim (SNOW-1536).

cut_line:
  a window between stored points interpolates both ends onto the cut;
  a cut on a stored point keeps that point and adds none beside it;
  the elevation is interpolated, a null stays null, and a cut between a
    null and a number is null;
  a timed track (SNOW-751's fourth ordinate) is interpolated in whole
    seconds and re-based so its first kept point is at t = 0, and the
    original window is reported;
  an untimed track reports no window;
  the window is clamped to the track, and an empty or inverted one, or a
    track with no length, is refused.

rebase_timing:
  entries outside the window are dropped, those crossing it clipped and
    every one re-based; one clipped below the record's grain is dropped;
    paused_s is summed again; None passes through.

cut_profile:
  the geometry is cut as cut_line cuts it, and the climb and drop are
    summed over what is left.

All on synthetic tracks along a meridian, where a distance is a share of
the track's own measured length.
"""

from __future__ import annotations

import pytest

from track.slope_samples import cumulative_distances
from track.trim import (
    TrimError,
    cut_line,
    cut_profile,
    line_length_m,
    rebase_timing,
)


def _meridian(elevations: list[float | None], times: list[int] | None = None) -> list:
    """Return points 0.001° of latitude apart (about 111 m), one per height."""
    points: list[list] = []
    for index, ele in enumerate(elevations):
        point: list = [7.0, 46.0 + index * 0.001, ele]
        if times is not None:
            point.append(times[index])
        points.append(point)
    return points


def _leg_m(points: list) -> float:
    """Return the length of the first leg, in metres."""
    return cumulative_distances(points)[1]


class TestCutLine:
    """cut_line — the kept stretch of a track."""

    def test_window_between_points_interpolates_both_ends(self) -> None:
        """Each end lands on the cut, between the two points either side."""
        points = _meridian([1000.0, 1100.0, 1200.0, 1300.0])
        leg = _leg_m(points)

        cut = cut_line(points, leg * 0.5, leg * 2.5)

        assert len(cut.points) == 4
        assert cut.points[0][1] == pytest.approx(46.0005)
        assert cut.points[0][2] == pytest.approx(1050.0)
        assert cut.points[1:3] == points[1:3]
        assert cut.points[-1][1] == pytest.approx(46.0025)
        assert cut.points[-1][2] == pytest.approx(1250.0)
        assert line_length_m(cut.points) == pytest.approx(leg * 2, rel=1e-6)

    def test_cut_on_a_stored_point_keeps_that_point(self) -> None:
        """A cut on a vertex adds no near-duplicate beside it."""
        points = _meridian([1000.0, 1100.0, 1200.0])
        leg = _leg_m(points)

        cut = cut_line(points, leg, leg * 2)

        assert cut.points == points[1:]

    def test_null_elevation_stays_null(self) -> None:
        """A cut beside a missing height invents none."""
        points = _meridian([1000.0, None, 1200.0])
        leg = _leg_m(points)

        cut = cut_line(points, leg * 0.5, leg * 2)

        assert cut.points[0][2] is None
        assert cut.points[1][2] is None
        assert cut.points[2][2] == 1200.0

    def test_timed_track_rebased_to_zero(self) -> None:
        """Times are interpolated in whole seconds and start again at 0."""
        points = _meridian([1000.0, 1100.0, 1200.0], times=[0, 100, 300])
        leg = _leg_m(points)

        cut = cut_line(points, leg * 0.5, leg * 1.5)

        assert [point[3] for point in cut.points] == [0, 50, 150]
        assert all(isinstance(point[3], int) for point in cut.points)
        assert cut.t_from == 50
        assert cut.t_to == 200

    def test_untimed_track_reports_no_window(self) -> None:
        """Three ordinates in, three out, and no times."""
        points = _meridian([1000.0, 1100.0, 1200.0])

        cut = cut_line(points, 10.0, 150.0)

        assert all(len(point) == 3 for point in cut.points)
        assert cut.t_from is None
        assert cut.t_to is None

    def test_window_clamped_to_the_track(self) -> None:
        """Beyond either end is the end."""
        points = _meridian([1000.0, 1100.0])

        cut = cut_line(points, -50.0, 10_000.0)

        assert cut.points == points

    @pytest.mark.parametrize(("from_m", "to_m"), [(100.0, 100.0), (150.0, 50.0)])
    def test_empty_or_inverted_window_refused(self, from_m: float, to_m: float) -> None:
        """A window that keeps nothing is an error, not an empty line."""
        with pytest.raises(TrimError):
            cut_line(_meridian([1000.0, 1100.0, 1200.0]), from_m, to_m)

    def test_track_with_no_length_refused(self) -> None:
        """Two identical points have nothing to cut."""
        with pytest.raises(TrimError):
            cut_line([[7.0, 46.0, 1.0], [7.0, 46.0, 1.0]], 0.0, 1.0)

    def test_input_not_mutated(self) -> None:
        """The stored track is read, never rewritten."""
        points = _meridian([1000.0, 1100.0, 1200.0], times=[0, 100, 300])
        before = [list(point) for point in points]

        cut_line(points, 150.0, 222.0)

        assert points == before


class TestRebaseTiming:
    """rebase_timing — SNOW-751's record cut to the kept window."""

    # The shape ``track.timing.detect_pauses`` writes, at its own grain.
    TIMING = {
        "v": 1,
        "grain": {"radius_m": 30, "pause_s": 120, "join_s": 120, "gap_s": 60},
        "paused_s": 900,
        "pauses": [
            [100, 400, 7.0, 46.0],
            [1000, 1300, 7.1, 46.1],
            [2000, 2300, 7.2, 46.2],
        ],
        "gaps": [[500, 600], [2500, 2600]],
    }

    def test_outside_dropped_crossing_clipped_and_rebased(self) -> None:
        """Only the window survives, and it starts at 0."""
        rebased = rebase_timing(self.TIMING, 250, 2150)

        assert rebased is not None
        assert rebased["pauses"] == [
            [0, 150, 7.0, 46.0],
            [750, 1050, 7.1, 46.1],
            [1750, 1900, 7.2, 46.2],
        ]
        assert rebased["gaps"] == [[250, 350]]
        assert rebased["paused_s"] == 150 + 300 + 150
        assert rebased["grain"] == self.TIMING["grain"]
        assert rebased["v"] == 1

    def test_span_clipped_to_nothing_dropped(self) -> None:
        """A pause touching the window's edge is outside it."""
        rebased = rebase_timing(self.TIMING, 400, 1000)

        assert rebased is not None
        assert rebased["pauses"] == []
        assert rebased["gaps"] == [[100, 200]]
        assert rebased["paused_s"] == 0

    def test_clipped_below_the_grain_dropped(self) -> None:
        """A pause left under 120 s, or a gap left at 60 s, is not one."""
        rebased = rebase_timing(self.TIMING, 300, 2560)

        assert rebased is not None
        # [100, 400] keeps 100 s and [2500, 2600] keeps exactly 60 s.
        assert rebased["pauses"] == [[700, 1000, 7.1, 46.1], [1700, 2000, 7.2, 46.2]]
        assert rebased["gaps"] == [[200, 300]]
        assert rebased["paused_s"] == 600

    def test_the_input_is_not_mutated(self) -> None:
        """The original's record is what a Restore puts back."""
        before = repr(self.TIMING)
        rebase_timing(self.TIMING, 250, 2150)
        assert repr(self.TIMING) == before

    def test_none_passes_through(self) -> None:
        """An untimed route has no record to cut."""
        assert rebase_timing(None, 0, 10) is None

    def test_lifts_clipped_rebased_and_keep_their_kind(self) -> None:
        """SNOW-994: a ride is clipped like a pause, its kind carried."""
        timing = {
            **self.TIMING,
            "lifts": [[50, 300, "gondola"], [700, 900, None], [2400, 2700, None]],
            "lifts_checked": True,
        }
        rebased = rebase_timing(timing, 250, 2150)

        assert rebased is not None
        assert rebased["lifts"] == [[0, 50, "gondola"], [450, 650, None]]
        assert rebased["lifts_checked"] is True

    def test_a_record_without_lifts_stays_without(self) -> None:
        """A route timed before SNOW-994 has no rides, before or after."""
        rebased = rebase_timing(self.TIMING, 250, 2150)
        assert rebased is not None
        assert "lifts" not in rebased


class TestCutProfile:
    """cut_profile — the interim drawing's geometry and totals."""

    def test_cut_geometry_and_totals(self) -> None:
        """Climb and drop are the kept stretch's own."""
        geometry = _meridian([1000.0, 1200.0, 1100.0, 1300.0])
        leg = _leg_m(geometry)

        profile = cut_profile(geometry, leg, leg * 3)

        assert profile.geometry == geometry[1:]
        assert profile.ascent_m == pytest.approx(200.0)
        assert profile.descent_m == pytest.approx(100.0)

    def test_no_elevation_is_unknown(self) -> None:
        """No heights at all: unknown, not zero."""
        profile = cut_profile(_meridian([None, None, None]), 10.0, 200.0)

        assert profile.ascent_m is None
        assert profile.descent_m is None
