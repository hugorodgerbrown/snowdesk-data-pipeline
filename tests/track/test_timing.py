"""
tests/track/test_timing.py — Tests for track.timing (SNOW-751).

Every grain edge on a synthetic track built here: a pause at 119 s against
120 s, 29 m against 31 m, two pauses joined at 119 s apart and not at
121 s, a stop at 600 s against 599 s, a gap at 61 s against 60 s. Then the
two geometry helpers that keep time out of everything that predates it.
Last, the indexed scan matches a naive scan of the definition on seeded
random tracks, and a degenerate cluster of 20,000 fixes costs a bounded
number of distance measurements rather than one per pair.
"""

from __future__ import annotations

import math
import random
from typing import Any

import pytest

from track.geo import EARTH_RADIUS_M, haversine_m
from track.timing import (
    STOP_MIN_S,
    _joined,
    detect_pauses,
    same_geometry,
    stops,
    strip_time,
)

# Metres per degree of latitude on the sphere ``haversine_m`` measures on,
# so a fix placed ``n`` metres north is ``n`` metres away by that measure.
_M_PER_DEG = EARTH_RADIUS_M * math.pi / 180


def _fix(north_m: float, t: int) -> list[Any]:
    """Return a ``[lon, lat, ele, t]`` fix ``north_m`` metres north of the origin."""
    return [7.0, 46.0 + north_m / _M_PER_DEG, 1000.0, t]


def _pause_spans(points: list[list[Any]]) -> list[list[int]]:
    """Return the detected pauses as ``[t_from, t_to]`` pairs."""
    return [pause[:2] for pause in detect_pauses(points)["pauses"]]


class TestPauseLength:
    """A pause lasts at least 120 s."""

    def test_a_pause_of_120_s_counts(self) -> None:
        """Exactly the grain is a pause."""
        points = [_fix(0, 0), _fix(0, 60), _fix(0, 120), _fix(100, 130)]
        assert _pause_spans(points) == [[0, 120]]

    def test_a_pause_of_119_s_does_not(self) -> None:
        """One second short is catching breath."""
        points = [_fix(0, 0), _fix(0, 60), _fix(0, 119), _fix(100, 129)]
        assert _pause_spans(points) == []


class TestPauseRadius:
    """A pause stays within 30 m of its first fix."""

    def test_29_m_from_the_first_fix_is_still_the_pause(self) -> None:
        """Drift inside the radius does not end the run."""
        points = [_fix(0, 0), _fix(29, 60), _fix(29, 120), _fix(200, 130)]
        assert _pause_spans(points) == [[0, 120]]

    def test_31_m_from_the_first_fix_ends_it(self) -> None:
        """Drift outside the radius breaks the run short of the grain."""
        points = [_fix(0, 0), _fix(31, 60), _fix(31, 120), _fix(200, 130)]
        assert _pause_spans(points) == []

    def test_the_pause_is_anchored_on_its_first_fix(self) -> None:
        """The record carries the first fix's position."""
        points = [_fix(0, 0), _fix(10, 60), _fix(10, 120), _fix(200, 130)]
        pause = detect_pauses(points)["pauses"][0]
        assert pause[2:] == points[0][:2]


def _two_pauses(separation_s: int) -> list[list[Any]]:
    """Return a track with two pauses ``separation_s`` apart, end to start."""
    second = 120 + separation_s
    return [
        _fix(0, 0),
        _fix(0, 60),
        _fix(0, 120),
        _fix(100, 125),
        _fix(200, second),
        _fix(200, second + 60),
        _fix(200, second + 120),
        _fix(400, second + 130),
    ]


class TestJoining:
    """Pauses under 120 s apart join into one."""

    def test_two_pauses_119_s_apart_join(self) -> None:
        """The joined pause runs from the first's start to the second's end."""
        assert _pause_spans(_two_pauses(119)) == [[0, 359]]

    def test_two_pauses_121_s_apart_stay_apart(self) -> None:
        """Two minutes of movement makes them two pauses."""
        assert _pause_spans(_two_pauses(121)) == [[0, 120], [241, 361]]

    def test_paused_s_sums_the_joined_pauses(self) -> None:
        """The total is the joined pauses' spans."""
        assert detect_pauses(_two_pauses(121))["paused_s"] == 240
        assert detect_pauses(_two_pauses(119))["paused_s"] == 359


