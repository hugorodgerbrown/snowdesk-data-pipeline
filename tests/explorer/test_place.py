"""
tests/explorer/test_place.py — the resort a GPX Explorer day is named after.

``place_name`` names a track after the live ski resort nearest its first
point, within ``PLACE_RADIUS_KM``, and passes over touring terrain and
retired resorts.
"""

from __future__ import annotations

import pytest

from apps.explorer.services.place import PLACE_RADIUS_KM, place_name
from apps.regions.models import Resort
from tests.factories import ResortFactory

# Verbier's square, and a point about 2 km off it.
_VERBIER = (7.2286, 46.0963)
_NEAR = (7.25, 46.10)


@pytest.mark.django_db
class TestPlaceName:
    """The day header's "A day in …"."""

    def test_names_the_nearest_resort(self) -> None:
        """Of two resorts in range, the nearer one."""
        ResortFactory.create(
            name="Verbier", latitude=_VERBIER[1], longitude=_VERBIER[0]
        )
        ResortFactory.create(name="Bruson", latitude=46.066, longitude=7.231)

        assert place_name(_NEAR) == "Verbier"

    def test_nothing_in_range_is_blank(self) -> None:
        """A resort beyond the radius names nothing."""
        ResortFactory.create(name="Zermatt", latitude=46.02, longitude=7.75)

        assert PLACE_RADIUS_KM < 40
        assert place_name(_NEAR) == ""

    def test_touring_terrain_and_retired_resorts_are_passed_over(self) -> None:
        """Neither is a place a day is named after; the next resort is."""
        ResortFactory.create(
            name="Col des Gentianes",
            latitude=_NEAR[1],
            longitude=_NEAR[0],
            kind=Resort.Kind.TOURING_TERRAIN,
        )
        ResortFactory.create(
            name="Old Verbier", latitude=_NEAR[1], longitude=_NEAR[0], retired=True
        )
        ResortFactory.create(
            name="Verbier", latitude=_VERBIER[1], longitude=_VERBIER[0]
        )

        assert place_name(_NEAR) == "Verbier"

    def test_no_start_is_blank(self) -> None:
        """A track with no point names nothing, and asks nothing."""
        assert place_name(None) == ""
