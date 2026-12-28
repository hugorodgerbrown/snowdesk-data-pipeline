"""
tests/public/test_season_calendar.py — Tests for build_season_ribbon.

The map's season ribbon: one cell per day from the region's first rated day
(SNOW-1431) through today, never empty. SNOW-1772 removed the month-shaped
season calendar and its tests along with it.
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from apps.bulletins.models import RegionDayRating
from apps.public.season_calendar import build_season_ribbon
from apps.regions.models import MicroRegion
from tests.factories import (
    BulletinFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
)


def _rated(
    region: MicroRegion, day: datetime.date, rating: str = "low", **extra: Any
) -> RegionDayRating:
    """Create a rated row (SNOW-1431): a bulletin behind it and ``rating``."""
    return RegionDayRatingFactory.create(
        region=region,
        date=day,
        min_rating=extra.pop("min_rating", rating),
        max_rating=rating,
        source_bulletin=BulletinFactory.create(),
        **extra,
    )


@pytest.mark.django_db
class TestBuildSeasonRibbon:
    """Tests for the build_season_ribbon helper (SNOW-314)."""

    def test_today_alone_when_the_region_has_no_rated_day(self) -> None:
        """A region with no rated row gets a truthy one-day ribbon of today.

        The map's ribbon header, region chip and pin roundel render only
        when the ribbon is truthy, so it must never come back empty.
        """
        region = MicroRegionFactory.create(region_id="CH-4115")
        today = datetime.date(2026, 1, 3)
        ribbon = build_season_ribbon(region, today=today)
        assert ribbon
        assert [d.date for d in ribbon.days] == [today]
        assert ribbon.days[0].has_bulletin is False

    def test_today_alone_before_the_first_rated_day(self) -> None:
        """A first rated day after today still leaves today alone on the ribbon."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        _rated(region, datetime.date(2026, 1, 5))
        today = datetime.date(2026, 1, 3)  # before the Jan 5 bulletin
        ribbon = build_season_ribbon(region, today=today)
        assert [d.date for d in ribbon.days] == [today]

    def test_days_ordered_oldest_first(self) -> None:
        """Ribbon days run chronologically from the first rated day through today."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        _rated(region, datetime.date(2025, 11, 3))
        today = datetime.date(2025, 11, 7)
        ribbon = build_season_ribbon(region, today=today)
        assert ribbon
        dates = [d.date for d in ribbon.days]
        assert dates == sorted(dates)
        assert dates[0] == datetime.date(2025, 11, 3)
        assert dates[-1] == today

    def test_today_included_tomorrow_excluded(self) -> None:
        """Ribbon runs through today inclusive; tomorrow is not in the strip."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        _rated(region, datetime.date(2025, 11, 3))
        today = datetime.date(2025, 11, 5)
        ribbon = build_season_ribbon(region, today=today)
        dates = {d.date for d in ribbon.days}
        assert today in dates
        assert today + datetime.timedelta(days=1) not in dates

    def test_missing_row_renders_as_no_rating(self) -> None:
        """Days without a RegionDayRating row appear as no_rating, has_bulletin=False."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        _rated(region, datetime.date(2025, 11, 3))
        today = datetime.date(2025, 11, 5)
        ribbon = build_season_ribbon(region, today=today)
        assert len(ribbon.days) == 3
        for day in ribbon.days[1:]:
            assert day.has_bulletin is False
            assert day.max_rating_key == RegionDayRating.Rating.NO_RATING

    def test_row_with_source_bulletin_is_interactive(self) -> None:
        """A day with a source_bulletin row has has_bulletin=True and the correct key."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        _rated(region, datetime.date(2025, 11, 3))
        today = datetime.date(2025, 11, 5)
        bulletin = BulletinFactory.create()
        target = datetime.date(2025, 11, 4)
        RegionDayRatingFactory.create(
            region=region,
            date=target,
            max_rating=RegionDayRating.Rating.HIGH,
            source_bulletin=bulletin,
        )
        ribbon = build_season_ribbon(region, today=today)
        day = next(d for d in ribbon.days if d.date == target)
        assert day.has_bulletin is True
        assert day.max_rating_key == RegionDayRating.Rating.HIGH

    def test_row_without_source_bulletin_is_inert(self) -> None:
        """A day with a RegionDayRating row but no source_bulletin has has_bulletin=False."""
        region = MicroRegionFactory.create(region_id="CH-4115")
        _rated(region, datetime.date(2025, 11, 3))
        today = datetime.date(2025, 11, 5)
        target = datetime.date(2025, 11, 4)
        RegionDayRatingFactory.create(
            region=region,
            date=target,
            max_rating=RegionDayRating.Rating.CONSIDERABLE,
            source_bulletin=None,
        )
        ribbon = build_season_ribbon(region, today=today)
        day = next(d for d in ribbon.days if d.date == target)
        assert day.has_bulletin is False

    def test_cross_region_isolation(self) -> None:
        """Ratings from a different region do not contaminate the focal region's ribbon."""
        region_a = MicroRegionFactory.create(region_id="CH-4115")
        region_b = MicroRegionFactory.create(region_id="CH-9999")
        today = datetime.date(2025, 11, 5)
        bulletin = BulletinFactory.create()
        RegionDayRatingFactory.create(
            region=region_b,
            date=datetime.date(2025, 11, 4),
            max_rating=RegionDayRating.Rating.HIGH,
            source_bulletin=bulletin,
        )
        _rated(region_a, datetime.date(2025, 11, 3))
        ribbon = build_season_ribbon(region_a, today=today)
        day = next(d for d in ribbon.days if d.date == datetime.date(2025, 11, 4))
        assert day.has_bulletin is False
        assert day.max_rating_key == RegionDayRating.Rating.NO_RATING
