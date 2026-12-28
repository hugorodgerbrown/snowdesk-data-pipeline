"""
tests/public/test_avalanche_panel.py — Your regions, in the phone's
Avalanche panel (apps.public.avalanche_panel, SNOW-1751).

Covers:
  - The guards: a plain GET and a malformed ``?d=`` are a 400, and the
    answer, which names the reader's places, is ``private, no-store``.
  - Which regions: one row each however many places are in it, with their
    names; trips that day; no dropped pins; no other reader's places.
  - Each row's day: its danger and link, and why there is none, in words.
  - The first three A to Z and "Show all"; the full list by country.
  - The day: tomorrow's bulletin on today only, and the day the server chose
    in ``HX-Trigger``.
  - Following nothing, signed in and out, and a query count that does not
    grow with the list.
"""

from __future__ import annotations

import datetime
import json
import re
import uuid
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth.models import User
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.bulletins.models import RegionDayRating
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    ResortFactory,
    SubRegionFactory,
    TripFactory,
    UserFactory,
)
from tests.public.test_alert_pages import _publish

pytestmark = pytest.mark.django_db

URL = "/partials/avalanche-panel/"
TRACK_REGIONS = "apps.bulletins.services.alerts.track_regions"


def _day(offset: int = 0) -> datetime.date:
    """Return the local date ``offset`` days from today."""
    return timezone.localdate() + datetime.timedelta(days=offset)


@pytest.fixture
def user() -> User:
    """Return a signed-in reader with an account."""
    return AccountFactory.create().user


@pytest.fixture
def reader(client: Client, user: User) -> Client:
    """Return a client signed in as ``user``."""
    client.force_login(user)
    return client


def _follow(
    user: User,
    name: str,
    key: str = "",
    *,
    subdivision: str = "",
    country: str = "",
    day: datetime.date | None = None,
) -> Any:
    """Follow a region called ``name``, rated ``key`` on ``day`` if given."""
    kwargs: dict[str, Any] = {"name": name}
    if country:
        kwargs["subregion"] = SubRegionFactory.create(
            major=MajorRegionFactory.create(country=country)
        )
    region = MicroRegionFactory.create(**kwargs)
    FavouriteFactory.create(user=user, region=region, region_pin=True)
    if key:
        _publish(region, day or _day(), key)
    if subdivision:
        RegionDayRating.objects.filter(region=region).update(
            max_subdivision=subdivision
        )
    return region


def _get(client: Client, day: datetime.date | None = None) -> str:
    """Return the panel's body as the script asks for it."""
    url = f"{URL}?d={day.isoformat()}" if day else URL
    response = client.get(url, HTTP_HX_REQUEST="true")
    assert response.status_code == 200
    return str(response.content.decode())


def _text(html: str) -> str:
    """Return the words in ``html``, one space between them."""
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def _rows(html: str) -> list[str]:
    """Return every region row in ``html``, as markup."""
    return re.findall(r'<a[^>]*data-panel-open="region".*?</a>', html, re.S)


class TestGuards:
    """Who may ask, and what may keep the answer."""

    def test_a_plain_request_is_refused(self, client: Client) -> None:
        """The fragment is not a page."""
        assert client.get(URL).status_code == 400

    @pytest.mark.parametrize("day", ["tomorrow", "2026-13-01"])
    def test_a_malformed_day_is_refused(self, client: Client, day: str) -> None:
        """A day that is no date is a 400."""
        response = client.get(f"{URL}?d={day}", HTTP_HX_REQUEST="true")
        assert response.status_code == 400

    def test_no_cache_keeps_it(self, reader: Client) -> None:
        """The answer names the reader's places."""
        response = reader.get(URL, HTTP_HX_REQUEST="true")
        assert "no-store" in response["Cache-Control"]
        assert "private" in response["Cache-Control"]


