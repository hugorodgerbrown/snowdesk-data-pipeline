"""
tests/favourites/test_device.py — A guest's saves, posted by their device.

Covers ``apps/favourites/device.py`` and the views that take its payload
(SNOW-1760): reading the posted rows, building favourites from them without
storing anything, the Places list, the map feed and the pin's sheet drawn as
an account's are, and moving one save into an account at sign-in. The two
panels that also take the payload are tested with the rest of themselves
(``tests/map/test_weather_panel.py``, ``tests/public/test_avalanche_panel.py``).
"""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Iterator
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth import get_user
from django.db import connection
from django.test import Client, RequestFactory
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from apps.accounts.identity import user_identity
from apps.favourites import device, views
from apps.favourites.models import Favourite
from apps.locations.models import Location
from apps.map import place_sheet
from apps.regions.models import MicroRegion
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

HTMX: dict[str, Any] = {"HTTP_HX_REQUEST": "true"}
PLACES = "/favourites/partials/device/places/"
FEED = "/favourites/device.geojson"
IMPORT = "/favourites/partials/device/import/"
PIN_SHEET = "/partials/device-pin-sheet/"

# One degree square, and a point inside it.
SQUARE = {
    "type": "Polygon",
    "coordinates": [[[7, 46], [8, 46], [8, 47], [7, 47], [7, 46]]],
}
LAT, LON = 46.5, 7.5


@pytest.fixture(autouse=True)
def terrain() -> Iterator[mock.Mock]:
    """Answer a pin's height with 1,234 m, and count the asks."""
    with mock.patch.object(device, "sample_height") as patched:
        patched.return_value = mock.Mock(height_m=1234.4)
        yield patched


@pytest.fixture(autouse=True)
def elevation() -> Iterator[mock.Mock]:
    """Keep the services' own elevation lookup off the network."""
    with mock.patch(
        "apps.favourites.services.fetch_elevation", return_value=None
    ) as patched:
        yield patched


def _row(kind: str = "pin", ref: str = "", **values: Any) -> dict[str, Any]:
    """Return a save as the device posts it; a pin is at LAT, LON."""
    return {
        "id": str(uuid.uuid4()),
        "kind": kind,
        "ref": ref,
        "name": "",
        "lat": LAT if kind == "pin" else None,
        "lon": LON if kind == "pin" else None,
        "saved_at": int(timezone.now().timestamp() * 1000),
        "region_id": "",
        "height_m": None,
        "resolved": False,
        **values,
    }


def _post(client: Client, url: str, rows: object, **extra: Any) -> Any:
    """Post rows as device_saves.js does."""
    data = {"saves": rows if isinstance(rows, str) else json.dumps(rows)}
    if url == IMPORT:
        data["account"] = user_identity(get_user(client))
    return client.post(url, data, **{**HTMX, **extra})


def _favourites(*rows: dict[str, Any]) -> list[Favourite]:
    """Return what the rows become."""
    return device.device_favourites(device.parse_saves(json.dumps(rows)))


def _limited(view: Any, path: str) -> int:
    """Return the status a view gives a request past the rate limit."""
    request = RequestFactory().post(path, {"saves": "[]"}, **HTMX)
    request.user = UserFactory.create()
    request.htmx = True  # type: ignore[attr-defined]
    request.limited = True  # type: ignore[attr-defined]
    with mock.patch("django_ratelimit.decorators.is_ratelimited", return_value=True):
        return int(view(request).status_code)


