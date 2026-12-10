"""
tests/routes/test_estimate.py — how long a line would take you (SNOW-1651).

``munter_duration_s`` times a line's untimed breakdown rows at a pace:
climbs at Up, descents at Down, rounded to ten minutes, None on an
unknown climb. ``estimate_for`` builds those rows from a render, so a
there-and-back line gives one climb and one descent.
"""

from __future__ import annotations

from typing import Any

import pytest

from apps.routes.services.estimate import estimate_for, munter_duration_s
from track.render import build_track_render

PACE = {"up": 4.0, "down": 10.0}


def _row(kind: str, distance_m: float, ascent_m: Any, descent_m: Any) -> dict[str, Any]:
    """Return an untimed breakdown row."""
    return {
        "kind": kind,
        "distance_m": distance_m,
        "ascent_m": ascent_m,
        "descent_m": descent_m,
    }


class TestMunterDurationS:
    """Climbs at Up, descents at Down."""

    def test_the_worked_example(self) -> None:
        """5.2 km and 1,320 m up at M3.7: 18.4 units, 5h00m."""
        rows = [_row("climb", 5200.0, 1320.0, 0.0)]
        assert munter_duration_s(rows, {"up": 3.7, "down": 10.0}) == 5 * 3600

    def test_climb_and_descent_at_their_own_rates(self) -> None:
        """8 units up at 4 is 2 h; 10 units down at 10 is 1 h."""
        rows = [
            _row("climb", 2000.0, 600.0, 0.0),
            _row("descent", 4000.0, 0.0, 600.0),
        ]
        assert munter_duration_s(rows, PACE) == 3 * 3600

    def test_rounds_to_ten_minutes(self) -> None:
        """An estimate is not quoted to the minute, and never under ten."""
        estimate = munter_duration_s([_row("climb", 1300.0, 170.0, 0.0)], PACE)
        assert estimate is not None
        assert estimate % 600 == 0
        assert munter_duration_s([_row("climb", 10.0, 1.0, 0.0)], PACE) == 600

    @pytest.mark.parametrize(
        "rows",
        [
            [],
            [_row("climb", 5000.0, None, None)],
            [_row("stop", 0.0, 0.0, 0.0)],
            [_row("climb", 0.0, 0.0, 0.0)],
        ],
    )
    def test_no_estimate(self, rows: list[dict[str, Any]]) -> None:
        """No rows, an unknown climb or no ground: no estimate."""
        assert munter_duration_s(rows, PACE) is None


class TestEstimateFor:
    """The rows come from the line's render, as the trip page cuts it."""

    def test_a_there_and_back_line(self) -> None:
        """Up 600 m over 2.2 km and back: 8.2 units each way, about 2h50m."""
        up = [[7.0, 46.0 + index * 0.002, 1500.0 + index * 60] for index in range(11)]
        points: list[list[float | None]] = [*up, *reversed(up[:-1])]  # type: ignore[list-item]
        render = build_track_render(points, None, ascent_m=600.0, descent_m=600.0)
        # 8.224 units at 4 (2.056 h) + 8.224 at 10 (0.822 h) = 2.878 h.
        assert estimate_for(points, render, None, PACE) == 2 * 3600 + 50 * 60
