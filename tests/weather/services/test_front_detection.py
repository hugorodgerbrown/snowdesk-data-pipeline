"""
tests/weather/services/test_front_detection.py — the pure front rules (SNOW-1676).

No database: ``find_fronts`` and its parts over hand-built grids and
hours. Covers smoothing against hand-computed values (one pass, none, and
the settings' overrides), a missing neighbour or temperature left out and
a point with no change left missing, adjacent warm and cold areas kept as
two fronts that do not suppress each other, a same-kind downwind point
suppressed while a missing or calm wind keeps it, the FROM-to-movement
conversion and cancelling winds, the area threshold, and two disconnected
fronts of one kind with distinct keys. The database side is in
``test_front_detection_db.py``.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from apps.weather.models import Front
from apps.weather.services.front_detection import (
    FrontParameters,
    PointHour,
    RunHours,
    downwind_neighbour,
    find_fronts,
    front_direction,
    movement_direction,
    smooth,
    snapshot_times,
    temperature_changes,
)
from apps.weather.services.grid_areas import KM_PER_DEGREE
from apps.weather.services.storm_detection import GridSpot, grid_adjacency

RUN = datetime.date(2026, 12, 18)
T0 = datetime.datetime(2026, 12, 18, 0, tzinfo=datetime.UTC)
T1 = T0 + datetime.timedelta(hours=6)

# A 15 km lattice: orthogonal neighbours only (a diagonal is 21 km, over
# grid_areas.NEIGHBOUR_KM).
LAT_STEP = 15 / KM_PER_DEGREE
LON_STEP = 15 / (KM_PER_DEGREE * 0.6947)  # cos(46°)

# No smoothing, any single point a front: the rules one at a time.
BARE = FrontParameters(delta_c=1.6, smoothing=0, area_points=1, step_hours=6)

Kind = Front.Kind

WEST = (270.0, 40.0)  # blows from the west: the air moves east
CALM = (270.0, 0.0)
NONE = (None, None)


def lattice(rows: int, columns: int, country: str = "CH") -> dict[int, GridSpot]:
    """Return a ``rows`` × ``columns`` grid, pk ``row * 100 + column``."""
    return {
        row * 100 + column: GridSpot(
            46.0 + row * LAT_STEP, 7.0 + column * LON_STEP, country
        )
        for row in range(rows)
        for column in range(columns)
    }


def run_hours(
    grid: dict[int, GridSpot],
    change: dict[int, float],
    wind: Any = WEST,
) -> RunHours:
    """Return two snapshots' hours: 0 °C at T0, plus ``change`` at T1.

    A point not in ``change`` stays at 0 °C. ``wind`` is one
    ``(direction, speed)`` for every point, or ``{pk: (direction, speed)}``.
    """
    winds = wind if isinstance(wind, dict) else dict.fromkeys(grid, wind)
    return {
        T0: {pk: PointHour(0.0, *winds.get(pk, NONE)) for pk in grid},
        T1: {pk: PointHour(change.get(pk, 0.0), *winds.get(pk, NONE)) for pk in grid},
    }


class TestSmoothing:
    """Each pass averages a point with its neighbours."""

    CHAIN = {1: frozenset({2}), 2: frozenset({1, 3}), 3: frozenset({2})}

    def test_one_pass_against_hand_computed_values(self) -> None:
        """(3 + 0) / 2, (3 + 0 - 3) / 3, (0 - 3) / 2."""
        assert smooth({1: 3.0, 2: 0.0, 3: -3.0}, self.CHAIN, 1) == {
            1: pytest.approx(1.5),
            2: pytest.approx(0.0),
            3: pytest.approx(-1.5),
        }

    def test_two_passes_smooth_the_first_pass(self) -> None:
        """The second pass reads the first's values."""
        assert smooth({1: 3.0, 2: 0.0, 3: -3.0}, self.CHAIN, 2) == {
            1: pytest.approx(0.75),
            2: pytest.approx(0.0),
            3: pytest.approx(-0.75),
        }

    def test_zero_passes_leave_the_changes(self) -> None:
        """Smoothing off: the raw changes."""
        assert smooth({1: 3.0, 2: 0.0}, self.CHAIN, 0) == {1: 3.0, 2: 0.0}

    def test_a_missing_neighbour_is_left_out_and_a_missing_point_stays_missing(
        self,
    ) -> None:
        """Point 2 has no change: 1 and 3 average without it, 2 is never filled."""
        triangle = {
            1: frozenset({2, 3}),
            2: frozenset({1, 3}),
            3: frozenset({1, 2}),
        }
        result = smooth({1: 2.0, 3: 4.0}, triangle, 1)
        assert result == {1: pytest.approx(3.0), 3: pytest.approx(3.0)}
        assert 2 not in result

    def test_the_settings_and_their_overrides(self, settings: Any) -> None:
        """Each figure is its setting unless given; occluded stays off."""
        settings.FRONT_DELTA_C = 2.5
        settings.FRONT_SMOOTHING = 3
        settings.FRONT_AREA_POINTS = 7
        settings.FRONT_STEP_HOURS = 3
        assert FrontParameters.from_settings() == FrontParameters(
            delta_c=2.5, smoothing=3, area_points=7, step_hours=3
        )
        assert FrontParameters.from_settings(
            delta_c=1.0, area_points=2, smoothing=0
        ) == FrontParameters(delta_c=1.0, smoothing=0, area_points=2, step_hours=3)

    def test_smoothing_changes_what_crosses_the_threshold(self) -> None:
        """One warm spike at 3 °C among calm neighbours falls under 1.6 smoothed."""
        grid = lattice(1, 3)
        hours = run_hours(grid, {1: 3.0}, wind=NONE)
        assert find_fronts(grid, hours, RUN, BARE)
        smoothed = FrontParameters(
            delta_c=1.6, smoothing=1, area_points=1, step_hours=6
        )
        assert find_fronts(grid, hours, RUN, smoothed) == []