class TestParseSaves:
    """A payload is read whole or refused."""

    @pytest.mark.parametrize(
        "raw",
        [
            None,
            "",
            "{",
            "{}",
            "[1]",
            "[" * 5000,
            json.dumps([{"kind": "pin"}]),
            json.dumps([_row("glacier", "x")]),
            json.dumps([_row("resort")]),
            json.dumps([_row(id="nope")]),
            json.dumps([_row(lat=None)]),
            json.dumps([_row(lat=91)]),
            json.dumps([_row(name="x" * 101)]),
            json.dumps([_row(name=["a"])]),
            " " * (device.MAX_PAYLOAD_CHARS + 1),
        ],
    )
    def test_what_cannot_be_read(self, raw: str | None) -> None:
        """One bad row refuses the lot: the device sent something else."""
        with pytest.raises(device.BadDeviceSaves):
            device.parse_saves(raw)

    def test_more_than_a_reader_may_save(self, settings: Any) -> None:
        """The device holds the account's own limit."""
        settings.FAVOURITES_MAX_PER_USER = 2
        assert len(device.parse_saves(json.dumps([_row(), _row()]))) == 2
        with pytest.raises(device.BadDeviceSaves):
            device.parse_saves(json.dumps([_row(), _row(), _row()]))

    def test_a_full_list_fits(self, settings: Any) -> None:
        """The character limit is above the longest honest payload."""
        rows = [
            _row(name="x" * 100, region_id="CH-4115", height_m=2345.0)
            for _ in range(settings.FAVOURITES_MAX_PER_USER)
        ]
        assert len(device.parse_saves(json.dumps(rows))) == len(rows)

    @pytest.mark.parametrize("value", [None, "yesterday", True, 1e30, -1e30])
    def test_a_time_that_cannot_be_read_is_now(self, value: object) -> None:
        """So is one in the future: a clock may be wrong."""
        (save,) = device.parse_saves(json.dumps([_row(saved_at=value)]))
        assert abs((timezone.now() - save.saved_at).total_seconds()) < 60

    @pytest.mark.parametrize("height", [True, "high", 9001, -501])
    def test_a_height_nobody_stands_at_is_none(self, height: object) -> None:
        """It is printed beside the pin, so it has to be one."""
        (save,) = device.parse_saves(json.dumps([_row(height_m=height)]))
        assert save.height_m is None

    def test_a_save_in_a_log_names_no_place(self) -> None:
        """Kind and id only."""
        (save,) = device.parse_saves(json.dumps([_row(name="Secret hut")]))
        assert str(save) == f"pin {save.id}"


class TestDeviceFavourites:
    """The rows as the favourites an account would have."""

    def test_each_kind(self) -> None:
        """Relations and all, and nothing is stored."""
        region = MicroRegionFactory.create(boundary=SQUARE)
        resort = ResortFactory.create(name="Verbier", geocoded=True)
        place = LocationFactory.create(place=True, latitude=46.4, longitude=7.4)
        locations = Location.objects.count()

        pin, saved_resort, saved_place, pinned = sorted(
            _favourites(
                _row(name="Hut"),
                _row("resort", resort.slug or ""),
                _row("place", place.short_id),
                _row("region", region.region_id),
            ),
            key=lambda favourite: -(favourite.pk or 0),
        )

        assert (pin.name, pin.region, pin.pin_elevation) == ("Hut", region, 1234.0)
        assert pin.location is not None
        assert (pin.location.latitude, pin.location.longitude) == (LAT, LON)
        assert saved_resort.resort == resort
        assert saved_resort.region == resort.region
        assert (saved_place.location, saved_place.region) == (place, region)
        assert pinned.is_region_pin
        assert Favourite.objects.count() == 0
        assert Location.objects.count() == locations

    def test_newest_first(self) -> None:
        """As an account's are."""
        old, new = _row(name="old", saved_at=1_000_000), _row(name="new")
        assert [f.name for f in _favourites(old, new)] == ["new", "old"]

    def test_what_is_gone_is_left_out(self) -> None:
        """A slug, a short id and a region id that name nothing."""
        rows = [_row(kind, "nothing") for kind in ("resort", "place", "region")]
        assert _favourites(*rows) == []

    def test_a_point_is_looked_up_once(self, terrain: mock.Mock) -> None:
        """What the device was told before it says again, found or not."""
        MicroRegionFactory.create(boundary=SQUARE)
        other = MicroRegionFactory.create()
        told, nowhere = _favourites(
            _row(name="a", region_id=other.region_id, height_m=900, resolved=True),
            _row(name="b", resolved=True, saved_at=1),
        )
        assert (told.region, told.pin_elevation) == (other, 900.0)
        assert (nowhere.region, nowhere.pin_elevation) == (None, None)
        terrain.assert_not_called()

    def test_queries_do_not_grow(self) -> None:
        """Five of each kind cost what one does."""

        def rows(count: int) -> list[dict[str, Any]]:
            """Return ``count`` saves of each kind."""
            saved: list[dict[str, Any]] = []
            for _ in range(count):
                resort = ResortFactory.create(geocoded=True)
                place = LocationFactory.create(place=True)
                saved += [
                    _row(),
                    _row("resort", resort.slug or ""),
                    _row("place", place.short_id),
                    _row("region", MicroRegionFactory.create().region_id),
                ]
            return saved

        def queries(saved: list[dict[str, Any]]) -> int:
            """Return how many queries drawing them takes."""
            with CaptureQueriesContext(connection) as captured:
                _favourites(*saved)
            return len(captured)

        assert queries(rows(1)) == queries(rows(5))


