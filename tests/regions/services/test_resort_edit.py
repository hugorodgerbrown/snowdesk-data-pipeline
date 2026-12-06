"""
tests/regions/services/test_resort_edit.py — Tests for apps.regions.services.resort_edit.

Covers the two rules the resort write paths share (SNOW-1401):
  canton_for_region — the sibling resorts vote; ties break alphabetically;
                      an empty region has no answer.
  nearby_resorts    — pinned resorts within the radius, nearest first;
                      unpinned and distant ones left out; retired ones
                      kept by default and left out on request (SNOW-1627).
  validate_canton   — a Swiss region needs a canton, any other region
                      refuses one (SNOW-1509).
"""

from __future__ import annotations

import pytest
from django.core.exceptions import ValidationError

from apps.regions.services.resort_edit import (
    canton_for_region,
    nearby_resorts,
    validate_canton,
)
from tests.factories import MicroRegionFactory, ResortFactory, non_swiss_micro_region


@pytest.mark.django_db
class TestCantonForRegion:
    """canton_for_region: the canton a region's resorts agree on."""

    def test_most_common_wins(self) -> None:
        """The majority canton is returned; blanks do not vote."""
        region = MicroRegionFactory.create()
        for canton in ("VS", "VS", "BE", " "):
            ResortFactory.create(region=region, canton=canton)
        assert canton_for_region(region) == "VS"

    def test_tie_breaks_alphabetically(self) -> None:
        """A tie returns the alphabetically first canton, reproducibly."""
        region = MicroRegionFactory.create()
        ResortFactory.create(region=region, canton="VS")
        ResortFactory.create(region=region, canton="BE")
        assert canton_for_region(region) == "BE"

    def test_empty_region(self) -> None:
        """A region with no resorts has nothing to inherit."""
        assert canton_for_region(MicroRegionFactory.create()) == ""


@pytest.mark.django_db
class TestNearbyResorts:
    """nearby_resorts: pinned resorts within a radius, nearest first."""

    def test_within_radius_nearest_first(self) -> None:
        """Two resorts in range come back nearest first, with distances."""
        further = ResortFactory.create(name="Further", latitude=46.21, longitude=7.2)
        nearer = ResortFactory.create(name="Nearer", latitude=46.201, longitude=7.2)
        ResortFactory.create(name="Far", latitude=46.5, longitude=7.2)
        ResortFactory.create(name="Unpinned")
        hits = nearby_resorts(46.2, 7.2)
        assert [hit.resort for hit in hits] == [nearer, further]
        assert hits[0].distance_km < hits[1].distance_km <= 2.0

    def test_radius_is_honoured(self) -> None:
        """A smaller radius leaves out a resort the default would include."""
        ResortFactory.create(latitude=46.21, longitude=7.2)
        assert nearby_resorts(46.2, 7.2, radius_km=0.5) == []

    def test_retired_resorts_count_by_default(self) -> None:
        """The duplicate checks still see a retired resort (SNOW-1404)."""
        retired = ResortFactory.create(retired=True, latitude=46.201, longitude=7.2)
        assert [hit.resort for hit in nearby_resorts(46.2, 7.2)] == [retired]

    def test_include_retired_false_leaves_them_out(self) -> None:
        """The resort page's neighbours are live resorts only (SNOW-1627)."""
        ResortFactory.create(retired=True, latitude=46.201, longitude=7.2)
        live = ResortFactory.create(latitude=46.202, longitude=7.2)
        hits = nearby_resorts(46.2, 7.2, include_retired=False)
        assert [hit.resort for hit in hits] == [live]


@pytest.mark.django_db
class TestValidateCanton:
    """validate_canton: a canton in Switzerland, none anywhere else."""

    def test_swiss_region_with_canton_passes(self) -> None:
        """A Swiss resort with a canton is valid."""
        validate_canton(MicroRegionFactory.create(), "VS")

    def test_swiss_region_without_canton_is_refused(self) -> None:
        """A Swiss resort must name its canton; whitespace is not one."""
        region = MicroRegionFactory.create()
        with pytest.raises(ValidationError, match="in Switzerland"):
            validate_canton(region, " ")

    def test_non_swiss_region_without_canton_passes(self) -> None:
        """A resort in Austria carries no canton."""
        validate_canton(non_swiss_micro_region(), "")

    def test_non_swiss_region_with_canton_is_refused(self) -> None:
        """A French resort with "FR" would read as Fribourg, so it is refused."""
        region = non_swiss_micro_region(
            country="FR", major_prefix="FR-1", name_en="Alpes du Nord"
        )
        with pytest.raises(ValidationError, match="outside Switzerland"):
            validate_canton(region, "FR")