class TestChanges:
    """Which points have a change over a snapshot."""

    def test_a_point_missing_a_temperature_at_either_hour_is_dropped(self) -> None:
        """No temperature now or six hours before: no change."""
        hours: RunHours = {
            T0: {1: PointHour(0.0, *NONE), 2: PointHour(None, *NONE)},
            T1: {
                1: PointHour(None, *NONE),
                2: PointHour(2.0, *NONE),
                3: PointHour(1.0, *NONE),
            },
        }
        assert temperature_changes(hours, T1, 6) == {}

    def test_a_snapshot_needs_the_hour_a_step_before(self) -> None:
        """Midnight of the run has no earlier hour; an off-step hour is no end."""
        times = [T0, T1, T1 + datetime.timedelta(hours=1)]
        assert snapshot_times(times, RUN, 6) == [T1]

    def test_the_day_before_the_run_starts_no_snapshot(self) -> None:
        """SNOW-1708: hours before the run's midnight end or start nothing."""
        before = [T0 - datetime.timedelta(hours=n) for n in (6, 12, 18, 24)]
        assert snapshot_times([*before, T0, T1], RUN, 6) == [T1]

    def test_a_snapshot_with_no_change_is_skipped(self) -> None:
        """Every temperature missing at T1: nothing found."""
        grid = lattice(1, 2)
        hours: RunHours = {
            T0: {pk: PointHour(0.0, *WEST) for pk in grid},
            T1: {pk: PointHour(None, *WEST) for pk in grid},
        }
        assert find_fronts(grid, hours, RUN, BARE) == []


class TestKindsAndLeadingEdge:
    """Warm and cold apart; only the leading edge of each."""

    def test_adjacent_warm_and_cold_areas_stay_two_fronts(self) -> None:
        """Columns 0-1 warm, 2-3 cold, wind from the west.

        Column 0's downwind neighbour is warm, so it goes; column 1's is
        cold, which does not suppress it. Cold column 2 goes behind column
        3. Neither area links to the other.
        """
        grid = lattice(2, 4)
        change = {pk: (3.0 if pk % 100 < 2 else -3.0) for pk in grid}
        fronts = find_fronts(grid, run_hours(grid, change), RUN, BARE)
        assert [(f.kind, len(f.points)) for f in fronts] == [
            (Kind.COLD, 2),
            (Kind.WARM, 2),
        ]
        cold, warm = fronts
        assert {lon for _lat, lon in warm.points} == {grid[1].longitude}
        assert {lon for _lat, lon in cold.points} == {grid[3].longitude}
        assert warm.mean_change_c == 3.0
        assert cold.mean_change_c == -3.0

    def test_a_same_kind_downwind_point_is_suppressed(self) -> None:
        """A warm row moving east keeps only its eastmost point."""
        grid = lattice(1, 3)
        change = dict.fromkeys(grid, 2.0)
        [front] = find_fronts(grid, run_hours(grid, change), RUN, BARE)
        assert front.points == [[grid[2].latitude, grid[2].longitude]]
        assert (
            downwind_neighbour(0, grid, grid_adjacency(grid), PointHour(2.0, *WEST))
            == 1
        )

    @pytest.mark.parametrize("wind", [NONE, CALM, (270.0, None), (None, 30.0)])
    def test_a_missing_or_calm_wind_keeps_the_point(self, wind: Any) -> None:
        """No movement, no downwind neighbour: the whole row stays."""
        grid = lattice(1, 3)
        change = dict.fromkeys(grid, 2.0)
        [front] = find_fronts(grid, run_hours(grid, change, wind=wind), RUN, BARE)
        assert len(front.points) == 3
        assert front.mean_direction_deg is None

    def test_no_neighbour_in_the_cone_keeps_the_point(self) -> None:
        """A wind from the north moves air south; the row has no one there."""
        grid = lattice(1, 3)
        change = dict.fromkeys(grid, 2.0)
        [front] = find_fronts(
            grid, run_hours(grid, change, wind=(0.0, 30.0)), RUN, BARE
        )
        assert len(front.points) == 3
        assert front.mean_direction_deg == 180.0

    def test_the_closest_bearing_wins(self) -> None:
        """A wind from the south-west moves air north-east, both neighbours in the cone.

        North lies at 0°, 45° off. East's great-circle bearing starts just
        north of 90° on a parallel, so it is a shade under 45° off and wins.
        A wind from the south-south-west (202.5°) moves air at 22.5°,
        nearer north.
        """
        grid = lattice(2, 2)
        adjacency = grid_adjacency(grid)
        assert downwind_neighbour(0, grid, adjacency, PointHour(0.0, 225.0, 30.0)) == 1
        assert (
            downwind_neighbour(0, grid, adjacency, PointHour(0.0, 202.5, 30.0)) == 100
        )
        assert downwind_neighbour(0, grid, adjacency, PointHour(0.0, *WEST)) == 1

    def test_a_tie_in_angle_goes_to_the_nearest(self) -> None:
        """Two neighbours on one bearing: the nearer is downwind."""
        grid = {
            1: GridSpot(46.0, 7.0, "CH"),
            2: GridSpot(46.0 + LAT_STEP, 7.0, "CH"),
            3: GridSpot(46.0 + LAT_STEP / 2, 7.0, "CH"),
        }
        adjacency = {1: frozenset({2, 3})}
        assert downwind_neighbour(1, grid, adjacency, PointHour(0.0, 180.0, 30.0)) == 3