def _saved_both_ways() -> tuple[list[dict[str, Any]], Client]:
    """Return a guest's rows, and a client whose account holds the same."""
    region = MicroRegionFactory.create(name="Ossau", boundary=SQUARE)
    resort = ResortFactory.create(name="Verbier", region=region, geocoded=True)
    place = LocationFactory.create(
        place=True, name="Arolla", latitude=46.4, longitude=7.4
    )
    user = UserFactory.create()
    hut = LocationFactory.create(latitude=LAT, longitude=LON, elevation_m=1234)
    saved = [
        FavouriteFactory.create(user=user, name="Hut", region=region, location=hut),
        FavouriteFactory.create(
            user=user,
            name="Verbier",
            resort=resort,
            region=region,
            location=resort.location,
        ),
        FavouriteFactory.create(
            user=user, name="Arolla", location=place, region=region
        ),
        FavouriteFactory.create(user=user, region=region, region_pin=True),
    ]
    rows = [
        _row(name="Hut"),
        _row("resort", resort.slug or ""),
        _row("place", place.short_id),
        _row("region", region.region_id),
    ]
    for row, favourite in zip(rows, saved, strict=True):
        row["id"] = str(favourite.uuid)
        row["saved_at"] = favourite.created_at.timestamp() * 1000
    account = Client()
    account.force_login(user)
    return rows, account


