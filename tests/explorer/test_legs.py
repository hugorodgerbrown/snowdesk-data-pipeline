"""
tests/explorer/test_legs.py — the explorer's cut of a day into legs.

``apps.explorer.services.legs.simplify`` folds the stops in, joins like
with like, and joins a climb or descent of under 25 m to its neighbour;
``timeline`` lays the legs and stops out by the clock.
"""

from __future__ import annotations

from typing import Any

from apps.explorer.services.legs import MIN_LEG_HEIGHT_M, simplify, timeline


def _rows(*specs: tuple[Any, ...]) -> list[dict[str, Any]]:
    """Return breakdown rows, one per (kind, ascent, descent, seconds) spec.

    Each row is 10 segments, 10 vertices and 100 m long, laid end to end,
    with moving time equal to its time; a stop takes no segments.

    Args:
        *specs: (kind, ascent_m, descent_m, duration_s) per row.

    Returns:
        The rows, in order.

    """
    rows = []
    at = 0
    for kind, ascent, descent, seconds in specs:
        length = 0 if kind == "stop" else 10
        row = {
            "kind": kind,
            "from": at,
            "to": at + max(length - 1, 0),
            "point_from": at,
            "point_to": at + length,
            "from_m": at * 10.0,
            "to_m": (at + length) * 10.0,
            "distance_m": length * 10.0,
            "ascent_m": float(ascent),
            "descent_m": float(descent),
            "ele_from": 2000.0,
            "ele_to": 2000.0 + ascent - descent,
            "duration_s": float(seconds),
            "moving_s": None if kind in ("stop", "lift") else float(seconds),
            "lift_kind": "gondola" if kind == "lift" else None,
        }
        if kind == "stop":
            row.update({"lon": 7.0, "lat": 46.0, "along_m": at * 10.0})
        rows.append(row)
        at += length
    return rows


def _kinds(rows: list[dict[str, Any]]) -> list[str]:
    """Return each row's kind, in order.

    Args:
        rows: Legs.

    Returns:
        Their kinds.

    """
    return [row["kind"] for row in rows]


