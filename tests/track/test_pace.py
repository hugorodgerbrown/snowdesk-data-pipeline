"""
tests/track/test_pace.py — the pace record and the rate read from many days.

SNOW-1650. ``track.pace`` is pure: rows in, record out; records in, rate
out. These pin the thresholds a leg and a rate must meet, the lift rule
for Down, the merge of one date's trips and the m/h a set rate shows.
"""

from __future__ import annotations

from typing import Any

import pytest

from track.pace import (
    PACE_RECORD_VERSION,
    estimated_m_per_h,
    is_touring_day,
    merge_records,
    pace_record,
    recorded_rate,
)


def _row(kind: str, **fields: Any) -> dict[str, Any]:
    """Return a ``day_breakdown`` row of one kind with the given fields."""
    return {"kind": kind, "duration_s": 3600, "distance_m": 0.0, **fields}


def _day(
    climb_s: float = 0, climb_m: float = 0, *, lifts: int = 0, units: float = 0
) -> dict[str, Any]:
    """Return a merged record holding one climb sum and an empty descent."""
    return {
        "v": PACE_RECORD_VERSION,
        "lifts": lifts,
        "climb": {"units": units, "seconds": climb_s, "metres": climb_m},
        "descent": {"units": 0.0, "seconds": 0.0, "metres": 0.0},
    }


class TestPaceRecord:
    """``pace_record`` keeps only legs that can be read."""

    def test_untimed_day_has_no_record(self) -> None:
        """No rows, or a row without times, gives None."""
        assert pace_record([]) is None
        assert pace_record([_row("climb", duration_s=None, ascent_m=500)]) is None

    def test_climb_and_descent_sums(self) -> None:
        """A counting climb and descent are summed with their Munter units."""
        record = pace_record(
            [
                _row("climb", ascent_m=600.0, distance_m=2000.0, duration_s=5400),
                _row("lift"),
                _row("descent", descent_m=600.0, distance_m=3000.0, duration_s=900),
            ]
        )
        assert record == {
            "v": PACE_RECORD_VERSION,
            "lifts": 1,
            "climb": {"units": 8.0, "seconds": 5400, "metres": 600.0},
            "descent": {"units": 9.0, "seconds": 900, "metres": 600.0},
        }

    @pytest.mark.parametrize(
        ("height", "seconds"), [(99.0, 3600), (500.0, 599), (None, 3600)]
    )
    def test_short_or_quick_legs_do_not_count(
        self, height: float | None, seconds: int
    ) -> None:
        """Under 100 m, under ten minutes, or with no height, a leg is left out."""
        record = pace_record([_row("climb", ascent_m=height, duration_s=seconds)])
        assert record is not None
        assert record["climb"] == {"units": 0.0, "seconds": 0.0, "metres": 0.0}

    def test_stops_are_not_counted(self) -> None:
        """A stop row adds nothing: leg time leaves stops out."""
        record = pace_record(
            [_row("climb", ascent_m=300.0, duration_s=3600), _row("stop")]
        )
        assert record is not None
        assert record["climb"]["seconds"] == 3600


class TestMergeAndTouringDay:
    """One date's trips merge into one day; piste days are not touring days."""

    def test_merge_sums_lifts_and_parts(self) -> None:
        """Two trips on one date add up."""
        merged = merge_records(
            [_day(3600, 400, units=6, lifts=1), _day(1800, 200, units=3)]
        )
        assert merged["lifts"] == 1
        assert merged["climb"] == {"units": 9.0, "seconds": 5400.0, "metres": 600.0}

    def test_touring_day(self) -> None:
        """A climb makes a touring day; a lift-served descent alone does not."""
        assert is_touring_day(_day(3600, 400))
        lift_descent = _day(lifts=2)
        lift_descent["descent"] = {"units": 9, "seconds": 900, "metres": 600}
        assert not is_touring_day(lift_descent)
        lift_descent["lifts"] = 0
        assert is_touring_day(lift_descent)


class TestRecordedRate:
    """``recorded_rate`` reads Σunits over Σhours and stands on enough data."""

    def test_rate_and_m_per_h(self) -> None:
        """Two days of 400 m in an hour, 6 units each: M6.0 at 400 m/h."""
        rate = recorded_rate([_day(3600, 400, units=6)] * 2, "up")
        assert rate == {
            "munter": 6.0,
            "m_per_h": 400,
            "days": 2,
            "metres": 800,
            "stands": True,
        }

    def test_one_day_does_not_stand(self) -> None:
        """One day is not enough, however big."""
        assert not recorded_rate([_day(3600, 1500, units=20)], "up")["stands"]

    def test_too_little_height_does_not_stand(self) -> None:
        """Two days under 500 m together do not stand."""
        assert not recorded_rate([_day(3600, 200, units=3)] * 2, "up")["stands"]

    def test_down_skips_lift_days(self) -> None:
        """Down reads only days with no lift ride."""
        day = _day()
        day["descent"] = {"units": 30, "seconds": 3600, "metres": 1000}
        lifted = {**day, "lifts": 3}
        rate = recorded_rate([lifted, lifted], "down")
        assert rate["munter"] is None
        assert rate["days"] == 0
        assert recorded_rate([day, day], "down")["munter"] == 30

    def test_no_days(self) -> None:
        """No days: no rate, and it does not stand."""
        assert recorded_rate([], "up") == {
            "munter": None,
            "m_per_h": None,
            "days": 0,
            "metres": 0,
            "stands": False,
        }


@pytest.mark.parametrize(("munter", "m_per_h"), [(4.0, 270), (3.5, 230), (10.0, 670)])
def test_estimated_m_per_h(munter: float, m_per_h: int) -> None:
    """A set rate shows the m/h it is near on a typical tour."""
    assert estimated_m_per_h(munter) == m_per_h
