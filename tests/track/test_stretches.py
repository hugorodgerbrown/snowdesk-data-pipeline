"""
tests/track/test_stretches.py — a kept line's stretches (SNOW-1732).

``clean_breaks`` trusts only breaks that leave every stretch a line, and
the helpers split and re-index by them.
"""

from __future__ import annotations

from typing import Any

import pytest

from track.stretches import clean_breaks, crosses, offsets, split, stretch_bounds


class TestCleanBreaks:
    """What a stored ``breaks`` value is read as."""

    @pytest.mark.parametrize("value", [None, [], "3", 3, {"a": 1}])
    def test_no_list_is_no_gap(self, value: Any) -> None:
        """Anything but a list of indices is a line with no gap."""
        assert clean_breaks(value, 10) == []

    def test_sorted_and_unique(self) -> None:
        """Out of order and repeated breaks are read once, in order."""
        assert clean_breaks([6, 3, 3], 10) == [3, 6]

    @pytest.mark.parametrize(
        ("breaks", "expected"),
        [([1], []), ([9], []), ([0], []), ([10], []), ([3, 4], [3]), ([True], [])],
    )
    def test_a_break_leaving_a_point_alone_is_dropped(
        self, breaks: list[Any], expected: list[int]
    ) -> None:
        """Every stretch keeps two points; a bool is not an index."""
        assert clean_breaks(breaks, 10) == expected

    def test_a_line_too_short_for_two_stretches_has_none(self) -> None:
        """Three points cannot hold two lines."""
        assert clean_breaks([2], 3) == []


def test_bounds_and_split() -> None:
    """Stretches are ``[start, end)``; one stretch with no break."""
    assert stretch_bounds(6, [2, 4]) == [(0, 2), (2, 4), (4, 6)]
    assert stretch_bounds(6, None) == [(0, 6)]
    assert split([1, 2, 3, 4], [2]) == [[1, 2], [3, 4]]


def test_offsets_and_crosses() -> None:
    """Offsets start at 0; only the first point after a gap crosses it."""
    assert offsets([3, 4, 2]) == [0, 3, 7]
    assert crosses(5, [5])
    assert not crosses(4, [5])
    assert not crosses(5, None)
