"""
tests/map/test_place_sheet_place.py — a listed place's sheet
(apps.map.place_sheet.place_sheet_partial, SNOW-1608).

The sheet a search pick on a listed village opens: the "Village" kind line,
the name, region and country, the status ladder with Located lit, the
region's bulletin row, the weather borrowed from the nearest curated point
(named with its height and distance), and its facts with their sources —
"Not known yet" for what a place does not have. SNOW-1609: the "Name and
point" fact credits OpenStreetMap for a place imported from it. Once a resort is created
at it the sheet is the resort's; a removed place is a 404.

Kept apart from tests/map/test_place_sheet.py, which covers the resort and
saved-pin kinds and is long already.
"""

from __future__ import annotations

import re
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.accounts.identity import PRINCIPAL_RESPONSE_HEADER
from apps.favourites.models import Favourite
from apps.locations.models import Location
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    SubRegionFactory,
    WeatherFactory,
)

pytestmark = pytest.mark.django_db

_SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7.0, 46.0], [7.5, 46.0], [7.5, 46.5], [7.0, 46.5], [7.0, 46.0]]],
}


def _url(short_id: str) -> str:
    """Build the place sheet URL."""
    return reverse("public:place_sheet_partial", kwargs={"short_id": short_id})


def _get(client: Client, short_id: str) -> Any:
    """GET as the sheet script does."""
    return client.get(_url(short_id), HTTP_HX_REQUEST="true")


def _text(markup: str) -> str:
    """Return ``markup``'s text, tags dropped and whitespace collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", markup).split())


@pytest.fixture
def place() -> Location:
    """Return a listed village in a Swiss region, 1.1 km south of a curated point."""
    major = MajorRegionFactory.create(prefix="CH-4", country="CH")
    subregion = SubRegionFactory.create(prefix="CH-41", major=major)
    MicroRegionFactory.create(
        region_id="CH-4115", name="Val de Bagnes", subregion=subregion, boundary=_SQUARE
    )
    point = LocationFactory.create(
        name="Mont Fort", latitude=46.07, longitude=7.22, elevation_m=3329.0
    )
    ResortLocationFactory.create(location=point)
    WeatherFactory.create(location=point)
    location: Location = LocationFactory.create(
        place=True, name="Bruson", latitude=46.06, longitude=7.22, elevation_m=1100.0
    )
    return location


def test_the_header_says_village_name_region_and_country(
    client: Client, place: Location
) -> None:
    """The kind line, the Village tile, the name and where it is."""
    response = _get(client, place.short_id)

    assert response.status_code == 200
    content = response.content.decode()
    assert f'data-panel-key="place:{place.short_id}"' in content
    assert 'data-testid="place-tile"' in content
    assert "Village" in content
    assert "Bruson" in content
    whereabouts = re.search(
        r'data-testid="place-sheet-whereabouts"[^>]*>(.*?)</', content, re.S
    )
    assert whereabouts is not None
    assert _text(whereabouts.group(1)) == "Val de Bagnes · Switzerland"


def test_the_ladder_lights_located_only(client: Client, place: Location) -> None:
    """Located is reached; Described and Curated resort are not."""
    content = _get(client, place.short_id).content.decode()

    ladder = re.search(r'data-testid="place-status-ladder">(.*?)</ol>', content, re.S)
    assert ladder is not None
    steps = [
        (step, "data-reached" in tag)
        for tag, step in re.findall(
            r'(<li\b[^>]*data-step="(\w+)"[^>]*>)', ladder.group(1), re.S
        )
    ]
    assert steps == [("located", True), ("described", False), ("curated", False)]


def test_the_regions_bulletin_row_is_shown(client: Client, place: Location) -> None:
    """The region the place lies in, as the "Your location" sheet shows it."""
    region = place.place_region()
    assert region is not None
    RegionDayRatingFactory.create(
        region=region, date=timezone.localdate(), max_rating="considerable"
    )

    content = _get(client, place.short_id).content.decode()

    assert 'data-testid="location-region-link"' in content
    assert 'data-panel-id="CH-4115"' in content


def test_the_weather_is_borrowed_and_named(client: Client, place: Location) -> None:
    """The nearest curated point's row, with its height and distance."""
    content = _get(client, place.short_id).content.decode()

    assert 'data-testid="place-sheet-weather"' in content
    source = re.search(
        r'data-testid="place-sheet-forecast-source">(.*?)</p>', content, re.S
    )
    assert source is not None
    assert _text(source.group(1)) == (
        "Forecast for Mont Fort (3329 m), 1.1 km from this place."
    )


