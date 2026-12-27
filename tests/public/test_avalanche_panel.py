"""
tests/public/test_avalanche_panel.py — Your regions, in the phone's
Avalanche panel (apps.public.avalanche_panel, SNOW-1751).

Covers:
  - The guards: a plain GET and a malformed ``?d=`` are a 400, and the
    answer, which names the reader's places, is ``private, no-store``.
  - Which regions: one row each however many places are in it, with their
    names; trips that day; no dropped pins; no other reader's places.
  - Each row's day: its danger and link, and why there is none, in words.
  - The first three A to Z and "Show all", which names the highest danger;
    the full list by country.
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
from apps.public.avalanche_panel import build_followed_regions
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


def _first(html: str) -> str:
    """Return the first view's list."""
    match = re.search(r'data-testid="avalanche-first-regions".*?</ul>', html, re.S)
    return match.group(0) if match else ""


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


class TestTheLists:
    """The first three, and all of them."""

    def test_three_or_fewer_have_no_second_list(
        self, reader: Client, user: User
    ) -> None:
        """Every row is in the first view, A to Z whatever the danger."""
        for name, key in (("Zermatt", "high"), ("arolla", "low"), ("Bagnes", "low")):
            _follow(user, name, key)
        html = _get(reader)
        names = [_text(row).split("Danger")[0].split()[-1] for row in _rows(html)]
        assert names == ["arolla", "Bagnes", "Zermatt"]
        assert "data-panel-show-all" not in html

    def test_more_than_three_name_the_highest(self, reader: Client, user: User) -> None:
        """The row that opens the rest says where the danger is highest."""
        for name, key in (
            ("Arolla", "low"),
            ("Bagnes", "moderate"),
            ("Conthey", "low"),
            ("Davos", "high"),
        ):
            _follow(user, name, key)
        html = _get(reader)
        assert "Davos" not in _first(html)
        assert "Show all 4 regions" in _text(html)
        assert "Highest: Davos" in _text(html)
        assert len(_rows(html)) == 3 + 4

    @pytest.mark.parametrize(
        ("ratings", "highest"),
        [
            ([("low", ""), ("moderate", "="), ("moderate", "+"), ("low", "")], "C"),
            ([("low", ""), ("moderate", ""), ("moderate", "-"), ("low", "")], "B"),
            ([("low", ""), ("high", "="), ("high", "="), ("low", "")], "B"),
            ([("no_rating", ""), ("", ""), ("", ""), ("", "")], None),
        ],
        ids=["the sub-level counts", "none is equals", "a tie is A to Z", "none rated"],
    )
    def test_the_highest(
        self, user: User, ratings: list[tuple[str, str]], highest: str | None
    ) -> None:
        """Level, then sub-level, then the alphabet."""
        for name, (key, sub) in zip("ABCD", ratings, strict=True):
            _follow(user, name, key, subdivision=sub)
        found = build_followed_regions(user, _day(), _day()).highest
        assert (found["label"] if found else None) == highest

    def test_the_full_list_is_by_country_released_first(
        self, reader: Client, user: User
    ) -> None:
        """Headed as Today heads its sections."""
        _follow(user, "Arolla", country="FR")
        for name in ("Bagnes", "Conthey", "Davos"):
            _follow(user, name, "low", country="CH")
        html = _get(reader)
        assert re.findall(r'data-country="(\w+)"', html) == ["CH", "FR"]
        assert "not yet available" in _text(html)
        # The first view has no one country to say it of.
        first_view = html.split("avalanche-first-regions")[0]
        assert "today-section-status" not in first_view

    def test_one_countrys_release_heads_the_first_view(
        self, reader: Client, user: User
    ) -> None:
        """Who released the bulletin, and when, beside the title."""
        _follow(user, "Arolla", "low")
        assert re.search(r"Your regions SLF · released \d\d:\d\d", _text(_get(reader)))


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