class TestReads:
    """The list, the feed and the sheet, drawn from what the device posts."""

    def test_the_list_is_an_accounts_with_a_note(self, client: Client) -> None:
        """The same rows and menus, then where they are."""
        rows, account = _saved_both_ways()
        response = _post(client, PLACES, rows)
        guest = response.content.decode()
        own = account.get(reverse("favourites:places"), **HTMX).content.decode()

        assert 'data-testid="device-note"' in guest
        assert "Saved in this browser. Sign in to ensure" in guest
        assert "Saved on this device. Sign in to ensure" in guest
        assert f'data-signin-url="{reverse("accounts:sign_in")}"' in guest
        assert 'data-testid="device-note"' not in own
        names = r"<(?:a|span|button)[^>]*>\s*([^<>\s][^<>]*?)\s*</"
        note = guest.index('data-testid="device-note"')
        assert re.findall(names, guest[:note]) == re.findall(names, own)
        assert response["Cache-Control"] == "private, no-store"

    def test_an_empty_list(self, client: Client) -> None:
        """It says how to save one, and nothing about where they are."""
        html = _post(client, PLACES, []).content.decode()
        assert "places-empty" in html
        assert "device-note" not in html

    def test_a_name_is_text(self, client: Client) -> None:
        """A guest's pin name reaches the page escaped."""
        html = _post(client, PLACES, [_row(name="<img src=x>")]).content.decode()
        assert "<img" not in html
        assert "&lt;img src=x&gt;" in html

    def test_the_feed_is_an_accounts_with_the_facts(self, client: Client) -> None:
        """The same features, and what the device keeps of each save."""
        rows, account = _saved_both_ways()
        response = _post(client, FEED, rows)
        feed = response.json()
        own = account.get(reverse("favourites:geojson")).json()

        def by_uuid(collection: dict[str, Any]) -> dict[str, Any]:
            """Return the features by uuid, less when each was made."""
            found = {}
            for feature in collection["features"]:
                properties = dict(feature["properties"])
                properties.pop("created_at")
                found[properties["uuid"]] = (feature["geometry"], properties)
            return found

        assert by_uuid(feed) == by_uuid(own)
        assert feed["facts"][rows[0]["id"]] == {
            "name": "Hut",
            "region_id": MicroRegion.objects.get(name="Ossau").region_id,
            "region_name": "Ossau",
            "height_m": 1234.0,
        }
        assert feed["facts"][rows[3]["id"]]["name"] == "Ossau"
        assert response["Cache-Control"] == "private, no-store"

    def test_a_retired_resort_is_not_on_the_map(self, client: Client) -> None:
        """As an account's is not."""
        resort = ResortFactory.create(geocoded=True, retired=True)
        feed = _post(client, FEED, [_row("resort", resort.slug or "")]).json()
        assert feed["features"] == []

    def test_the_pins_sheet(self, client: Client) -> None:
        """Its name, its region and the row menu's actions."""
        region = MicroRegionFactory.create(name="Ossau", boundary=SQUARE)
        row = _row(name="Hut")
        response = _post(client, PIN_SHEET, [row])
        html = response.content.decode()
        assert response.status_code == 200
        assert 'data-place-kind="favourite"' in html
        assert "Hut" in html
        assert region.name in html
        assert reverse("favourites:delete", args=[row["id"]]) in html
        assert response["Cache-Control"] == "private, no-store"

    @pytest.mark.parametrize("rows", [[], [_row("resort", "nothing")]])
    def test_no_pin_no_sheet(self, client: Client, rows: list[Any]) -> None:
        """A save that is gone, or none."""
        assert _post(client, PIN_SHEET, rows).status_code == 404

    def test_a_malformed_day_has_no_sheet(self, client: Client) -> None:
        """As the other sheets."""
        assert _post(client, f"{PIN_SHEET}?d=nope", [_row()]).status_code == 400

    @pytest.mark.parametrize("url", [PLACES, FEED, PIN_SHEET])
    def test_refusals(self, client: Client, url: str) -> None:
        """A GET, and a payload nobody can read."""
        assert client.get(url, **HTMX).status_code == 405
        assert _post(client, url, "nope").status_code == 400
        assert client.post(url, {}, **HTMX).status_code == 400

    @pytest.mark.parametrize("url", [PLACES, PIN_SHEET, IMPORT])
    def test_a_fragment_is_not_a_page(self, client: Client, url: str) -> None:
        """``require_htmx``."""
        assert client.post(url, {"saves": "[]"}).status_code == 400

    @pytest.mark.parametrize(
        ("view", "url"),
        [
            (views.device_places, PLACES),
            (views.device_feed, FEED),
            (views.device_import, IMPORT),
            (place_sheet.device_pin_sheet_partial, PIN_SHEET),
        ],
    )
    def test_past_the_rate_limit(self, view: Any, url: str) -> None:
        """Too many is a 429, which the device tries again."""
        assert _limited(view, url) == 429


