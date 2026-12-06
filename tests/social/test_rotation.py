"""
tests/social/test_rotation.py — Which resort the briefing posts (SNOW-1631).

Covers ``apps/social/rotation.py`` with a multi-resort rotation: the order a
day tries them and its wrap-around, passing a region with no bulletin (no
``RegionDayRating`` with a ``source_bulletin``), two unavailable in a row,
two resorts sharing a region, and no pick when none qualifies.
"""

from __future__ import annotations

import datetime

import pytest

from apps.regions.models import MicroRegion, Resort
from apps.social import rotation
from tests.factories import (
    BulletinFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    ResortFactory,
)

ROTATION = ("verbier", "chamonix", "st-anton")

# A day whose ordinal is a multiple of three, so it starts at the first slug.
DAY = datetime.date.fromordinal(739_956)


def cover(region: MicroRegion, day: datetime.date = DAY) -> None:
    """Give ``region`` a bulletin-backed day rating on ``day``."""
    RegionDayRatingFactory.create(
        region=region, date=day, source_bulletin=BulletinFactory.create()
    )


@pytest.fixture
def resorts(db: None) -> dict[str, Resort]:
    """Return the three rotation resorts, each in its own region."""
    return {
        "verbier": ResortFactory.create(name="Verbier"),
        "chamonix": ResortFactory.create(name="Chamonix"),
        "st-anton": ResortFactory.create(name="St Anton"),
    }


def test_the_default_rotation_starts_as_verbier_alone() -> None:
    """Chamonix and St Anton are added later."""
    assert rotation.ROTATION == ("verbier",)


class TestRotationOrder:
    """The order a day tries the slugs."""

    def test_the_day_ordinal_picks_the_start(self) -> None:
        """Day 0 mod 3 starts at the first slug; the next day at the second."""
        assert DAY.toordinal() % 3 == 0
        assert rotation.rotation_order(DAY, ROTATION) == list(ROTATION)
        assert rotation.rotation_order(DAY + datetime.timedelta(days=1), ROTATION) == [
            "chamonix",
            "st-anton",
            "verbier",
        ]

    def test_it_wraps_round(self) -> None:
        """Three days on, the rotation is back at the start."""
        later = DAY + datetime.timedelta(days=3)
        assert rotation.rotation_order(later, ROTATION) == list(ROTATION)
        third = rotation.rotation_order(DAY + datetime.timedelta(days=2), ROTATION)
        assert third == ["st-anton", "verbier", "chamonix"]

    def test_an_empty_rotation_has_no_order(self) -> None:
        """Nothing to try."""
        assert rotation.rotation_order(DAY, ()) == []

    def test_the_module_rotation_is_the_default(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """With no rotation passed, ROTATION is read at call time."""
        monkeypatch.setattr(rotation, "ROTATION", ROTATION)
        assert rotation.rotation_order(DAY) == list(ROTATION)


@pytest.mark.django_db
class TestPickResort:
    """The day's pick, passing resorts whose region has no bulletin."""

    def test_the_day_s_resort_when_covered(self, resorts: dict[str, Resort]) -> None:
        """Every region covered: the day's own slug."""
        for resort in resorts.values():
            cover(resort.region)
        assert rotation.pick_resort(DAY, ROTATION) == resorts["verbier"]
        next_day = DAY + datetime.timedelta(days=1)
        for resort in resorts.values():
            cover(resort.region, next_day)
        assert rotation.pick_resort(next_day, ROTATION) == resorts["chamonix"]

    def test_skips_a_region_with_no_bulletin(self, resorts: dict[str, Resort]) -> None:
        """Verbier's region has no bulletin: Chamonix goes instead."""
        cover(resorts["chamonix"].region)
        cover(resorts["st-anton"].region)
        assert rotation.pick_resort(DAY, ROTATION) == resorts["chamonix"]

    def test_a_rating_without_a_bulletin_does_not_count(
        self, resorts: dict[str, Resort]
    ) -> None:
        """A RegionDayRating with no source_bulletin is no bulletin."""
        RegionDayRatingFactory.create(
            region=resorts["verbier"].region, date=DAY, source_bulletin=None
        )
        cover(resorts["chamonix"].region)
        assert rotation.pick_resort(DAY, ROTATION) == resorts["chamonix"]

    def test_a_bulletin_on_another_day_does_not_count(
        self, resorts: dict[str, Resort]
    ) -> None:
        """Yesterday's bulletin is not today's."""
        cover(resorts["verbier"].region, DAY - datetime.timedelta(days=1))
        cover(resorts["st-anton"].region)
        assert rotation.pick_resort(DAY, ROTATION) == resorts["st-anton"]

    def test_two_unavailable_in_a_row(self, resorts: dict[str, Resort]) -> None:
        """Verbier and Chamonix both uncovered: St Anton goes."""
        cover(resorts["st-anton"].region)
        assert rotation.pick_resort(DAY, ROTATION) == resorts["st-anton"]

    def test_the_walk_wraps_past_the_end(self, resorts: dict[str, Resort]) -> None:
        """Starting at St Anton, uncovered, the walk wraps to Verbier."""
        day = DAY + datetime.timedelta(days=2)
        cover(resorts["verbier"].region, day)
        assert rotation.pick_resort(day, ROTATION) == resorts["verbier"]

    def test_two_resorts_sharing_a_region(self, db: None) -> None:
        """Two resorts in one region rise and fall together."""
        shared = MicroRegionFactory.create()
        ResortFactory.create(name="Verbier", region=shared)
        ResortFactory.create(name="Chamonix", region=shared)
        st_anton = ResortFactory.create(name="St Anton")
        cover(st_anton.region)
        assert rotation.pick_resort(DAY, ROTATION) == st_anton
        cover(shared)
        first = rotation.pick_resort(DAY, ROTATION)
        assert first is not None and first.slug == "verbier"
        next_day = DAY + datetime.timedelta(days=1)
        cover(shared, next_day)
        second = rotation.pick_resort(next_day, ROTATION)
        assert second is not None and second.slug == "chamonix"

    def test_none_when_nothing_qualifies(self, resorts: dict[str, Resort]) -> None:
        """No region covered: no pick."""
        assert rotation.pick_resort(DAY, ROTATION) is None

    def test_an_unknown_slug_is_passed(self, resorts: dict[str, Resort]) -> None:
        """A slug with no resort is logged and the walk goes on."""
        cover(resorts["chamonix"].region)
        assert rotation.pick_resort(DAY, ("nowhere", "chamonix")) == resorts["chamonix"]