class TestWhichRegions:
    """One row per region, for the places the reader follows."""

    def test_two_resorts_in_one_region_are_one_row(
        self, reader: Client, user: User
    ) -> None:
        """They share a bulletin, so the row carries both names."""
        region = MicroRegionFactory.create(name="Martigny-Verbier")
        for name in ("Verbier", "La Tzoumaz"):
            FavouriteFactory.create(
                user=user, resort=ResortFactory.create(name=name, region=region)
            )
        (row,) = _rows(_get(reader))
        assert "Martigny-Verbier" in row
        assert "La Tzoumaz, Verbier" in _text(row)

    def test_a_region_pin_adds_no_second_name(self, reader: Client, user: User) -> None:
        """The row is already the region."""
        _follow(user, "Arolla", "low")
        (row,) = _rows(_get(reader))
        assert _text(row).count("Arolla") == 1

    def test_a_resort_named_as_its_region_adds_no_second_name(
        self, reader: Client, user: User
    ) -> None:
        """Whatever the hyphen: Saas-Fee is in Saas Fee."""
        region = MicroRegionFactory.create(name="Saas Fee")
        FavouriteFactory.create(
            user=user, resort=ResortFactory.create(name="Saas-Fee", region=region)
        )
        (row,) = _rows(_get(reader))
        assert "Saas-Fee" not in _text(row)

    def test_a_trip_across_two_regions_is_named_in_both(
        self, reader: Client, user: User
    ) -> None:
        """Each region the trip crosses that day is a row."""
        regions = [
            MicroRegionFactory.create(name=name) for name in ("Bagnes", "Arolla")
        ]
        TripFactory.create(created_by=user, date=_day(), name="Loop")
        with patch(TRACK_REGIONS, return_value=regions):
            rows = [_text(row) for row in _rows(_get(reader, _day()))]
            other_day = _rows(_get(reader, _day(1)))
        assert [row.split()[-1] for row in rows] == ["Loop", "Loop"]
        assert ["Arolla" in rows[0], "Bagnes" in rows[1]] == [True, True]
        assert other_day == []

    def test_a_dropped_pin_adds_none(self, reader: Client, user: User) -> None:
        """As on Today, which lists no bulletin for a pin."""
        FavouriteFactory.create(user=user)
        assert _rows(_get(reader)) == []

    def test_another_readers_places_are_not_shown(self, reader: Client) -> None:
        """The rows are the reader's own."""
        _follow(AccountFactory.create().user, "Davos", "high")
        assert "Davos" not in _get(reader)


class TestARow:
    """What a region's row says for the day."""

    def test_it_says_the_danger_and_opens_the_bulletin(
        self, reader: Client, user: User
    ) -> None:
        """The level is in words too, and the link is for the map's day."""
        region = _follow(user, "Arolla", "considerable", subdivision="+")
        (row,) = _rows(_get(reader, _day()))
        assert re.search(r"Danger\s+Considerable\s+\+", _text(row))
        assert f'data-panel-id="{region.region_id}"' in row
        assert f'href="{region.get_absolute_url(_day())}"' in row

    @pytest.mark.parametrize(
        ("offset", "words"),
        [
            (0, "No bulletin for this day."),
            (-3, "No bulletin for this day."),
            (1, "{weekday}'s bulletin isn't out yet."),
        ],
    )
    def test_no_bulletin_says_so(
        self, reader: Client, user: User, offset: int, words: str
    ) -> None:
        """A region with no bulletin never reads as low danger."""
        _follow(user, "Arolla")
        day = _day(offset)
        (row,) = _rows(_get(reader, day))
        text = _text(row).replace("&#x27;", "'")
        assert words.format(weekday=day.strftime("%A")) in text
        assert "Danger" not in text

    def test_a_bulletin_with_no_rating_says_so(
        self, reader: Client, user: User
    ) -> None:
        """The provider published, and gave no level."""
        _follow(user, "Arolla", "no_rating")
        assert "No danger rating" in _text(_get(reader))


class TestTheList:
    """Every region, under a reveal that starts open."""

    def test_every_region_shows_a_to_z(self, reader: Client, user: User) -> None:
        """However many there are, and whatever the danger (SNOW-1766)."""
        for name, key in (
            ("Zermatt", "high"),
            ("arolla", "low"),
            ("Davos", "considerable"),
            ("Bagnes", "low"),
            ("Conthey", "moderate"),
        ):
            _follow(user, name, key, country="CH")
        html = _get(reader)
        names = [_text(row).split("Danger")[0].split()[-1] for row in _rows(html)]
        assert names == ["arolla", "Bagnes", "Conthey", "Davos", "Zermatt"]
        assert re.search(
            r'<details[^>]*data-panel-reveal="regions"[^>]*\sopen\s*>', html
        )
        assert "Show all" not in html
        assert "Highest" not in _text(html)

    def test_several_countries_are_headed_released_first(
        self, reader: Client, user: User
    ) -> None:
        """As Today heads its sections, each region once."""
        _follow(user, "Arolla", country="FR")
        for name in ("Bagnes", "Conthey", "Davos"):
            _follow(user, name, "low", country="CH")
        html = _get(reader)
        assert re.findall(r'data-country="(\w+)"', html) == ["CH", "FR"]
        assert "Switzerland" in _text(html)
        assert "not yet available" in _text(html)
        assert len(_rows(html)) == 4
        # The reveal has no one country to say it of.
        assert "today-section-status" not in html.split("</summary>")[0]

    def test_one_country_has_its_release_on_the_reveal(
        self, reader: Client, user: User
    ) -> None:
        """Who released the bulletin, and when, beside the title and only there."""
        _follow(user, "Arolla", "low", country="CH")
        html = _get(reader)
        assert re.search(r"Your regions SLF · released \d\d:\d\d", _text(html))
        assert "Switzerland" not in _text(html)
        assert html.count("today-section-status") == 1


