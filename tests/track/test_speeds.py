"""
tests/track/test_speeds.py — Tests for track.speeds (SNOW-1545, SNOW-1649).

A climb's ascent speed in vertical metres an hour and a descent's in km/h,
and since SNOW-1649 each one's Munter rate, all over LEG time (a row's
``leg_s`` where it has one, its ``duration_s`` otherwise) and none under a
minute of it; the day's figures as totals over total leg time; Munter
printed to one decimal under 10 and whole from 10 up; and None wherever a
figure cannot be read — an untimed row, no height, a lift or a stop.
"""

from __future__ import annotations

from typing import Any

import pytest

from track.speeds import (
    MIN_LEG_S,
    day_speeds,
    leg_seconds,
    munter_units,
    round_munter,
    row_munter,
    row_speed,
)


def _row(kind: str, **figures: Any) -> dict[str, Any]:
    """Return a breakdown row of one kind with the given figures."""
    return {
        "kind": kind,
        "distance_m": 0.0,
        "ascent_m": 0.0,
        "descent_m": 0.0,
        "duration_s": 0,
        "moving_s": 0,
        **figures,
    }


class TestLegSeconds:
    """Which time a figure is read over."""

    def test_a_breakdown_row_reads_its_span(self) -> None:
        """Stops are their own rows, so a row's span is its leg time."""
        assert leg_seconds(_row("climb", duration_s=1800, moving_s=1500)) == 1800

    def test_an_explorer_leg_reads_its_leg_time(self) -> None:
        """A leg's ``leg_s`` leaves out the stops folded into it."""
        assert leg_seconds(_row("climb", duration_s=3000, leg_s=1800)) == 1800

    def test_an_untimed_row_has_none(self) -> None:
        """No times, no leg time."""
        assert leg_seconds(_row("climb", duration_s=None)) is None


class TestRowSpeed:
    """One row's speed, over its leg time."""

    def test_a_climb_in_vertical_metres_an_hour(self) -> None:
        """410 m in 1h05m is 378 m/h."""
        assert row_speed(_row("climb", ascent_m=410.0, duration_s=3900)) == 378.0

    def test_breathers_count_and_moving_time_is_not_read(self) -> None:
        """200 m in an hour is 200 m/h, however little of it was moving."""
        row = _row("climb", ascent_m=200.0, duration_s=3600, moving_s=1800)
        assert row_speed(row) == 200.0

    def test_a_descent_in_km_an_hour(self) -> None:
        """4.1 km in 7m14s is 34 km/h."""
        assert row_speed(
            _row("descent", distance_m=4100.0, duration_s=434)
        ) == pytest.approx(34.0, abs=0.05)

    @pytest.mark.parametrize("kind", ["lift", "stop"])
    def test_a_lift_or_a_stop_has_none(self, kind: str) -> None:
        """Only a climb or a descent has a speed."""
        assert row_speed(_row(kind, distance_m=2000.0, duration_s=400)) is None

    @pytest.mark.parametrize("seconds", [None, 0])
    def test_no_leg_time_has_none(self, seconds: int | None) -> None:
        """Untimed, or no time at all: nothing to divide by."""
        assert row_speed(_row("climb", ascent_m=200.0, duration_s=seconds)) is None
        assert row_speed(_row("descent", distance_m=900.0, duration_s=seconds)) is None

    def test_under_a_minute_has_none(self) -> None:
        """A few seconds' scatter is not a speed; a minute is."""
        assert row_speed(_row("climb", ascent_m=2.0, duration_s=MIN_LEG_S - 1)) is None
        assert row_speed(_row("climb", ascent_m=10.0, duration_s=MIN_LEG_S)) == 600.0

    def test_a_climb_with_no_height_has_none(self) -> None:
        """A file with no heights has no ascent speed."""
        assert row_speed(_row("climb", ascent_m=None, duration_s=600)) is None