def test_each_fact_names_its_source(client: Client, place: Location) -> None:
    """Known facts carry a source; the rest read "Not known yet"."""
    content = _get(client, place.short_id).content.decode()

    facts = {
        key: _text(body)
        for key, body in re.findall(
            r'data-testid="resort-facts-(\w+)"(.*?)</dd>', content, re.S
        )
    }
    assert "Map data" in facts["region"]
    assert "Val de Bagnes" in facts["region"]
    assert "1,100 m" in facts["height"]
    assert "Nearest point" in facts["forecast"]
    assert "Not known yet" in facts["lifts"]
    assert "Not known yet" in facts["pistes"]
    assert "Bruson · 46.0600, 7.2200" in facts["point"]
    assert content.count('data-testid="fact-source"') == 4


def _point_source(client: Client, place: Location) -> str:
    """Return the "Name and point" fact's text."""
    content = _get(client, place.short_id).content.decode()
    match = re.search(r'data-testid="resort-facts-point"(.*?)</dd>', content, re.S)
    assert match is not None
    return _text(match.group(1))


def test_a_hand_listed_place_credits_map_data(client: Client, place: Location) -> None:
    """With no OSM id, the name and point are "Map data" (SNOW-1609)."""
    text = _point_source(client, place)
    assert "Map data" in text
    assert "OpenStreetMap" not in text


def test_an_imported_place_credits_openstreetmap(
    client: Client, place: Location
) -> None:
    """With an OSM id, the source is "Map data · OpenStreetMap" (SNOW-1609)."""
    place.osm_id = "node/123"
    place.save(update_fields=["osm_id"])
    assert "Map data · OpenStreetMap" in _point_source(client, place)


def test_a_curated_place_answers_with_the_resort(
    client: Client, place: Location
) -> None:
    """Once a resort is created at it, the sheet is the resort's."""
    ResortFactory.create(name="Bruson Resort", slug="bruson", location=place)

    content = _get(client, place.short_id).content.decode()

    assert "Bruson Resort" in content
    assert 'data-testid="place-status-ladder"' not in content


def test_a_removed_place_is_a_404(client: Client, place: Location) -> None:
    """A place staff removed has no sheet."""
    place.listed = False
    place.save(update_fields=["listed"])

    assert _get(client, place.short_id).status_code == 404


def test_a_plain_request_is_a_400(client: Client, place: Location) -> None:
    """HTMX only."""
    assert client.get(_url(place.short_id)).status_code == 400


def test_a_visitor_gets_the_sign_in_star(client: Client, place: Location) -> None:
    """No account, no save: the star is the sign-in link."""
    content = _get(client, place.short_id).content.decode()

    assert "data-place-star-signin" in content
    assert "data-place-star\n" not in content


def test_a_reader_who_saved_it_sees_the_filled_star(
    client: Client, place: Location
) -> None:
    """The star posts the short id, and is filled once saved."""
    account = AccountFactory.create()
    client.force_login(account.user)
    favourite = FavouriteFactory.create(user=account.user, location=place)

    response = _get(client, place.short_id)

    content = response.content.decode()
    star = re.search(r"<button\b[^>]*data-place-star\b[^>]*>", content, re.S)
    assert star is not None
    assert f'data-short-id="{place.short_id}"' in star.group(0)
    assert 'data-favourited="true"' in star.group(0)
    assert f'data-favourite-uuid="{favourite.uuid}"' in star.group(0)
    assert response["Cache-Control"] == "private, no-cache"
    assert response[PRINCIPAL_RESPONSE_HEADER]
    assert Favourite.objects.count() == 1
