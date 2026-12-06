"""
apps/social/rotation.py — Which resort the social briefing posts each day.

``ROTATION`` is the resorts the briefing cycles through, by slug. Each day
starts at a different place in it, the day's ordinal modulo its length, and
walks on (wrapping) past any resort whose region has no bulletin that day.
The criterion is a ``RegionDayRating`` for the region and day with a
``source_bulletin``: the row ingest writes for a day a bulletin covered.

The rotation starts as Verbier alone; Chamonix and then St Anton are added
later (SNOW-1631). Adding one is a slug here and its cover photograph under
``static/social/briefing/``.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterator, Sequence

from apps.bulletins.models import RegionDayRating
from apps.regions.models import Resort

logger = logging.getLogger(__name__)

# The resorts the briefing cycles through, by slug.
ROTATION: tuple[str, ...] = ("verbier",)


def rotation_order(
    day: datetime.date, rotation: Sequence[str] | None = None
) -> list[str]:
    """Return the rotation's slugs in the order ``day`` tries them.

    Args:
        day: The day of the post.
        rotation: The slugs; ``ROTATION`` when None.

    Returns:
        The slugs, starting at ``day.toordinal() % len(rotation)`` and
        wrapping round; empty for an empty rotation.

    """
    slugs = list(ROTATION if rotation is None else rotation)
    if not slugs:
        return []
    start = day.toordinal() % len(slugs)
    return slugs[start:] + slugs[:start]


def candidates(
    day: datetime.date, rotation: Sequence[str] | None = None
) -> Iterator[Resort]:
    """Yield the resorts that could post on ``day``, in rotation order.

    A resort qualifies when its region has a ``RegionDayRating`` for the day
    with a ``source_bulletin``. A slug with no resort is logged and passed.

    Args:
        day: The day of the post.
        rotation: The slugs; ``ROTATION`` when None.

    Yields:
        Each qualifying resort, with its region and pin loaded.

    """
    order = rotation_order(day, rotation)
    resorts = {
        resort.slug: resort
        for resort in Resort.objects.select_related("region", "location").filter(
            slug__in=order
        )
    }
    covered = set(
        RegionDayRating.objects.filter(
            region_id__in={resort.region_id for resort in resorts.values()},
            date=day,
            source_bulletin__isnull=False,
        ).values_list("region_id", flat=True)
    )
    for slug in order:
        resort = resorts.get(slug)
        if resort is None:
            logger.warning("social rotation: no resort with slug %r", slug)
            continue
        if resort.region_id not in covered:
            logger.info(
                "social rotation: %s has no bulletin on %s; trying the next",
                slug,
                day,
            )
            continue
        yield resort


def pick_resort(
    day: datetime.date, rotation: Sequence[str] | None = None
) -> Resort | None:
    """Return the resort the rotation picks for ``day``, or None.

    Args:
        day: The day of the post.
        rotation: The slugs; ``ROTATION`` when None.

    Returns:
        The first qualifying resort, or None when none qualifies.

    """
    return next(candidates(day, rotation), None)