class TestStops:
    """A stop is a pause of at least ``STOP_MIN_S``, classified on read."""

    _TIMING: dict[str, Any] = {
        "pauses": [[0, 600, 7.0, 46.0], [1000, 1599, 7.0, 46.0]],
    }

    def test_the_default_threshold_is_ten_minutes(self) -> None:
        """Hugo, 2026-11-20: a stop is ten minutes or more."""
        assert STOP_MIN_S == 600

    def test_a_600_s_pause_is_a_stop_and_599_s_is_not(self) -> None:
        """The threshold is inclusive."""
        assert stops(self._TIMING) == [[0, 600, 7.0, 46.0]]

    def test_the_threshold_is_an_argument(self) -> None:
        """A different threshold needs no new record."""
        assert len(stops(self._TIMING, min_s=300)) == 2
        assert stops(self._TIMING, min_s=601) == []

    def test_an_untimed_route_has_no_stops(self) -> None:
        """A null record answers an empty list."""
        assert stops(None) == []


class TestGaps:
    """A gap is two consecutive fixes more than 60 s apart."""

    def test_61_s_is_a_gap(self) -> None:
        """One second over the grain."""
        points = [_fix(0, 0), _fix(100, 61)]
        assert detect_pauses(points)["gaps"] == [[0, 61]]

    def test_60_s_is_not(self) -> None:
        """Exactly the grain is not."""
        points = [_fix(0, 0), _fix(100, 60)]
        assert detect_pauses(points)["gaps"] == []

    def test_a_pause_may_span_a_gap(self) -> None:
        """A device that drops its fix while standing still still paused."""
        points = [_fix(0, 0), _fix(0, 90), _fix(0, 200), _fix(100, 210)]
        record = detect_pauses(points)
        assert [pause[:2] for pause in record["pauses"]] == [[0, 200]]
        assert record["gaps"] == [[0, 90], [90, 200]]


class TestRecordShape:
    """The record names its version and its grain."""

    def test_the_record_carries_its_grain(self) -> None:
        """A row recorded at an older grain can be told apart."""
        record = detect_pauses([_fix(0, 0), _fix(100, 10)])
        assert record == {
            "v": 1,
            "grain": {"radius_m": 30, "pause_s": 120, "join_s": 120, "gap_s": 60},
            "paused_s": 0,
            "pauses": [],
            "gaps": [],
        }


class TestStripTime:
    """``strip_time`` answers three ordinates whatever it is given."""

    def test_four_ordinates_lose_t(self) -> None:
        """The offset is dropped."""
        assert strip_time([[7.0, 46.0, 1000.0, 30]]) == [[7.0, 46.0, 1000.0]]

    def test_three_ordinates_are_unchanged(self) -> None:
        """An untimed track comes back equal, as a new list."""
        points: list[list[Any]] = [[7.0, 46.0, None]]
        stripped = strip_time(points)
        assert stripped == points
        assert stripped[0] is not points[0]


class TestSameGeometry:
    """``same_geometry`` compares positions and heights, never time."""

    def test_a_timed_route_matches_its_untimed_twin(self) -> None:
        """The trip's snapshot is the same track."""
        timed = [[7.0, 46.0, 1000.0, 0], [7.1, 46.1, 1100.0, 60]]
        untimed = [[7.0, 46.0, 1000.0], [7.1, 46.1, 1100.0]]
        assert same_geometry(timed, untimed)

    def test_a_moved_point_does_not_match(self) -> None:
        """A different line is a different track."""
        timed = [[7.0, 46.0, 1000.0, 0], [7.1, 46.1, 1100.0, 60]]
        moved = [[7.0, 46.0, 1000.0], [7.1, 46.2, 1100.0]]
        assert not same_geometry(timed, moved)


