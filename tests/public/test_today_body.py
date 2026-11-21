"""
tests/public/test_today_body.py — What Today shows (SNOW-1507).

Covers ``apps.public.today_body.build_today_body``, which the Today page and
the map's Today card both render:
  - the shown-day rule: as_of until any followed place has the next day's
    bulletin, then the next day; ``"today"`` and ``"next"`` pick one;
  - the cards: one per followed place A–Z, with level (sub-level as the
    provider sent it), move, problems and provenance; a waiting card; a trip card linking to its trip; today's
    trip kept, labelled, on tomorrow;
  - signed out: no cards, the signed-out body.
And the map's fragment, ``public:today_sheet_partial``: HTMX only, the
sign-in prompt for a visitor, the page's own cards for a day, the shown day
in ``HX-Trigger`` when the server chose it, and the in-map links.
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth.models import AnonymousUser
from django.test import Client
from django.urls import reverse
from django.utils import timezone

from apps.public.today_body import TodayBody, build_today_body
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    MicroRegionFactory,
    TripFactory,
)
from tests.public.test_alert_pages import _publish

SHEET_URL = "/partials/today/"


def _today() -> datetime.date:
    """Return the local date."""
    return timezone.localdate()


def _tomorrow() -> datetime.date:
    """Return the local date after today."""
    return _today() + datetime.timedelta(days=1)


@pytest.fixture()
def region(db: Any) -> Any:
    """Return a region rated moderate yesterday and considerable today."""
    region = MicroRegionFactory.create(name="Martigny-Verbier")
    _publish(region, _today() - datetime.timedelta(days=1), "moderate")
    _publish(region, _today(), "considerable")
    return region


@pytest.fixture()
def account(region: Any) -> Any:
    """Return an account that pins ``region``."""
    account = AccountFactory.create()
    FavouriteFactory.create(user=account.user, region=region, region_pin=True)
    return account


def _sheet(client: Client, query: str = "") -> Any:
    """Return the Today card's fragment response."""
    return client.get(f"{SHEET_URL}{query}", HTTP_HX_REQUEST="true")


def _cards(content: str) -> list[str]:
    """Return each card's markup, in order."""
    return content.split('data-testid="alerts-day-row"')[1:]


class TestShownDay:
    """The day the cards are for."""

    def test_today_before_the_release(self, account: Any) -> None:
        """No bulletin for tomorrow: today, and nothing next."""
        body = build_today_body(account.user, _today(), None)
        assert body.shown == _today()
        assert body.has_next is False
        assert body.rows[0]["level"] == "Considerable"

    def test_tomorrow_after_the_release(self, region: Any, account: Any) -> None:
        """Tomorrow's bulletin is out: the rule moves on to it."""
        _publish(region, _tomorrow(), "high")
        body = build_today_body(account.user, _today(), None)
        assert body.shown == _tomorrow() == body.next_day
        assert body.has_next is True
        assert body.rows[0]["level"] == "High"

    def test_a_choice_picks_the_day(self, region: Any, account: Any) -> None:
        """A choice of today or next overrides the rule either way."""
        _publish(region, _tomorrow(), "high")
        assert build_today_body(account.user, _today(), "today").shown == _today()
        assert build_today_body(account.user, _today(), "next").shown == _tomorrow()

    def test_heading_names_the_day(self, account: Any) -> None:
        """The heading is the shown day in full."""
        body = build_today_body(account.user, _today(), None)
        assert _today().strftime("%A") in body.heading
        assert "cards" in str(body)


