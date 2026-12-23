"""
tests/ingest/api/test_tendencies_feed.py — The v2 tendencies feed (SNOW-999).

An item is a tendency's reading and identity, never its CAAML, served
under v2 and paged on the shared keyset.
"""

from __future__ import annotations

import datetime

import pytest

from apps.ingest.api.paging import page as feed_page
from apps.ingest.api.tendencies import TENDENCIES_FEED
from tests.factories import SourceTendencyFactory

pytestmark = pytest.mark.django_db


def test_an_item_is_the_stored_tendency_without_its_caaml() -> None:
    """The identity, the day, the level and the hazard text; no CAAML."""
    row = SourceTendencyFactory.create(
        bulletin_id="t-1",
        caaml={"bulletinID": "t-1", "secret": "not served"},
        content_hash="a" * 64,
    )
    body = feed_page(TENDENCIES_FEED, since=None, cursor=None, limit=10)
    assert (body["feed"], body["version"]) == ("tendencies", 2)
    (item,) = body["results"]
    assert item == {
        "bulletin_id": "t-1",
        "content_hash": "a" * 64,
        "issued_at": "2026-12-23T16:00:00+00:00",
        "valid_from": "2026-12-24T16:00:00+00:00",
        "target_date": "2026-12-25",
        "region_codes": ["CH-5122"],
        "rating": "considerable",
        "subdivision": "+",
        "hazard_text": "Die Gefahr von trockenen Lawinen steigt an.",
        "updated_at": row.updated_at.isoformat(),
    }
    assert "caaml" not in item


def test_the_keyset_pages_through_every_row() -> None:
    """Two pages of two and one, then no cursor."""
    rows = [SourceTendencyFactory.create() for _ in range(3)]
    first = feed_page(TENDENCIES_FEED, since=None, cursor=None, limit=2)
    assert len(first["results"]) == 2
    assert first["next_cursor"] is not None
    rest = feed_page(TENDENCIES_FEED, since=None, cursor=first["next_cursor"], limit=2)
    assert rest["next_cursor"] is None
    served = [item["bulletin_id"] for item in first["results"] + rest["results"]]
    assert sorted(served) == sorted(row.bulletin_id for row in rows)


def test_a_window_narrows_the_feed_by_target_day() -> None:
    """from/to are inclusive and filter on the day the tendency forecasts."""
    for day in (24, 25, 26):
        SourceTendencyFactory.create(target_date=datetime.date(2026, 12, day))
    body = feed_page(
        TENDENCIES_FEED,
        since=None,
        cursor=None,
        limit=10,
        day_from=datetime.date(2026, 12, 25),
        day_to=datetime.date(2026, 12, 25),
    )
    assert body["count"] == 1
    assert [item["target_date"] for item in body["results"]] == ["2026-12-25"]