class TestImport:
    """Moving one save into the account that signed in."""

    @pytest.fixture
    def reader(self, client: Client) -> Client:
        """Return a signed-in client."""
        client.force_login(UserFactory.create())
        return client

    def test_each_kind_once(self, reader: Client) -> None:
        """Sent twice, each is the row it already is."""
        region = MicroRegionFactory.create(boundary=SQUARE)
        resort = ResortFactory.create(geocoded=True)
        place = LocationFactory.create(place=True)
        rows = [
            _row(name="Hut"),
            _row("resort", resort.slug or ""),
            _row("place", place.short_id),
            _row("region", region.region_id),
        ]
        first = [_post(reader, IMPORT, [row]).json()["uuid"] for row in rows]
        again = [_post(reader, IMPORT, [row]).json()["uuid"] for row in rows]
        assert first == again
        assert Favourite.objects.count() == 4
        pin = Favourite.objects.get(uuid=first[0])
        assert (pin.name, pin.region) == ("Hut", region)
        assert Favourite.objects.get(uuid=first[1]).resort == resort
        assert Favourite.objects.get(uuid=first[2]).location == place
        assert Favourite.objects.get(uuid=first[3]).is_region_pin

    def test_a_pin_the_account_has_at_the_point(self, reader: Client) -> None:
        """Another device's id, the same place: no second pin."""
        _post(reader, IMPORT, [_row(name="Hut")])
        _post(reader, IMPORT, [_row(name="Other", lat=LAT + 4e-7)])
        assert [f.name for f in Favourite.objects.all()] == ["Hut"]
        _post(reader, IMPORT, [_row(lat=LAT + 1e-4)])
        assert Favourite.objects.count() == 2

    def test_the_check_holds_the_readers_row(self, reader: Client) -> None:
        """Two tabs at once: the second waits, then finds the first's pin."""
        with mock.patch.object(device, "get_user_model") as model:
            manager = model.return_value.objects
            _post(reader, IMPORT, [_row()])
        manager.select_for_update.assert_called_once_with()

    def test_a_place_that_became_a_resort(self, reader: Client) -> None:
        """The resort is saved, as the place's own star would."""
        place = LocationFactory.create(place=True)
        resort = ResortFactory.create(location=place)
        _post(reader, IMPORT, [_row("place", place.short_id)])
        assert Favourite.objects.get().resort == resort

    @pytest.mark.parametrize("kind", ["resort", "place", "region"])
    def test_what_is_gone(self, reader: Client, kind: str) -> None:
        """A 404, on which the device drops it."""
        assert _post(reader, IMPORT, [_row(kind, "nothing")]).status_code == 404

    def test_a_full_account(self, reader: Client, settings: Any) -> None:
        """The usual refusal, as HTML: JSON 409s are the idempotency layer's."""
        settings.FAVOURITES_MAX_PER_USER = 1
        _post(reader, IMPORT, [_row()])
        response = _post(reader, IMPORT, [_row(lat=46.1)])
        assert response.status_code == 409
        assert "json" not in response["Content-Type"]
        assert Favourite.objects.count() == 1

    def test_one_at_a_time(self, reader: Client) -> None:
        """So one that is refused leaves the rest to go."""
        assert _post(reader, IMPORT, []).status_code == 400
        assert _post(reader, IMPORT, "nope").status_code == 400
        assert Favourite.objects.count() == 0

    def test_a_guest_has_no_account_to_move_into(self, client: Client) -> None:
        """Nothing is written for nobody."""
        assert _post(client, IMPORT, [_row()]).status_code == 403
        assert Favourite.objects.count() == 0

    def test_a_tab_the_last_reader_left_open(self, reader: Client) -> None:
        """Its rows are theirs, and the session is somebody else's by now."""
        reader.force_login(AccountFactory.create().user)
        for account in ("", str(uuid.uuid4())):
            data = {"saves": json.dumps([_row()]), "account": account}
            assert reader.post(IMPORT, data, **HTMX).status_code == 403
        assert Favourite.objects.count() == 0

    def test_a_repeat_with_the_saves_id_replays(self, reader: Client) -> None:
        """A lost answer: the same key gives the first answer again."""
        row = _row()
        key = {"HTTP_IDEMPOTENCY_KEY": row["id"]}
        first = _post(reader, IMPORT, [row], **key)
        assert _post(reader, IMPORT, [row], **key).content == first.content
        assert Favourite.objects.count() == 1
