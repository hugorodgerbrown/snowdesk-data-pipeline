"""
track/stretches.py — a kept line with gaps, read one stretch at a time (SNOW-1732).

An owner can keep several windows of one recording: the runs of a day
without the lift queues between them. The line is still ONE ``points``
array, and ``breaks`` beside it says where each gap falls: the index of
the first kept point after each gap, ascending. ``[]`` is a line with no
gap, which is every line before SNOW-1732 and every line still.

A gap is not ground. It has no length, no climb, no time, no slope
segment and no drawn line, so nothing pairs the last point of one
stretch with the first point of the next: every reader that walks the
line walks it stretch by stretch and concatenates
(``docs/decisions/a-kept-line-can-have-gaps.md``).

This module is the bottom of that: the bookkeeping every other ``track``
module shares, importing nothing of the package, so any of them can use
it without a cycle.

* ``clean_breaks`` — the breaks a reader trusts: sorted, unique, inside
  the line, and leaving every stretch at least two points.
* ``stretch_bounds`` / ``split`` — the stretches as ``[start, end)``
  index pairs, or as the slices themselves.
* ``offsets`` — where each stretch starts in a concatenation, from the
  lengths of the parts before it.
* ``crosses`` — whether a pair of consecutive indices straddles a break.

Pure: no Django, no ``apps.*`` (``tests/track/test_boundary.py``).
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

#: The fewest points a stretch holds: one point draws nothing.
MIN_STRETCH_POINTS = 2


def clean_breaks(breaks: Any, count: int) -> list[int]:
    """Return the breaks a reader can trust for a line of ``count`` points.

    A stored value is read defensively: anything that is not a list of
    whole numbers strictly inside the line is dropped, the rest sorted and
    de-duplicated, and a break that would leave a stretch of fewer than
    ``MIN_STRETCH_POINTS`` points is dropped too. ``None`` and ``[]`` are
    a line with no gap.

    Args:
        breaks: A ``breaks`` value as stored, or None.
        count: How many points the line holds.

    Returns:
        Ascending indices, each the first point of a stretch after a gap.

    """
    if not isinstance(breaks, list | tuple) or count < 2 * MIN_STRETCH_POINTS:
        return []
    candidates = sorted(
        {
            int(index)
            for index in breaks
            if isinstance(index, int) and not isinstance(index, bool)
        }
    )
    kept: list[int] = []
    previous = 0
    for index in candidates:
        if index - previous < MIN_STRETCH_POINTS:
            continue
        if count - index < MIN_STRETCH_POINTS:
            break
        kept.append(index)
        previous = index
    if len(kept) != len(candidates):
        logger.debug("stretches: %d break(s) dropped", len(candidates) - len(kept))
    return kept


def stretch_bounds(count: int, breaks: Sequence[int] | None) -> list[tuple[int, int]]:
    """Return each stretch of a line as a ``[start, end)`` index pair.

    Args:
        count: How many points the line holds.
        breaks: Its breaks, already clean (``clean_breaks``), or None.

    Returns:
        One pair per stretch, in order; a single ``(0, count)`` for a line
        with no break.

    """
    edges = [0, *(breaks or []), count]
    return [(edges[index], edges[index + 1]) for index in range(len(edges) - 1)]


def split(items: Sequence[_T], breaks: Sequence[int] | None) -> list[list[_T]]:
    """Return a line's points (or anything indexed like them) per stretch.

    Args:
        items: The line, or a list parallel to it.
        breaks: Its breaks, already clean, or None.

    Returns:
        One list per stretch, in order.

    """
    return [list(items[start:end]) for start, end in stretch_bounds(len(items), breaks)]


def offsets(lengths: Sequence[int]) -> list[int]:
    """Return where each part starts once the parts are concatenated.

    Args:
        lengths: Each part's length, in order.

    Returns:
        One start per part; the first is 0.

    """
    starts: list[int] = []
    total = 0
    for length in lengths:
        starts.append(total)
        total += length
    return starts


def crosses(index: int, breaks: Sequence[int] | None) -> bool:
    """Return whether the pair ``index - 1 → index`` straddles a gap.

    Args:
        index: The second point of a pair of consecutive points.
        breaks: The line's breaks, or None.

    Returns:
        True when ``index`` is the first point after a gap.

    """
    return bool(breaks) and index in breaks  # type: ignore[operator]
