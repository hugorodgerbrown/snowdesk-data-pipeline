"""
tests/map/test_places_api.py — /api/places.json (SNOW-1608).

Every listed place as a search row: its shape, that only
``Location.objects.places()`` is listed (a curated or removed place drops
out), and that it is anonymous and cacheable.
"""

from __future__ import annotations

from typing import Any

import pytest
from django.core.cache import cache
from django.test import Client
from django.urls import reverse

from tests.factories import (
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    SubRegionFactory,
)

pytestmark = pytest.mark.django_db

_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}


@pytest.fixture(autouse=True)
def _clear_cache() -> None:
    """No cached rows between tests."""
    cache.clear()


def _get(client: Client) -> Any:
    """GET the endpoint."""
    return client.get(reverse("api:places_json"))


def test_a_place_is_a_row_with_its_region_and_country(client: Client) -> None:
    """The row carries what search needs: id, name, point, region, country."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    subregion = SubRegionFactory.create(prefix="CH-41", major=major)
    MicroRegionFactory.create(
        region_id="CH-4115", subregion=subregion, boundary=_SQUARE
    )
    place = LocationFactory.create(
        place=True, name="Bruson", latitude=46.06, longitude=7.22
    )

    response = _get(client)

    assert response.status_code == 200
    assert response.json() == {
        "places": [
            {
                "short_id": place.short_id,
                "name": "Bruson",
                "lat": 46.06,
                "lon": 7.22,
                "region_id": "CH-4115",
                "country": "CH",
            }
        ]
    }
    assert "public" in response["Cache-Control"]
    assert "Cookie" not in response.get("Vary", "")


def test_a_place_outside_every_region_has_no_region(client: Client) -> None:
    """No region, no country: the row is still listed."""
    LocationFactory.create(place=True, latitude=60.0, longitude=20.0)

    (row,) = _get(client).json()["places"]

    assert (row["region_id"], row["country"]) == ("", "")


def test_only_uncurated_listed_places_are_rows(client: Client) -> None:
    """A curated place, a removed one and a resort's own point are not listed."""
    kept = LocationFactory.create(place=True, name="Bruson")
    ResortFactory.create(location=LocationFactory.create(place=True, name="Verbier"))
    ResortLocationFactory.create(location__name="Attelas")
    LocationFactory.create(kind="VILLAGE", name="Removed", listed=False)

    names = [row["name"] for row in _get(client).json()["places"]]

    assert names == [kept.name]


def test_a_place_curated_since_drops_out(client: Client) -> None:
    """The memo's key moves with the set, so a curated place leaves at once."""
    place = LocationFactory.create(place=True)
    assert len(_get(client).json()["places"]) == 1

    ResortFactory.create(location=place)

    assert _get(client).json()["places"] == []


def test_no_places_is_an_empty_list_with_no_stale_window(client: Client) -> None:
    """An empty answer is not pinned."""
    response = _get(client)
    assert response.json() == {"places": []}
    assert "stale-while-revalidate" not in response["Cache-Control"]