class TestCards:
    """What each card carries."""

    def test_a_card_carries_the_bulletin(self, region: Any, account: Any) -> None:
        """Level and move, problems, provenance, the map link and region id."""
        (card,) = build_today_body(account.user, _today(), "today").rows
        assert card["trend"] == "up from Moderate"
        assert card["problems"][0]["name"] == "Wind slab"
        assert card["provenance"].startswith("SLF · released")
        assert card["region_id"] == region.region_id
        assert card["url"] == f"/map/?d={_today().isoformat()}#{region.region_id}"
        assert card["trip_url"] == ""

    @pytest.mark.parametrize(
        ("subdivision", "shown"), [("=", "="), ("+", "+"), ("-", "-"), (None, "")]
    )
    def test_the_tile_shows_the_sub_level_as_sent(
        self, db: Any, subdivision: str | None, shown: str
    ) -> None:
        """SLF's "=" reads "3=", never folded into a bare "3" (Hugo, 2026-11-18)."""
        region = MicroRegionFactory.create(name="Arolla")
        _publish(region, _today(), "considerable", subdivision=subdivision)
        account = AccountFactory.create()
        FavouriteFactory.create(user=account.user, region=region, region_pin=True)
        (card,) = build_today_body(account.user, _today(), "today").rows
        assert card["rating"] == {
            "max_rating": "considerable",
            "max_subdivision": shown,
        }

    def test_a_place_still_waiting(self, account: Any) -> None:
        """Tomorrow with no bulletin: the card waits for it."""
        (card,) = build_today_body(account.user, _today(), "next").rows
        assert card["rating"] is None
        assert "isn't out yet" in card["missing"]

    def test_cards_are_a_to_z(self, region: Any, account: Any) -> None:
        """Two places: in name order."""
        FavouriteFactory.create(
            user=account.user,
            region=MicroRegionFactory.create(name="Arolla"),
            region_pin=True,
        )
        labels = [
            r["label"] for r in build_today_body(account.user, _today(), None).rows
        ]
        assert labels == ["Arolla", "Martigny-Verbier"]

    def test_a_trip_card_links_its_trip(self, region: Any, db: Any) -> None:
        """A saved trip on the day is a card that opens the trip."""
        account = AccountFactory.create()
        trip = TripFactory.create(created_by=account.user, date=_today(), name="Loop")
        with patch(
            "apps.bulletins.services.alerts.track_regions", return_value=[region]
        ):
            (card,) = build_today_body(account.user, _today(), "today").rows
        assert card["label"] == "Loop"
        assert card["trip_url"] == f"/trips/{trip.uuid}/"

    def test_todays_trip_stays_on_tomorrow(self, region: Any, db: Any) -> None:
        """On tomorrow, today's trip keeps a card labelled with its day."""
        account = AccountFactory.create()
        TripFactory.create(created_by=account.user, date=_today(), name="Mont Fort")
        with patch(
            "apps.bulletins.services.alerts.track_regions", return_value=[region]
        ):
            (card,) = build_today_body(account.user, _today(), "next").rows
        assert card["label"] == f"Mont Fort · {_today().strftime('%A')}"


class TestSignedOut:
    """A visitor has no cards."""

    def test_signed_out(self, db: Any) -> None:
        """The signed-out body, on as_of, headed Today."""
        body = build_today_body(AnonymousUser(), _today(), None)
        assert body == TodayBody(signed_in=False, as_of=_today(), shown=_today())
        assert body.heading == "Today"
        assert "signed out" in body.to_string()


