"""
apps/public/season_calendar.py — Build a region's season ribbon for the map.

The ribbon is a flat chronological strip of one cell per day, from the
region's first rated day (``RegionDayRating``) through today, coloured by the
day's highest rating. It docks beside the map's season scrubber. The span
follows the data, not a fixed 1 November – 30 April season (SNOW-1431,
docs/decisions/date-windows-follow-the-data.md).

SNOW-1772 removed the month-shaped season calendar this module also built
(the bulletin page's Calendar sheet, its Help topic and its library entry);
only the ribbon remains.
"""

from __future__ import annotations

import dataclasses
import datetime
import logging
from typing import TYPE_CHECKING

from apps.bulletins.models import RegionDayRating

if TYPE_CHECKING:
    from apps.regions.models import MicroRegion

logger = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True)
class RibbonDay:
    """
    A single day entry in the season ribbon strip.

    The ribbon is a flat chronological list of coloured cells — one per day
    from the region's first rated day through today — docked beside the map
    scrubber.
    Cells are coloured by ``max_rating_key`` so the strip gives an at-a-glance
    view of how danger peaked each day for the selected region.

    ``has_bulletin=True`` means a ``RegionDayRating`` row exists and the cell
    is interactive (clicking drives the scrubber). ``False`` cells still appear
    in the strip as inert placeholders (``no_rating`` colour).
    """

    date: datetime.date
    max_rating_key: str
    has_bulletin: bool


@dataclasses.dataclass(frozen=True)
class SeasonRibbon:
    """
    Output of :func:`build_season_ribbon`.

    ``days`` is a flat chronological list of :class:`RibbonDay` objects, one
    per calendar day from the region's first rated day through today.

    """

    days: list[RibbonDay]

    def __bool__(self) -> bool:
        """Return ``False`` when the ribbon is empty (no rated day yet)."""
        return bool(self.days)


def build_season_ribbon(
    region: "MicroRegion",
    today: datetime.date,
) -> SeasonRibbon:
    """
    Build the flat chronological season ribbon for ``region``.

    A flat list of one :class:`RibbonDay` per calendar day from the region's first
    rated day through ``today`` (inclusive), ordered oldest-first. Days after
    ``today`` are excluded — the ribbon is a retrospective view.

    A region with no rated day on or before ``today`` gets a one-day ribbon
    of today alone. The map's ``#season-ribbon`` header, and the region chip
    and pin roundel inside it, render only when the ribbon is truthy, so it
    must never come back empty.

    One query: the region's rows up to ``today``, from which the first rated
    day (``RegionDayRatingQuerySet.rated``'s test) is found in Python.

    Args:
        region: The region whose ratings to render (e.g. CH-4115).
        today: Current date — the last day included in the ribbon.

    Returns:
        A :class:`SeasonRibbon` ready to render, holding at least ``today``.

    """
    rows = RegionDayRating.objects.filter(region=region, date__lte=today)
    by_date: dict[datetime.date, RegionDayRating] = {r.date: r for r in rows}
    rated = [
        day
        for day, rdr in by_date.items()
        if rdr.source_bulletin_id is not None
        and rdr.max_rating != RegionDayRating.Rating.NO_RATING
    ]
    start = min(rated, default=today)

    days: list[RibbonDay] = []
    cursor = start
    while cursor <= today:
        rdr = by_date.get(cursor)
        max_key: str
        if rdr is None:
            max_key = RegionDayRating.Rating.NO_RATING
            has_bulletin = False
        else:
            max_key = rdr.max_rating
            has_bulletin = (
                rdr.source_bulletin_id is not None
                and max_key != RegionDayRating.Rating.NO_RATING
            )
        days.append(
            RibbonDay(date=cursor, max_rating_key=max_key, has_bulletin=has_bulletin)
        )
        cursor += datetime.timedelta(days=1)

    return SeasonRibbon(days=days)