class TestDirection:
    """A FROM direction turns into the way the air moves."""

    @pytest.mark.parametrize(
        ("blows_from", "moves_to"),
        [(350.0, 170.0), (10.0, 190.0), (180.0, 0.0), (None, None)],
    )
    def test_from_to_movement(
        self, blows_from: float | None, moves_to: float | None
    ) -> None:
        """Plus 180°, wrapped."""
        assert movement_direction(blows_from) == moves_to

    def test_cancelling_winds_give_none(self) -> None:
        """Equal winds from the west and the east cancel."""
        hours = {1: PointHour(0.0, 270.0, 30.0), 2: PointHour(0.0, 90.0, 30.0)}
        assert front_direction([1, 2], hours) is None

    def test_the_mean_is_speed_weighted(self) -> None:
        """350° and 10° at equal speed average to north: the air moves south."""
        hours = {1: PointHour(0.0, 350.0, 30.0), 2: PointHour(0.0, 10.0, 30.0)}
        assert front_direction([1, 2], hours) == 180.0


class TestAreas:
    """The area threshold, and disconnected fronts."""

    def test_the_area_threshold(self) -> None:
        """A row of three is a front at three points, not at four."""
        grid = lattice(1, 3)
        hours = run_hours(grid, dict.fromkeys(grid, 2.0), wind=NONE)
        three = FrontParameters(delta_c=1.6, smoothing=0, area_points=3, step_hours=6)
        four = FrontParameters(delta_c=1.6, smoothing=0, area_points=4, step_hours=6)
        assert len(find_fronts(grid, hours, RUN, three)) == 1
        assert find_fronts(grid, hours, RUN, four) == []

    def test_under_the_delta_is_no_front(self) -> None:
        """1.5 °C misses the 1.6 °C bar; -1.6 °C meets it."""
        grid = lattice(1, 2)
        hours = run_hours(grid, {0: 1.5, 1: -1.6}, wind=NONE)
        [front] = find_fronts(grid, hours, RUN, BARE)
        assert front.kind == Kind.COLD

    def test_two_disconnected_fronts_of_one_kind_have_distinct_keys(self) -> None:
        """Columns 0 and 3 cool, with a gap between: two cold fronts."""
        grid = lattice(2, 4, country="AT")
        change = {pk: -2.0 for pk in grid if pk % 100 in (0, 3)}
        fronts = find_fronts(grid, run_hours(grid, change, wind=NONE), RUN, BARE)
        assert len(fronts) == 2
        assert len({front.key() for front in fronts}) == 2
        first, second = fronts
        assert first.anchor == (grid[0].latitude, grid[0].longitude)
        assert second.anchor == (grid[3].latitude, grid[3].longitude)
        assert first.countries == ["AT"]
        assert (first.valid_from, first.valid_to) == (T0, T1)

    def test_a_point_with_no_country_adds_none(self) -> None:
        """A front over a point outside every region lists only the others."""
        grid = lattice(1, 2)
        grid[1] = GridSpot(grid[1].latitude, grid[1].longitude, "")
        hours = run_hours(grid, dict.fromkeys(grid, 2.0), wind=NONE)
        [front] = find_fronts(grid, hours, RUN, BARE)
        assert front.countries == ["CH"]
        assert "Warm CH" in front.to_string()

    def test_occluded_on_finds_none_and_warns(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        """No occluded rule yet: the setting only warns."""
        grid = lattice(1, 2)
        hours = run_hours(grid, dict.fromkeys(grid, 2.0), wind=NONE)
        on = FrontParameters(
            delta_c=1.6, smoothing=0, area_points=1, step_hours=6, occluded_enabled=True
        )
        fronts = find_fronts(grid, hours, RUN, on)
        assert all(front.kind != Kind.OCCLUDED for front in fronts)
        assert "no occluded rule" in caplog.text
