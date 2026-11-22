"""
tests/track/test_speeds.py — Tests for track.speeds (SNOW-1545).

A climb's ascent speed in vertical metres an hour and a descent's in km/h,
both over moving time, and none under a minute of it; the day's two figures as total height (or ground)
over total moving time; and None wherever a speed cannot be read — an
untimed row, no moving time, no height, a lift or a stop.
"""

from __future__ import annotations

from typing import Any

import pytest

from track.speeds import MIN_MOVING_S, day_speeds, row_speed


def _row(kind: str, **figures: Any) -> dict[str, Any]:
    """Return a breakdown row of one kind with the given figures."""
    return {
        "kind": kind,
        "distance_m": 0.0,
        "ascent_m": 0.0,
        "descent_m": 0.0,
        "moving_s": 0,
        **figures,
    }


class TestRowSpeed:
    """One row's speed."""

    def test_a_climb_in_vertical_metres_an_hour(self) -> None:
        """410 m in 1h05m moving is 378 m/h."""
        assert row_speed(_row("climb", ascent_m=410.0, moving_s=3900)) == 378.0

    def test_a_descent_in_km_an_hour(self) -> None:
        """4.1 km in 7m14s moving is 34 km/h."""
        assert row_speed(
            _row("descent", distance_m=4100.0, moving_s=434)
        ) == pytest.approx(34.0, abs=0.05)

    @pytest.mark.parametrize("kind", ["lift", "stop"])
    def test_a_lift_or_a_stop_has_none(self, kind: str) -> None:
        """Only a climb or a descent has a speed."""
        assert row_speed(_row(kind, distance_m=2000.0, moving_s=400)) is None

    @pytest.mark.parametrize("moving_s", [None, 0])
    def test_no_moving_time_has_none(self, moving_s: int | None) -> None:
        """Untimed, or no time moving: nothing to divide by."""
        assert row_speed(_row("climb", ascent_m=200.0, moving_s=moving_s)) is None
        assert row_speed(_row("descent", distance_m=900.0, moving_s=moving_s)) is None

    def test_under_a_minute_moving_has_none(self) -> None:
        """A few seconds' scatter is not a speed; a minute is."""
        assert row_speed(_row("climb", ascent_m=2.0, moving_s=MIN_MOVING_S - 1)) is None
        assert row_speed(_row("climb", ascent_m=10.0, moving_s=MIN_MOVING_S)) == 600.0

    def test_a_climb_with_no_height_has_none(self) -> None:
        """A file with no heights has no ascent speed."""
        assert row_speed(_row("climb", ascent_m=None, moving_s=600)) is None


class TestDaySpeeds:
    """The day's two figures."""

    def test_totals_over_moving_time_not_an_average_of_rows(self) -> None:
        """Two climbs: 600 m in 1.5 h is 400 m/h, whatever each row's speed."""
        rows = [
            _row("climb", ascent_m=500.0, moving_s=3600),
            _row("lift", ascent_m=600.0, moving_s=0),
            _row("descent", distance_m=6000.0, moving_s=600),
            _row("stop", moving_s=0),
            _row("climb", ascent_m=100.0, moving_s=1800),
            _row("descent", distance_m=4000.0, moving_s=600),
        ]
        assert day_speeds(rows) == {
            "ascent_m_per_h": 400.0,
            "descent_km_per_h": 30.0,
        }

    def test_an_untimed_day_has_neither(self) -> None:
        """No moving time on any row: both None."""
        rows = [
            _row("climb", ascent_m=500.0, moving_s=None),
            _row("descent", distance_m=6000.0, moving_s=None),
        ]
        assert day_speeds(rows) == {"ascent_m_per_h": None, "descent_km_per_h": None}

    def test_a_day_with_no_climb_has_no_ascent_speed(self) -> None:
        """Lift-served, all downhill on foot: no climb, no ascent speed."""
        rows = [
            _row("lift", ascent_m=600.0, moving_s=0),
            _row("descent", distance_m=3000.0, moving_s=360),
        ]
        assert day_speeds(rows) == {"ascent_m_per_h": None, "descent_km_per_h": 30.0}