class TestSimplify:
    """``simplify``: the breakdown as a reader would cut it."""

    def test_a_stop_folds_into_the_leg_before_it(self) -> None:
        """Its time joins as standing time, not moving time."""
        legs = simplify(
            _rows(("descent", 0, 300, 600), ("stop", 0, 0, 900), ("lift", 400, 0, 420))
        )

        assert _kinds(legs) == ["descent", "lift"]
        assert legs[0]["duration_s"] == 1500
        assert legs[0]["moving_s"] == 600
        assert "lon" not in legs[0]

    def test_a_stop_that_opens_the_day_folds_into_the_first_leg(self) -> None:
        """There is no leg before it."""
        legs = simplify(_rows(("stop", 0, 0, 300), ("descent", 0, 300, 600)))

        assert _kinds(legs) == ["descent"]
        assert legs[0]["duration_s"] == 900

    def test_a_descent_split_by_a_stop_is_one_leg(self) -> None:
        """Like joins like once the stop is gone, end to end."""
        legs = simplify(
            _rows(
                ("descent", 0, 200, 300),
                ("stop", 0, 0, 600),
                ("descent", 5, 250, 400),
            )
        )

        assert _kinds(legs) == ["descent"]
        leg = legs[0]
        assert (leg["from"], leg["to"]) == (0, 19)
        assert (leg["point_from"], leg["point_to"]) == (0, 20)
        assert leg["distance_m"] == 200
        assert (leg["ascent_m"], leg["descent_m"]) == (5, 450)
        assert (leg["duration_s"], leg["moving_s"]) == (1300, 700)
        assert leg["ele_to"] == 2000 + 5 - 250

    def test_two_lifts_side_by_side_stay_two(self) -> None:
        """They are two rides."""
        legs = simplify(_rows(("lift", 300, 0, 400), ("lift", 500, 0, 500)))

        assert _kinds(legs) == ["lift", "lift"]

    def test_a_small_climb_inside_a_descent_is_not_a_leg(self) -> None:
        """The run either side of it joins up through it."""
        legs = simplify(
            _rows(
                ("descent", 0, 400, 600),
                ("climb", 2, 0, 60),
                ("descent", 0, 300, 500),
            )
        )

        assert _kinds(legs) == ["descent"]
        assert legs[0]["descent_m"] == 700
        assert legs[0]["ascent_m"] == 2

    def test_a_small_climb_between_lifts_joins_the_lift_before(self) -> None:
        """The walk from one lift to the next: no climb or descent beside it."""
        legs = simplify(
            _rows(("lift", 300, 0, 400), ("climb", 10, 0, 120), ("lift", 500, 0, 500))
        )

        assert _kinds(legs) == ["lift", "lift"]
        assert legs[0]["ascent_m"] == 310
        assert legs[0]["lift_kind"] == "gondola"

    def test_a_short_run_down_between_lifts_is_a_leg(self) -> None:
        """Hugo, 24 Nov 2026: the 29 m run between two Bruson lifts."""
        legs = simplify(
            _rows(
                ("lift", 500, 0, 400), ("descent", 0, 29, 120), ("lift", 500, 0, 500)
            ),
            min_height_m=50,
        )

        assert _kinds(legs) == ["lift", "descent", "lift"]
        assert legs[1]["descent_m"] == 29

    def test_drift_between_lifts_still_folds_in(self) -> None:
        """A few metres down between two stations is not a run."""
        legs = simplify(
            _rows(("lift", 500, 0, 400), ("descent", 0, 4, 60), ("lift", 500, 0, 500))
        )

        assert _kinds(legs) == ["lift", "lift"]

    def test_a_small_leg_that_opens_the_day_joins_the_next(self) -> None:
        """There is no leg before it."""
        legs = simplify(_rows(("climb", 5, 0, 60), ("lift", 300, 0, 400)))

        assert _kinds(legs) == ["lift"]
        assert legs[0]["from"] == 0

    def test_a_climb_of_the_minimum_height_is_a_leg(self) -> None:
        """The minimum height up is enough to stand alone."""
        legs = simplify(
            _rows(
                ("descent", 0, 400, 600),
                ("climb", MIN_LEG_HEIGHT_M, 0, 900),
                ("descent", 0, 300, 500),
            )
        )

        assert _kinds(legs) == ["descent", "climb", "descent"]

    def test_a_joined_pair_goes_the_way_it_went_further(self) -> None:
        """A small descent and a small climb make a climb when up wins."""
        legs = simplify(_rows(("descent", 0, 15, 60), ("climb", 20, 0, 300)))

        assert _kinds(legs) == ["climb"]

    def test_a_lone_small_leg_stays(self) -> None:
        """A day of one small climb still has a leg to show."""
        legs = simplify(_rows(("climb", 10, 0, 300)))

        assert _kinds(legs) == ["climb"]

    def test_an_untimed_day_keeps_no_time(self) -> None:
        """Unknown times stay unknown when rows join."""
        rows = _rows(("descent", 0, 200, 0), ("descent", 0, 200, 0))
        for row in rows:
            row["duration_s"] = row["moving_s"] = None

        legs = simplify(rows)

        assert legs[0]["duration_s"] is None
        assert legs[0]["moving_s"] is None
        assert legs[0]["leg_s"] is None

    def test_an_empty_day_has_no_legs(self) -> None:
        """Nothing in, nothing out."""
        assert simplify([]) == []