def _reference_pauses(points: list[list[Any]]) -> list[list[Any]]:
    """The pause definition, scanned naively: quadratic, but plainly right."""
    pauses: list[list[Any]] = []
    index = 0
    while index < len(points):
        anchor = points[index]
        end = index
        while end + 1 < len(points) and (
            haversine_m(anchor[1], anchor[0], points[end + 1][1], points[end + 1][0])
            <= 30.0
        ):
            end += 1
        if points[end][3] - anchor[3] >= 120:
            pauses.append([anchor[3], points[end][3], anchor[0], anchor[1]])
            index = end + 1
        else:
            index += 1
    return pauses


def _random_track(seed: int, count: int) -> list[list[Any]]:
    """Return a seeded track mixing moves, dawdles, jitter and repeats."""
    rng = random.Random(seed)  # noqa: S311 — test data, not security
    points: list[list[Any]] = []
    north, east, t = 0.0, 0.0, 0
    for _ in range(count):
        roll = rng.random()
        if roll < 0.3:
            north += rng.uniform(5, 60)
        elif roll < 0.8:
            north += rng.uniform(-8, 8)
            east += rng.uniform(-8, 8)
        t += rng.choice([0, 0, 1, 1, 2, 5, 15, 40, 70])
        lat = 46.0 + north / _M_PER_DEG
        lon = 7.0 + east / (_M_PER_DEG * math.cos(math.radians(lat)))
        points.append([lon, lat, 1000.0, t])
    return points


class TestTheIndexIsExact:
    """The indexed scan answers what the naive definition answers."""

    @pytest.mark.parametrize("seed", range(40))
    def test_random_tracks_match_the_reference(self, seed: int) -> None:
        """Seeded tracks of every texture, pause for pause."""
        points = _random_track(seed, 600)
        assert detect_pauses(points)["pauses"] == _joined(_reference_pauses(points))

    @pytest.mark.parametrize("lat", [0.0, 10.0])
    def test_a_box_across_the_antimeridian_is_measured(self, lat: float) -> None:
        """A box holding -179.99999° and -179.9° is not inside a disk at 179.99999°.

        The raw longitude offset to the near fix is almost 2π, whose sine
        is tiny, so an unwrapped bound would wave the far fix (11 km off)
        through. Every fix after the anchor's own few alternates the two.
        """
        here = [[179.99999, lat, 0.0, 10 * step] for step in range(6)]
        there = [
            [-179.99999 if step % 2 == 0 else -179.9, lat, 0.0, 60 + 30 * step]
            for step in range(26)
        ]
        points = here + there
        assert detect_pauses(points)["pauses"] == _joined(_reference_pauses(points))


def _counting(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Count ``haversine_m`` calls made by ``track.timing``."""
    calls = [0]

    def counted(*args: float) -> float:
        calls[0] += 1
        return haversine_m(*args)

    monkeypatch.setattr("track.timing.haversine_m", counted)
    return calls


class TestADegenerateFileIsCheap:
    """A cluster of fixes costs about one measurement each, not one per pair."""

    _COUNT = 20_000

    def test_identical_fixes_at_one_time(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Twenty thousand copies of one fix, then a walk away."""
        calls = _counting(monkeypatch)
        points = [_fix(0, 0) for _ in range(self._COUNT)] + [
            _fix(100, 500),
            _fix(200, 510),
        ]
        assert detect_pauses(points)["pauses"] == []
        assert calls[0] < 1_000

    def test_jittered_fixes_within_119_s(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """A cluster of distinct fixes all inside two minutes, then a walk."""
        calls = _counting(monkeypatch)
        points = [
            _fix((index % 7) * 0.1, index * 119 // self._COUNT)
            for index in range(self._COUNT)
        ] + [_fix(100, 500), _fix(200, 510)]
        assert detect_pauses(points)["pauses"] == []
        assert calls[0] < 20 * self._COUNT

    def test_a_long_jittered_cluster_is_one_pause(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The same cluster over five minutes is found, cheaply."""
        calls = _counting(monkeypatch)
        points = [
            _fix((index % 7) * 0.1, index * 300 // self._COUNT)
            for index in range(self._COUNT)
        ] + [_fix(100, 500)]
        assert _pause_spans(points) == [[0, 299]]
        assert calls[0] < 20 * self._COUNT
