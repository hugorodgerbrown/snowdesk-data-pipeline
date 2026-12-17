"""
tests/regions/test_austria_fixture.py

Smoke tests that load apps/regions/fixtures/eaws_AT.json into the test database
and verify the expected row counts, FK relationships, and spot-check values.
Names are now resolved from EAWS de/en.json (no more placeholder IDs).
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from django.db.models import F

from apps.regions.models import MajorRegion, MicroRegion

# Pinned to one xdist worker so the module-scoped load below is paid once
# rather than once per worker that happens to receive one of these tests.
pytestmark = pytest.mark.xdist_group(name="eaws_at_fixture")


@pytest.fixture(scope="module", autouse=True)
def _loaded(load_eaws_fixture_once: Callable[[str], None]) -> None:
    """Load the country fixture once for this module (see tests/regions/conftest.py)."""
    load_eaws_fixture_once("apps/regions/fixtures/eaws_AT.json")


@pytest.mark.django_db
def test_austria_fixture_loads() -> None:
    """loaddata succeeds and inserts 7 + 111 + 173 rows."""
    assert MajorRegion.objects.filter(country="AT").count() == 7
    assert MicroRegion.objects.filter(subregion__major__country="AT").count() == 173


@pytest.mark.django_db
def test_austria_fixture_state_prefixes() -> None:
    """All seven Austrian state L1 prefixes are present."""
    prefixes = set(
        MajorRegion.objects.filter(country="AT").values_list("prefix", flat=True)
    )
    assert prefixes == {"AT-02", "AT-03", "AT-04", "AT-05", "AT-06", "AT-07", "AT-08"}


@pytest.mark.django_db
def test_austria_fixture_spot_check() -> None:
    """AT-02-01 loads as a MicroRegion with the expected slug and canonical name."""
    region = MicroRegion.objects.get(region_id="AT-02-01")
    assert region.slug == "at-02-01"
    # Name comes from EAWS de.json — no longer a placeholder ID.
    assert region.name != "AT-02-01"
    assert region.name == "Glocknergruppe"


@pytest.mark.django_db
def test_austria_fixture_all_l1_have_boundary() -> None:
    """All 7 L1 MajorRegions carry a non-null boundary after fixture load."""
    majors = MajorRegion.objects.filter(country="AT")
    assert majors.count() == 7
    assert all(m.boundary is not None for m in majors)


@pytest.mark.django_db
def test_austria_fixture_fk_relationships() -> None:
    """Each L4 MicroRegion can navigate to its L1 MajorRegion via FKs."""
    for region in MicroRegion.objects.filter(subregion__major__country="AT"):
        assert region.subregion is not None
        assert region.major_region is not None
        assert region.major_region.country == "AT"


@pytest.mark.django_db
def test_austria_fixture_canonical_l1_names() -> None:
    """L1 MajorRegions have canonical EAWS names, not placeholder IDs."""
    at02 = MajorRegion.objects.get(prefix="AT-02")
    assert at02.name_native == "Kärnten"
    assert at02.name_en == "Carinthia"


@pytest.mark.django_db
def test_austria_fixture_no_placeholder_names() -> None:
    """No L4 MicroRegion name should equal its region_id (no more placeholders)."""
    placeholders = MicroRegion.objects.filter(
        subregion__major__country="AT",
        name=F("region_id"),
    )
    assert placeholders.count() == 0, (
        f"Found {placeholders.count()} placeholder names: "
        f"{list(placeholders.values_list('region_id', flat=True)[:5])}"
    )


@pytest.mark.django_db
@pytest.mark.parametrize("region_id", ["AT-06-18-03", "AT-03-05-02"])
def test_austria_fixture_carries_the_2026_split_regions(region_id: str) -> None:
    """SNOW-1458: Styria's and Lower Austria's 2026 split regions are loaded.

    Both states split six regions into twenty on 2026-08-01; the refreshed
    fixture carries the new ids, each named and outlined.
    """
    region = MicroRegion.objects.get(region_id=region_id)
    assert region.name != region_id
    assert region.boundary is not None