class TestLegTime:
    """SNOW-1649: a leg's leg time leaves out the stops folded into it."""

    def test_a_breather_inside_a_climb_stays_in_its_leg_time(self) -> None:
        """A pause under STOP_MIN_S is inside the climb row, so it counts."""
        rows = _rows(("climb", 300, 0, 3600))
        rows[0]["moving_s"] = 3000.0  # ten minutes of breathers

        legs = simplify(rows)

        assert legs[0]["stop_s"] == 0.0
        assert legs[0]["leg_s"] == 3600.0

    def test_a_stop_folded_into_a_climb_is_not_leg_time(self) -> None:
        """The 20-minute stop at the top is in the span, not the leg time."""
        legs = simplify(_rows(("climb", 300, 0, 3600), ("stop", 0, 0, 1200)))

        assert legs[0]["duration_s"] == 4800.0
        assert legs[0]["stop_s"] == 1200.0
        assert legs[0]["leg_s"] == 3600.0

    def test_a_stop_that_opens_the_day_is_not_leg_time(self) -> None:
        """Folded forward into the first leg, it is still left out."""
        legs = simplify(_rows(("stop", 0, 0, 900), ("climb", 300, 0, 3600)))

        assert legs[0]["stop_s"] == 900.0
        assert legs[0]["leg_s"] == 3600.0

    def test_stop_time_survives_joining_alike(self) -> None:
        """A climb cut by a stop is one leg; the stop stays out."""
        legs = simplify(
            _rows(
                ("climb", 200, 0, 1800),
                ("stop", 0, 0, 700),
                ("climb", 150, 0, 1500),
            )
        )

        assert _kinds(legs) == ["climb"]
        assert legs[0]["stop_s"] == 700.0
        assert legs[0]["leg_s"] == 3300.0

    def test_stop_time_survives_the_short_leg_merge(self) -> None:
        """A small descent with a stop joins its climb, stop time and all."""
        legs = simplify(
            _rows(
                ("climb", 300, 0, 3600),
                ("descent", 0, 5, 60),
                ("stop", 0, 0, 800),
            )
        )

        assert _kinds(legs) == ["climb"]
        assert legs[0]["stop_s"] == 800.0
        assert legs[0]["leg_s"] == 3660.0

    def test_the_timeline_still_tiles_the_day(self) -> None:
        """Leg time is beside the span; the blocks still add up to the day."""
        rows = _rows(
            ("lift", 400, 0, 600),
            ("climb", 300, 0, 3600),
            ("stop", 0, 0, 1200),
            ("descent", 0, 700, 900),
        )
        legs = simplify(rows)

        blocks = timeline(rows, legs)

        assert sum(block["duration_s"] for block in blocks) == 6300.0
        assert sum(leg["duration_s"] for leg in legs) == 6300.0


class TestTimeline:
    """``timeline`` lays a day's legs and stops out by the clock."""

    def test_a_stop_cuts_a_leg_into_two_blocks_of_it(self) -> None:
        """Both halves of a descent point at the one leg; the stop at none."""
        rows = _rows(
            ("lift", 300, 0, 600),
            ("descent", 0, 200, 300),
            ("stop", 0, 0, 900),
            ("descent", 0, 200, 300),
        )
        legs = simplify(rows)

        blocks = timeline(rows, legs)

        assert [(b["kind"], b["leg"]) for b in blocks] == [
            ("lift", 0),
            ("descent", 1),
            ("stop", None),
            ("descent", 1),
        ]
        assert [b["start_s"] for b in blocks] == [0.0, 600.0, 900.0, 1800.0]
        assert blocks[2]["point_from"] == blocks[2]["point_to"]

    def test_rows_of_one_leg_in_a_row_are_one_block(self) -> None:
        """A descent of two rows with no stop between is one block."""
        rows = _rows(("descent", 0, 200, 300), ("descent", 0, 100, 200))
        legs = simplify(rows)

        blocks = timeline(rows, legs)

        assert len(blocks) == 1
        assert blocks[0]["duration_s"] == 500.0
        assert (blocks[0]["from"], blocks[0]["to"]) == (rows[0]["from"], rows[1]["to"])

    def test_an_untimed_day_has_no_blocks(self) -> None:
        """Rows with no time make no timeline."""
        rows = _rows(("descent", 0, 200, 0), ("climb", 200, 0, 0))

        assert timeline(rows, simplify(rows)) == []