class TestTheDay:
    """Which day it is for, and the way to tomorrow's."""

    def test_tomorrows_bulletin_is_offered_on_today(
        self, reader: Client, user: User
    ) -> None:
        """Once any listed region has it, and from today only."""
        region = _follow(user, "Arolla", "low")
        _follow(user, "Bagnes", "low")
        assert "avalanche-next-day" not in _get(reader)
        _publish(region, _day(1), "high")
        assert f'data-panel-go-to="{_day(1).isoformat()}"' in _get(reader)
        assert "avalanche-next-day" not in _get(reader, _day(-1))
        assert "avalanche-next-day" not in _get(reader, _day(1))

    def test_asked_for_no_day_it_answers_today_and_names_it(
        self, reader: Client, user: User
    ) -> None:
        """How an alert opens it: the date row goes to the server's today."""
        _follow(user, "Arolla", "low")
        response = reader.get(URL, HTTP_HX_REQUEST="true")
        assert json.loads(response["HX-Trigger"]) == {
            "snowdesk:today-shown": {"date": _day().isoformat()}
        }
        asked = reader.get(f"{URL}?d={_day()}", HTTP_HX_REQUEST="true")
        assert "HX-Trigger" not in asked
        assert f'data-panel-key="avalanche-panel:{_day()}"' in asked.content.decode()


class TestFollowingNothing:
    """The panel says how to start."""

    def test_signed_in(self, reader: Client) -> None:
        """How to follow a region, and no link."""
        html = _get(reader)
        assert "avalanche-regions-none" in html
        assert "Sign in" not in html

    def test_signed_out(self, client: Client) -> None:
        """The same, and alerts for signing in, which comes back here."""
        html = _get(client)
        assert "Tap a region or a resort on the map, then its star" in _text(html)
        assert "Sign in for alerts about your regions" in _text(html)
        assert "next=/map/%3Ftab%3Davalanche" in html


def test_the_queries_do_not_grow_with_the_list(reader: Client, user: User) -> None:
    """Twenty regions cost what two do."""

    def count() -> int:
        """Return the queries one answer takes."""
        with CaptureQueriesContext(
            connection,
        ) as queries:
            _get(reader)
        return len(queries)

    for n in range(2):
        _follow(user, f"Region {n}", "low")
    few = count()
    for n in range(2, 20):
        _follow(user, f"Region {n}", "low")
    assert count() == few


class TestADevicesRegions:
    """SNOW-1760: a guest's saves are on their device, which posts them."""

    @staticmethod
    def _post(client: Client, *refs: tuple[str, str | None]) -> str:
        """Post saves as static/js/device_saves.js does, and return the body."""
        rows = [
            {"id": str(uuid.uuid4()), "kind": kind, "ref": ref} for kind, ref in refs
        ]
        response = client.post(URL, {"saves": json.dumps(rows)}, HTTP_HX_REQUEST="true")
        assert response.status_code == 200
        assert "no-store" in response["Cache-Control"]
        return str(response.content.decode())

    def test_a_region_and_a_resorts(self, client: Client) -> None:
        """Rated as an account's, and a village in neither."""
        owner = UserFactory.create()
        region = _follow(owner, "Arolla", "high")
        resort = ResortFactory.create(
            name="Verbier",
            region=MicroRegionFactory.create(name="Martigny"),
            geocoded=True,
        )
        FavouriteFactory.create(user=owner, resort=resort)
        village = LocationFactory.create(place=True, name="Trient")
        account = Client()
        account.force_login(owner)

        html = self._post(
            client,
            ("region", region.region_id),
            ("resort", resort.slug),
            ("place", village.short_id),
        )

        assert _rows(html) == _rows(_get(account))
        assert ["Arolla" in _rows(html)[0], "Martigny" in _rows(html)[1]] == [True] * 2
        assert "Trient" not in html
        assert "Sign in for alerts about your regions" in _text(html)

    def test_an_account_keeps_its_own_and_its_trips(
        self, reader: Client, user: User
    ) -> None:
        """What a signed-in reader posts is not looked at."""
        _follow(user, "Arolla")
        other = MicroRegionFactory.create(name="Zinal")
        html = self._post(reader, ("region", other.region_id))
        assert _rows(html) == _rows(_get(reader))
        assert "Arolla" in _rows(html)[0]
        assert "avalanche-alerts-signin" not in html
