"""
scripts/front_study/passages.py — Detections turned into distinct passages (SNOW-1675).

A rule set fires at many points and steps as one front crosses. Here its
detections become passages, the unit the chart reference is listed in.
The same rules apply to both methods, per kind:

* **Merging.** Two detections of one method and kind no more than
  ``MERGE_HOURS`` (12) apart join one passage when they share a point or
  any two of their members are neighbours (within ``NEIGHBOUR_KM``). Joins
  chain; a gap of more than 12 hours starts a new passage.
* **Event time.** The step whose detections hold the most member points;
  a tie goes to the earliest.
* **Side.** Every climate band holding at least ``SIDE_SHARE`` (25%) of
  the placing members at the event step: the leading edge for the 850 hPa
  method, every member for the freezing-level rules. Points with no band
  are left out of the share. There is no country split, so an area across
  a border is one passage.
* **Matching a side.** The Inner Alps count as either side; a reference
  marked ``both`` is found when the passage is on either side.

Pure: no Django.
"""

from __future__ import annotations

import datetime
import logging
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from apps.weather.services.climate_bands import BANDS, INNER, NORTH, SOUTH
from apps.weather.services.grid_areas import Adjacency
from scripts.front_study.rules import Detection

logger = logging.getLogger(__name__)

# The sides a reference passage can be on.
BOTH = "both"
SIDES: tuple[str, ...] = (NORTH, SOUTH, BOTH)


@dataclass(frozen=True)
class Passage:
    """One detected front passage: merged detections of one method and kind."""

    id: int
    method: str
    kind: str
    time: datetime.datetime
    bands: frozenset[str]
    detections: tuple[Detection, ...]


def _touching(a: Detection, b: Detection, adjacency: Adjacency) -> bool:
    """Return whether two detections share a point or have neighbouring members."""
    if a.members & b.members:
        return True
    small, large = sorted((a.members, b.members), key=len)
    return any(adjacency.get(pk, frozenset()) & large for pk in small)


def _groups(
    detections: Sequence[Detection], adjacency: Adjacency, merge_hours: float
) -> list[list[Detection]]:
    """Return the detections of one method and kind merged into groups."""
    ordered = sorted(detections, key=lambda d: (d.time, min(d.members)))
    parent = list(range(len(ordered)))

    def root(index: int) -> int:
        """Return the group a detection belongs to."""
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    window = datetime.timedelta(hours=merge_hours)
    for i, first in enumerate(ordered):
        for j in range(i + 1, len(ordered)):
            second = ordered[j]
            if second.time - first.time > window:
                break
            if _touching(first, second, adjacency):
                parent[root(j)] = root(i)
    grouped: dict[int, list[Detection]] = defaultdict(list)
    for index, detection in enumerate(ordered):
        grouped[root(index)].append(detection)
    return list(grouped.values())


def event_time(detections: Sequence[Detection]) -> datetime.datetime:
    """Return the step whose detections hold the most member points, earliest on a tie.

    Args:
        detections: One passage's detections.

    Returns:
        The event step.

    """
    counts: dict[datetime.datetime, int] = defaultdict(int)
    for detection in detections:
        counts[detection.time] += len(detection.members)
    return min(counts, key=lambda at: (-counts[at], at))


def passage_bands(
    detections: Sequence[Detection],
    at: datetime.datetime,
    bands: Mapping[int, str],
    share: float,
) -> frozenset[str]:
    """Return every band holding at least ``share`` of the placing members at ``at``.

    Args:
        detections: One passage's detections.
        at: Its event step.
        bands: ``{point: climate band}``; a point with no band is left out.
        share: The least share, 0 to 1.

    Returns:
        The passage's bands.

    """
    placing: set[int] = set()
    for detection in detections:
        if detection.time == at:
            placing |= detection.edge
    counts: dict[str, int] = defaultdict(int)
    for pk in placing:
        band = bands.get(pk, "")
        if band in BANDS:
            counts[band] += 1
    total = sum(counts.values())
    if total == 0:
        return frozenset()
    return frozenset(band for band, count in counts.items() if count >= share * total)


def side_accepts(reference_side: str, bands: frozenset[str]) -> bool:
    """Return whether a passage on ``bands`` can match a reference's side.

    Args:
        reference_side: ``north``, ``south`` or ``both``.
        bands: The passage's climate bands.

    Returns:
        True when the sides agree: the Inner Alps count as either side,
        and ``both`` is found on either side.

    """
    sides = {SOUTH if band == SOUTH else NORTH for band in bands if band != INNER}
    if INNER in bands:
        sides |= {NORTH, SOUTH}
    if reference_side == BOTH:
        return bool(sides)
    return reference_side in sides


def build_passages(
    detections: Sequence[Detection],
    adjacency: Adjacency,
    bands: Mapping[int, str],
    params: Mapping[str, Any],
    first_id: int = 1,
) -> list[Passage]:
    """Return the passages the detections make, per method and kind.

    Args:
        detections: Every detection, of any method and kind.
        adjacency: Every point's neighbours.
        bands: ``{point: climate band}``.
        params: The study's figures (``MERGE_HOURS``, ``SIDE_SHARE``).
        first_id: The id the first passage takes.

    Returns:
        The passages by method, kind, then event time, numbered from
        ``first_id``.

    """
    by_kind: dict[tuple[str, str], list[Detection]] = defaultdict(list)
    for detection in detections:
        by_kind[(detection.method, detection.kind)].append(detection)
    drafts: list[tuple[str, str, datetime.datetime, int, list[Detection]]] = []
    for (method, kind), items in by_kind.items():
        for group in _groups(items, adjacency, params["MERGE_HOURS"]):
            at = event_time(group)
            anchor = min(min(d.members) for d in group)
            drafts.append((method, kind, at, anchor, group))
    drafts.sort(key=lambda draft: draft[:4])
    passages = [
        Passage(
            id=first_id + index,
            method=method,
            kind=kind,
            time=at,
            bands=passage_bands(group, at, bands, params["SIDE_SHARE"]),
            detections=tuple(group),
        )
        for index, (method, kind, at, _anchor, group) in enumerate(drafts)
    ]
    logger.debug(
        "build_passages: %d detections, %d passages", len(detections), len(passages)
    )
    return passages