class TestMunter:
    """Munter units and rates."""

    def test_a_unit_is_a_kilometre_or_a_hundred_metres(self) -> None:
        """5.2 km and 1,320 m up is 18.4 units (Help's worked example)."""
        assert munter_units(5200.0, 1320.0) == pytest.approx(18.4)

    @pytest.mark.parametrize(
        ("rate", "printed"),
        [
            (3.74, 3.7),
            (3.75, 3.8),
            (9.94, 9.9),
            (9.96, 10.0),
            (14.2, 14.0),
            (14.5, 15.0),
        ],
    )
    def test_one_decimal_under_ten_whole_from_ten(
        self, rate: float, printed: float
    ) -> None:
        """M3.7, but M14."""
        assert round_munter(rate) == printed

    def test_a_climb_counts_its_ascent(self) -> None:
        """1.2 km and 251 m up (3.71 units) in 59 min is M3.8."""
        row = _row("climb", distance_m=1200.0, ascent_m=251.0, duration_s=59 * 60)
        assert row_munter(row) == 3.8

    def test_a_descent_counts_its_descent(self) -> None:
        """1 km and 400 m down (5 units) in half an hour is M10."""
        row = _row(
            "descent",
            distance_m=1000.0,
            descent_m=400.0,
            ascent_m=30.0,
            duration_s=1800,
        )
        assert row_munter(row) == 10.0

    def test_an_explorer_leg_reads_its_leg_time(self) -> None:
        """Stops folded into a leg do not slow its rate."""
        row = _row(
            "climb", distance_m=1000.0, ascent_m=300.0, duration_s=5400, leg_s=3600
        )
        assert row_munter(row) == 4.0

    @pytest.mark.parametrize("kind", ["lift", "stop"])
    def test_a_lift_or_a_stop_has_none(self, kind: str) -> None:
        """Only a climb or a descent has a rate."""
        assert row_munter(_row(kind, distance_m=2000.0, duration_s=600)) is None

    def test_unknown_height_untimed_or_short_has_none(self) -> None:
        """Nothing to read: no height, no time, or under a minute."""
        assert row_munter(_row("climb", ascent_m=None, duration_s=600)) is None
        assert row_munter(_row("climb", ascent_m=100.0, duration_s=None)) is None
        assert (
            row_munter(_row("climb", ascent_m=100.0, duration_s=MIN_LEG_S - 1)) is None
        )


class TestDaySpeeds:
    """The day's figures."""

    def test_totals_over_leg_time_not_an_average_of_rows(self) -> None:
        """Two climbs: 600 m in 1.5 h is 400 m/h, whatever each row's speed."""
        rows = [
            _row("climb", ascent_m=500.0, distance_m=1000.0, duration_s=3600),
            _row("lift", ascent_m=600.0, duration_s=400),
            _row("descent", distance_m=6000.0, descent_m=500.0, duration_s=600),
            _row("stop", duration_s=1200),
            _row("climb", ascent_m=100.0, distance_m=500.0, duration_s=1800),
            _row("descent", distance_m=4000.0, descent_m=300.0, duration_s=600),
        ]
        assert day_speeds(rows) == {
            # (1.5 km + 6 units) / 1.5 h = 5.0; (10 km + 8 units) / (1/3) h = 54
            "ascent_m_per_h": 400.0,
            "descent_km_per_h": 30.0,
            "ascent_munter": 5.0,
            "descent_munter": 54.0,
        }

    def test_an_untimed_day_has_none(self) -> None:
        """No time on any row: every figure None."""
        rows = [
            _row("climb", ascent_m=500.0, duration_s=None),
            _row("descent", distance_m=6000.0, duration_s=None),
        ]
        assert set(day_speeds(rows).values()) == {None}

    def test_a_day_with_no_climb_has_no_ascent_figures(self) -> None:
        """Lift-served, all downhill: no climb, no ascent speed or rate."""
        rows = [
            _row("lift", ascent_m=600.0, duration_s=400),
            _row("descent", distance_m=3000.0, descent_m=300.0, duration_s=360),
        ]
        figures = day_speeds(rows)
        assert figures["ascent_m_per_h"] is None
        assert figures["ascent_munter"] is None
        assert figures["descent_km_per_h"] == 30.0
        assert figures["descent_munter"] == 60.0