class TestSheetFragment:
    """public:today_sheet_partial, the map's Today card."""

    def test_route(self) -> None:
        """Routed under the public app's partials/ prefix."""
        assert reverse("public:today_sheet_partial") == SHEET_URL

    def test_htmx_only(self, client: Client, db: Any) -> None:
        """A plain request is refused."""
        assert client.get(SHEET_URL).status_code == 400

    def test_signed_out_is_the_sign_in_prompt(self, client: Client, db: Any) -> None:
        """200, the page's prompt, Sign in back to the map's Today card."""
        response = _sheet(client)
        assert response.status_code == 200
        content = response.content.decode()
        assert 'data-testid="today-signed-out"' in content
        assert "/account/sign-in/?next=/map/%3Fpanel%3Dtoday" in content
        assert 'data-action="dismiss"' in content
        assert "HX-Trigger" not in response

    def test_the_cards_for_a_day(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """?d= picks the day; no HX-Trigger, the map chose it."""
        client.force_login(account.user)
        response = _sheet(client, f"?d={_today().isoformat()}")
        content = response.content.decode()
        assert len(_cards(content)) == 1
        assert "Considerable · up from Moderate" in content
        assert f'data-today-date="{_today().isoformat()}"' in content
        assert "HX-Trigger" not in response
        assert "no-store" in response["Cache-Control"]

    def test_a_past_day(self, client: Client, region: Any, account: Any) -> None:
        """A day before today reads as the page taking it as today."""
        yesterday = _today() - datetime.timedelta(days=1)
        client.force_login(account.user)
        content = _sheet(client, f"?d={yesterday.isoformat()}").content.decode()
        assert "Moderate" in content
        assert f'data-today-date="{yesterday.isoformat()}"' in content

    def test_a_bad_day_is_404(self, client: Client, account: Any) -> None:
        """A malformed ?d= is not a day."""
        client.force_login(account.user)
        assert _sheet(client, "?d=soon").status_code == 404

    def test_the_server_names_the_alerts_day(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """Without ?d=, the rule's day, named in HX-Trigger."""
        _publish(region, _tomorrow(), "high")
        client.force_login(account.user)
        response = _sheet(client)
        trigger = json.loads(response["HX-Trigger"])
        assert trigger == {"snowdesk:today-shown": {"date": _tomorrow().isoformat()}}
        assert "High · up from Considerable" in response.content.decode()

    @pytest.mark.parametrize(
        ("page", "sheet"),
        [
            ("/today/", ""),
            ("/today/?day=next", "?d={tomorrow}"),
            ("/today/?day=today", "?d={today}"),
            ("/today/{yesterday}/", "?d={yesterday}"),
        ],
    )
    def test_same_cards_as_the_page(
        self, client: Client, region: Any, page: str, sheet: str
    ) -> None:
        """One user, one day: the card shows the page's cards, trip included."""
        account = AccountFactory.create()
        FavouriteFactory.create(user=account.user, region=region, region_pin=True)
        TripFactory.create(created_by=account.user, date=_today(), name="Mont Fort")
        _publish(region, _tomorrow(), "high")
        days = {
            "today": _today().isoformat(),
            "tomorrow": _tomorrow().isoformat(),
            "yesterday": (_today() - datetime.timedelta(days=1)).isoformat(),
        }
        client.force_login(account.user)
        with patch(
            "apps.bulletins.services.alerts.track_regions", return_value=[region]
        ):
            on_page = client.get(page.format(**days)).content.decode()
            in_sheet = _sheet(client, sheet.format(**days)).content.decode()

        # Over the map the header also carries the in-place opener.
        def header(card: str) -> str:
            """Return a card's header, without the opener, spaces collapsed."""
            text = re.sub(r'data-panel-(?:open|id)="[^"]*"', "", card.split("</h2>")[0])
            return " ".join(text.split())

        page_cards = [header(c) for c in _cards(on_page)]
        sheet_cards = [header(c) for c in _cards(in_sheet)]
        assert page_cards and page_cards == sheet_cards

    def test_the_header_opens_the_region_in_place(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """In the card, the header opens the region's sheet; the page's does not."""
        client.force_login(account.user)
        content = _sheet(client, f"?d={_today().isoformat()}").content.decode()
        assert 'data-panel-open="region"' in content
        assert f'data-panel-id="{region.region_id}"' in content
        assert 'data-panel-key="today:' in content
        assert 'data-panel-label="Today"' in content
        page = client.get("/today/").content.decode()
        assert "data-panel-open" not in page

    def test_a_trip_card_keeps_its_trip_link(self, client: Client, region: Any) -> None:
        """A trip's card opens the trip, over the map too."""
        account = AccountFactory.create()
        trip = TripFactory.create(created_by=account.user, date=_today(), name="Loop")
        client.force_login(account.user)
        with patch(
            "apps.bulletins.services.alerts.track_regions", return_value=[region]
        ):
            content = _sheet(client, f"?d={_today().isoformat()}").content.decode()
        (card,) = _cards(content)
        assert f"/trips/{trip.uuid}/" in card
        assert f'href="/trips/{trip.uuid}/"' in card
        assert "Open the trip" not in card
        assert "data-panel-open" not in card
