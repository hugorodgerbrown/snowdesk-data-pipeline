"""
apps/ingest/api/tendencies.py — The v2 ``tendencies`` feed (SNOW-999).

One item per ``SourceTendency``: SLF's tendency bulletin for a region, read
into the level it expects (a rating key and its subdivision, in
``SourceDayRating``'s vocabulary) and the hazard text. The CAAML never
leaves the service, as for bulletins: an item carries what a client shows
and the ``content_hash`` it compares to decide an item is unchanged.
``target_date`` is the day the tendency forecasts, and the day ``?from=`` /
``?to=`` window by.
"""

from __future__ import annotations

from typing import Any

from django.db.models import QuerySet

from apps.ingest.api.paging import Feed
from apps.ingest.api.reference import REFERENCE_FEED_VERSION
from apps.ingest.models import SourceTendency


def serialise_source_tendency(row: SourceTendency) -> dict[str, Any]:
    """Return one tendency.

    Args:
        row: A ``SourceTendency``.

    Returns:
        The wire item: the row's columns but its CAAML, and ``updated_at``.

    """
    return {
        "bulletin_id": row.bulletin_id,
        "content_hash": row.content_hash,
        "issued_at": row.issued_at.isoformat(),
        "valid_from": row.valid_from.isoformat(),
        "target_date": row.target_date.isoformat(),
        "region_codes": list(row.region_codes),
        "rating": row.rating,
        "subdivision": row.subdivision,
        "hazard_text": row.hazard_text,
        "updated_at": row.updated_at.isoformat(),
    }


def _source_tendencies() -> QuerySet[SourceTendency]:
    """Return every tendency the service holds, without its CAAML."""
    return SourceTendency.objects.defer("caaml")


TENDENCIES_FEED = Feed(
    "tendencies",
    _source_tendencies,
    serialise_source_tendency,
    version=REFERENCE_FEED_VERSION,
    day_field="target_date",
)
