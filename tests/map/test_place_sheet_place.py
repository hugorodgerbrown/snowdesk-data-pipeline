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

SNOW-1610: readers' suggestions. An open one shows in amber, "From a skier ·
unchecked" to others and "You · unchecked" to its sender, the reader's own
before the newest; a checked one reads "From skiers · checked", loses its
Add and lights Described; a rejected one is gone; no response names a
sender; "Not a ski village?" reads as sent for its sender alone.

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
from apps.locations.models import Location, PlaceSuggestion
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    PlaceSuggestionFactory,
    RegionDayRatingFactory,
    ResortFactory,
    ResortLocationFactory,
    SubRegionFactory,
    UserFactory,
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


def test_the_weather_ends_with_the_borrowed_points_snow(
    client: Client, place: Location
) -> None:
    """The last week's snowfall at the point, as on a Today card (SNOW-1750)."""
    content = _get(client, place.short_id).content.decode()

    assert content.count('data-testid="snow-strip"') == 1
    assert content.index("place-sheet-forecast-source") < content.index(
        'data-testid="snow-strip"'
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


def test_a_guest_gets_the_star_unsaved(client: Client, place: Location) -> None:
    """SNOW-1760: theirs are on the device, which paints a saved one."""
    content = _get(client, place.short_id).content.decode()

    star = re.search(r"<button[^>]*data-place-star\b[^>]*>", content)
    assert star is not None
    assert f'data-short-id="{place.short_id}"' in star.group(0)
    assert 'data-favourited="false"' in star.group(0)
    assert 'data-delete-url=""' in star.group(0)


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


# ---------------------------------------------------------------------------
# SNOW-1610: readers' suggestions
# ---------------------------------------------------------------------------

FIELD = PlaceSuggestion.FIELD
STATUS = PlaceSuggestion.STATUS


def _row(content: str, key: str) -> str:
    """Return one fact row's markup, from its testid to its ``</dd>``."""
    match = re.search(rf'data-testid="resort-facts-{key}"(.*?)</dd>', content, re.S)
    assert match is not None, key
    return match.group(1)


def _reached(content: str) -> list[str]:
    """Return the ladder's lit steps."""
    ladder = re.search(r'data-testid="place-status-ladder">(.*?)</ol>', content, re.S)
    assert ladder is not None
    return [
        step
        for tag, step in re.findall(
            r'(<li\b[^>]*data-step="(\w+)"[^>]*>)', ladder.group(1), re.S
        )
        if "data-reached" in tag
    ]


def _signed_in(client: Client) -> Any:
    """Sign a fresh reader in and return their user."""
    user = UserFactory.create(is_staff=False)
    client.force_login(user)
    return user


def test_every_suggestable_fact_has_an_add_and_pistes_has_none(
    client: Client, place: Location
) -> None:
    """Lifts, both heights, website and why it matters; never Pistes."""
    _signed_in(client)
    content = _get(client, place.short_id).content.decode()

    for key in ("lifts", "base_height", "top_height", "website", "why_it_matters"):
        assert "data-suggest-toggle" in _row(content, key), key
        assert f'id="place-suggest-{key}"' in _row(content, key)
    assert "data-suggest-toggle" not in _row(content, "pistes")
    assert "Not known yet" in _row(content, "pistes")


def test_a_signed_out_reader_gets_the_sign_in_link(
    client: Client, place: Location
) -> None:
    """Add is the sign-in link, and there is no form."""
    content = _get(client, place.short_id).content.decode()

    assert "data-suggest-signin" in _row(content, "lifts")
    assert "data-suggest-toggle" not in content
    assert "data-place-suggest-form" not in content


def test_an_open_suggestion_is_amber_from_a_skier_to_others(
    client: Client, place: Location
) -> None:
    """Another reader sees the value tagged "From a skier · unchecked"."""
    PlaceSuggestionFactory.create(location=place, field=FIELD.TOP_HEIGHT, value="2300")
    _signed_in(client)

    row = _row(_get(client, place.short_id).content.decode(), "top_height")

    assert "2,300 m" in row
    assert "text-status-warning-text" in row
    assert "From a skier · unchecked" in _text(row)
    assert "data-mine" not in row
    assert "data-suggest-toggle" in row


def test_the_sender_sees_you_unchecked(client: Client, place: Location) -> None:
    """Their own suggestion reads "You · unchecked"."""
    user = _signed_in(client)
    PlaceSuggestionFactory.create(location=place, user=user, value="12")

    row = _row(_get(client, place.short_id).content.decode(), "lifts")

    assert "You · unchecked" in _text(row)
    assert "data-mine" in row


def test_a_signed_out_reader_sees_from_a_skier(client: Client, place: Location) -> None:
    """Even a suggestion whose sender's account is gone is not "You"."""
    PlaceSuggestionFactory.create(location=place, user=None, value="12")

    row = _row(_get(client, place.short_id).content.decode(), "lifts")

    assert "From a skier · unchecked" in _text(row)


def test_the_readers_own_beats_the_newest(client: Client, place: Location) -> None:
    """Own if they sent one, otherwise the newest open one."""
    user = _signed_in(client)
    PlaceSuggestionFactory.create(location=place, user=user, value="7")
    PlaceSuggestionFactory.create(location=place, value="9")

    mine = _row(_get(client, place.short_id).content.decode(), "lifts")
    client.logout()
    theirs = _row(_get(client, place.short_id).content.decode(), "lifts")

    assert "7" in _text(mine) and "You · unchecked" in _text(mine)
    assert "9" in _text(theirs) and "From a skier" in _text(theirs)


def test_no_response_names_a_sender(client: Client, place: Location) -> None:
    """Neither the sender's address nor their source reaches any reader."""
    sender = UserFactory.create(is_staff=False, email="sender@example.com")
    PlaceSuggestionFactory.create(
        location=place, user=sender, value="12", source="Hidden source A"
    )
    PlaceSuggestionFactory.create(
        location=place,
        user=sender,
        field=FIELD.WEBSITE,
        value="https://bruson.ch",
        source="Hidden source B",
        status=STATUS.CHECKED,
    )

    responses = [_get(client, place.short_id).content.decode()]
    _signed_in(client)
    responses.append(_get(client, place.short_id).content.decode())
    client.force_login(sender)
    responses.append(_get(client, place.short_id).content.decode())

    for content in responses:
        assert "sender@example.com" not in content
        assert "Hidden source" not in content


def test_a_checked_fact_reads_checked_with_no_add(
    client: Client, place: Location
) -> None:
    """The value, "From skiers · checked", and no Add — and no source."""
    PlaceSuggestionFactory.create(
        location=place,
        field=FIELD.WEBSITE,
        value="https://bruson.ch",
        source="The tourist office",
        status=STATUS.CHECKED,
    )
    _signed_in(client)

    content = _get(client, place.short_id).content.decode()
    row = _row(content, "website")

    assert 'href="https://bruson.ch"' in row
    assert "From skiers · checked" in _text(row)
    assert "data-suggest-toggle" not in row
    assert "unchecked" not in row
    assert "The tourist office" not in content


def test_an_unchecked_website_is_not_a_link(client: Client, place: Location) -> None:
    """Nobody has looked at where it goes yet."""
    PlaceSuggestionFactory.create(
        location=place, field=FIELD.WEBSITE, value="https://bruson.ch"
    )

    row = _row(_get(client, place.short_id).content.decode(), "website")

    assert "https://bruson.ch" in row
    assert 'href="https://bruson.ch"' not in row


def test_why_it_matters_reads_as_prose(client: Client, place: Location) -> None:
    """The sentence takes the notes layout, label above."""
    PlaceSuggestionFactory.create(
        location=place,
        field=FIELD.WHY_IT_MATTERS,
        value="Quiet slopes & short queues.",
        status=STATUS.CHECKED,
    )

    row = _row(_get(client, place.short_id).content.decode(), "why_it_matters")

    assert "leading-prose" in row
    assert "Quiet slopes &amp; short queues." in row


def test_described_lights_only_on_a_checked_fact(
    client: Client, place: Location
) -> None:
    """An open suggestion never lights it; a checked one does."""
    suggestion = PlaceSuggestionFactory.create(location=place)
    assert _reached(_get(client, place.short_id).content.decode()) == ["located"]

    PlaceSuggestion.objects.filter(pk=suggestion.pk).update(status=STATUS.CHECKED)

    assert _reached(_get(client, place.short_id).content.decode()) == [
        "located",
        "described",
    ]


def test_a_rejected_suggestion_is_gone(client: Client, place: Location) -> None:
    """The row is back to "Not known yet"."""
    PlaceSuggestionFactory.create(location=place, value="12", status=STATUS.REJECTED)

    row = _row(_get(client, place.short_id).content.decode(), "lifts")

    assert "Not known yet" in row
    assert "unchecked" not in row


def test_not_a_ski_village_reads_as_sent_for_its_sender_alone(
    client: Client, place: Location
) -> None:
    """The sender sees it sent; another reader still sees the offer."""
    user = _signed_in(client)
    PlaceSuggestionFactory.create(
        location=place, user=user, field=FIELD.REMOVAL, value=""
    )

    mine = _get(client, place.short_id).content.decode()
    _signed_in(client)
    theirs = _get(client, place.short_id).content.decode()
    client.logout()
    signed_out = _get(client, place.short_id).content.decode()

    assert 'data-testid="place-removal-sent"' in mine
    assert 'aria-controls="place-suggest-removal"' not in mine
    assert 'data-testid="place-removal-sent"' not in theirs
    assert 'aria-controls="place-suggest-removal"' in theirs
    assert 'data-testid="place-removal-sent"' not in signed_out
    assert "Not a ski village?" in signed_out
    assert 'value="REMOVAL"' in theirs
