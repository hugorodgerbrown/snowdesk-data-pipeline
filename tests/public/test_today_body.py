"""
tests/public/test_today_body.py — What Today shows (SNOW-1507).

Covers ``apps.public.today_body.build_today_body``, which the Today page and
the map's Today card both render:
  - the shown-day rule: as_of until any followed place has the next day's
    bulletin, then the next day; ``"today"`` and ``"next"`` pick one;
  - the cards: one per followed place A–Z, with level (sub-level as the
    provider sent it), move, problems and provenance; a waiting card; a trip card linking to its trip; today's
    trip kept, labelled, on tomorrow;
  - signed out: no cards, the signed-out body;
  - the sections (SNOW-1621): one per country, released first in release
    order, waiting A–Z after, Austria and Italy apart, a partly released
    country released, a cross-border trip in each, the reader's clock;
  - the snow strip (SNOW-1574): on every card, with a bulletin or waiting,
    read at each card's own centroid in one batched Weather query, the same
    on the page and over the map, its past days labelled "forecast", and
    the new snow line left as it was.
And the map's fragment, ``public:today_sheet_partial``: HTMX only, the
sign-in prompt for a visitor, the page's own cards for a day, the shown day
in ``HX-Trigger`` when the server chose it, and the in-map links.
"""

from __future__ import annotations

import datetime
import json
import re
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import pytest
from django.contrib.auth.models import AnonymousUser
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from freezegun import freeze_time

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.public.today_body import TodayBody, build_today_body
from apps.weather.models import Weather
from tests.factories import (
    AccountFactory,
    FavouriteFactory,
    LocationFactory,
    MajorRegionFactory,
    MicroRegionFactory,
    SubRegionFactory,
    TripFactory,
    WeatherFactory,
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
    """Return each card's markup, in order, from its header on."""
    return content.split('data-testid="today-card"')[1:]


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


def _title(content: str) -> str:
    """Return the card's title template, spaces collapsed, or ""."""
    found = re.search(
        r"<template data-today-head>(.*?)</template>", content, flags=re.S
    )
    return " ".join(found.group(1).split()) if found else ""


def _picks(content: str) -> list[tuple[str, bool]]:
    """Return the day dropdown's items: (day, checked) each."""
    return [
        (day, checked == "true")
        for checked, day in re.findall(
            r'aria-checked="(true|false)"\s+data-today-day="([^"]+)"', content
        )
    ]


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

    def test_the_title_names_the_cards_day(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """Today and its date; another day is its date alone."""
        client.force_login(account.user)
        title = _title(_sheet(client).content.decode())
        today_label = date_format(_today(), "D j M")
        assert re.search(
            rf"Today</span> <span[^>]*text-text-2[^>]*>{today_label}<", title
        )
        past = _today() - datetime.timedelta(days=5)
        title = _title(_sheet(client, f"?d={past.isoformat()}").content.decode())
        assert date_format(past, "D j M") in title
        assert "Today" not in title and "Yesterday" not in title

    def test_yesterday_is_named(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """The day before today reads "Yesterday", with its date."""
        yesterday = _today() - datetime.timedelta(days=1)
        client.force_login(account.user)
        title = _title(_sheet(client, f"?d={yesterday.isoformat()}").content.decode())
        assert "Yesterday" in title and date_format(yesterday, "D j M") in title

    def test_a_visitor_has_no_title(self, client: Client, db: Any) -> None:
        """The sign-in prompt is for no day: the header stays "Today"."""
        assert "data-today-head" not in _sheet(client).content.decode()

    def test_a_bad_day_is_404(self, client: Client, account: Any) -> None:
        """A malformed ?d= is not a day."""
        client.force_login(account.user)
        assert _sheet(client, "?d=soon").status_code == 404

    def test_opens_on_today_once_tomorrow_is_out(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """Without ?d=, today, named in HX-Trigger, with a day dropdown."""
        _publish(region, _tomorrow(), "high")
        client.force_login(account.user)
        response = _sheet(client)
        trigger = json.loads(response["HX-Trigger"])
        assert trigger == {"snowdesk:today-shown": {"date": _today().isoformat()}}
        content = response.content.decode()
        assert "Considerable · up from Moderate" in content
        assert _picks(content) == [
            (_today().isoformat(), True),
            (_tomorrow().isoformat(), False),
        ]
        assert 'aria-haspopup="menu"' in _title(content)

    def test_tomorrow_reads_tomorrow(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """?d= tomorrow: tomorrow's cards, titled Tomorrow, checked."""
        _publish(region, _tomorrow(), "high")
        client.force_login(account.user)
        content = _sheet(client, f"?d={_tomorrow().isoformat()}").content.decode()
        assert "High · up from Considerable" in content
        assert "Tomorrow</span>" in _title(content)
        assert _picks(content) == [
            (_today().isoformat(), False),
            (_tomorrow().isoformat(), True),
        ]

    def test_no_dropdown_before_tomorrow_is_out(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """Tomorrow has no bulletin yet: a plain title, nothing to pick."""
        client.force_login(account.user)
        content = _sheet(client).content.decode()
        assert _picks(content) == []
        assert "aria-haspopup" not in _title(content)

    def test_no_dropdown_on_another_day(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """A past day is the date row's alone."""
        _publish(region, _tomorrow(), "high")
        yesterday = _today() - datetime.timedelta(days=1)
        client.force_login(account.user)
        assert (
            _picks(_sheet(client, f"?d={yesterday.isoformat()}").content.decode()) == []
        )

    @pytest.mark.parametrize(
        ("page", "sheet"),
        [
            ("/today/?day=today", ""),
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

    def test_the_link_onward_opens_the_region_in_place(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """In the card, the link onward opens the region's sheet; the page's does not."""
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


def _with_snow(region: Any, past_cm: float, today_cm: float = 0.0) -> Any:
    """Give ``region`` a centroid with ``past_cm`` on each of the last 7 days."""
    location = LocationFactory.create()
    region.centroid_location = location
    region.save()
    for offset in range(1, 8):
        WeatherFactory.create(
            location=location,
            observed_on=_today() - datetime.timedelta(days=offset),
            snowfall_sum=past_cm,
        )
    WeatherFactory.create(
        location=location, observed_on=_today(), snowfall_sum=today_cm
    )
    return location


def _strip(content: str) -> str:
    """Return the first snow strip's markup, spaces collapsed."""
    section = content.split('data-testid="snow-strip"')[1].split("</section>")[0]
    return " ".join(section.split())


def _weather_queries(context: CaptureQueriesContext) -> int:
    """Return how many captured queries read the Weather table."""
    table = Weather._meta.db_table
    return sum(f'FROM "{table}"' in q["sql"] for q in context.captured_queries)


class TestSnowStrip:
    """The last week of snowfall, on every card (SNOW-1574)."""

    @pytest.fixture(autouse=True)
    def _at_midday_utc(self) -> Iterator[None]:
        """
        Run each test at midday UTC today.

        The strip reads the Alpine local date (``local_today``) and these
        tests seed and assert with ``timezone.localdate()``, which is UTC.
        Between 23:00 and 00:00 UTC the two disagree by a day. Autouse, so it
        is in place before the fixtures that publish bulletins.
        """
        midday = timezone.now().replace(hour=12, minute=0, second=0, microsecond=0)
        with freeze_time(midday):
            yield

    def test_on_a_card_with_a_bulletin(self, region: Any, account: Any) -> None:
        """Seven days of 2 cm: snowy, 14 cm over the week."""
        _with_snow(region, 2.0)
        (card,) = build_today_body(account.user, _today(), "today").rows
        strip = card["snow_strip"]
        assert strip.state == "snowy"
        assert strip.total_7d == 14
        assert len(strip.days) == 11

    def test_on_a_card_still_waiting(self, region: Any, account: Any) -> None:
        """Tomorrow's bulletin is not out: the strip still shows, on today."""
        _with_snow(region, 0.0)
        (card,) = build_today_body(account.user, _today(), "next").rows
        assert card["rating"] is None
        assert card["snow_strip"].state == "no_snow"
        assert card["snow_strip"].days[7].date == _today()

    def test_no_centroid_is_no_data(self, region: Any, account: Any) -> None:
        """A region with no centroid location: no snowfall figures."""
        (card,) = build_today_body(account.user, _today(), "today").rows
        assert card["snow_strip"].state == "no_data"

    def test_each_region_of_a_trip_reads_its_own_centroid(self, db: Any) -> None:
        """A trip over two regions: two cards, two strips."""
        first = MicroRegionFactory.create(name="Arolla")
        second = MicroRegionFactory.create(name="Zinal")
        _with_snow(first, 1.0)
        _with_snow(second, 3.0)
        account = AccountFactory.create()
        TripFactory.create(created_by=account.user, date=_today(), name="Haute Route")
        with patch(
            "apps.bulletins.services.alerts.track_regions",
            return_value=[first, second],
        ):
            rows = build_today_body(account.user, _today(), "today").rows
        totals = {r["label"]: r["snow_strip"].total_7d for r in rows}
        assert totals == {"Haute Route · Arolla": 7, "Haute Route · Zinal": 21}

    @pytest.mark.parametrize("cards", [1, 5])
    def test_one_weather_query_for_every_card(self, db: Any, cards: int) -> None:
        """The strip adds exactly one Weather query, whatever the card count."""
        account = AccountFactory.create()
        for n in range(cards):
            region = MicroRegionFactory.create(name=f"Region {n}")
            _publish(region, _today(), "considerable")
            _with_snow(region, 2.0)
            FavouriteFactory.create(user=account.user, region=region, region_pin=True)
        with patch("apps.public.today_body._snow_rows", return_value={}):
            with CaptureQueriesContext(connection) as baseline:
                build_today_body(account.user, _today(), "today")
        with CaptureQueriesContext(connection) as with_strip:
            body = build_today_body(account.user, _today(), "today")
        assert len(body.rows) == cards
        assert all(r["snow_strip"].total_7d == 14 for r in body.rows)
        assert _weather_queries(with_strip) == _weather_queries(baseline) + 1
        assert len(with_strip.captured_queries) == len(baseline.captured_queries) + 1

    def test_the_page_and_the_map_draw_the_same_strip(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """One body, two containers: the same strip in both."""
        _with_snow(region, 4.0)
        client.force_login(account.user)
        on_page = client.get("/today/?day=today").content.decode()
        in_sheet = _sheet(client, f"?d={_today().isoformat()}").content.decode()
        assert _strip(on_page) == _strip(in_sheet)
        assert "28 cm last 7 days" in _strip(on_page)

    def test_past_days_are_labelled_forecast(
        self, client: Client, region: Any, account: Any
    ) -> None:
        """Until station readings arrive the past days are the forecast."""
        _with_snow(region, 4.0)
        client.force_login(account.user)
        strip = _strip(client.get("/today/?day=today").content.decode())
        assert re.search(r'data-testid="snow-strip-forecast"\s*>\s*forecast\s*<', strip)
        assert strip.count("(forecast)") == 7

    def test_the_new_snow_line_is_unchanged(self, region: Any, account: Any) -> None:
        """Today's forecast still reads as its own line."""
        _with_snow(region, 2.0, today_cm=20.0)
        (card,) = build_today_body(account.user, _today(), "today").rows
        assert card["new_snow"] == "20 cm new snow forecast."


def _region_in(country: str, name: str, n: int = 1) -> Any:
    """Return a region in ``country``, under its own major and sub-region."""
    major = MajorRegionFactory.create(prefix=f"{country}-{n}", country=country)
    sub = SubRegionFactory.create(prefix=f"{country}-{n}1", major=major)
    return MicroRegionFactory.create(
        region_id=f"{country}-{n}1-0{n}", name=name, subregion=sub
    )


def _release(
    region: Any, day: datetime.date, source: str, at: datetime.datetime
) -> None:
    """Publish ``region``'s bulletin for ``day`` from ``source`` at ``at``."""
    _publish(region, day, "moderate")
    rating = RegionDayRating.objects.select_related("source_bulletin").get(
        region=region, date=day
    )
    bulletin = rating.source_bulletin
    assert bulletin is not None
    Bulletin.objects.filter(pk=bulletin.pk).update(source=source, issued_at=at)


def _pin(account: Any, *regions: Any) -> None:
    """Pin every region for ``account``."""
    for region in regions:
        FavouriteFactory.create(user=account.user, region=region, region_pin=True)


@pytest.mark.django_db
class TestSections:
    """SNOW-1621: Today's cards, grouped by country."""

    def _at(self, hour: int) -> datetime.datetime:
        """Return today at ``hour`` UTC."""
        return datetime.datetime.combine(
            _today(), datetime.time(hour), tzinfo=datetime.UTC
        )

    def test_released_first_by_release_then_waiting_a_to_z(self) -> None:
        """Released countries in release order; waiting ones A–Z after."""
        ch = _region_in("CH", "Verbier")
        fr = _region_in("FR", "Chamonix")
        at = _region_in("AT", "Sölden")
        it = _region_in("IT", "Selva")
        _release(fr, _today(), "METEOFRANCE", self._at(9))
        _release(ch, _today(), "SLF", self._at(7))
        account = AccountFactory.create()
        _pin(account, ch, fr, at, it)
        body = build_today_body(account.user, _today(), "today")
        assert [s.country for s in body.sections] == ["CH", "FR", "AT", "IT"]
        assert [s.waiting for s in body.sections] == [False, False, True, True]
        assert body.sections[0].provider == "SLF"
        assert body.sections[2].provider == ""

    def test_austria_and_italy_apart_for_one_albina_release(self) -> None:
        """One ALBINA release fills two sections, one per country."""
        at = _region_in("AT", "Sölden")
        it = _region_in("IT", "Selva")
        for region in (at, it):
            _release(region, _today(), "ALBINA", self._at(16))
        account = AccountFactory.create()
        _pin(account, at, it)
        body = build_today_body(account.user, _today(), "today")
        assert [(s.country, s.provider) for s in body.sections] == [
            ("AT", "ALBINA"),
            ("IT", "ALBINA"),
        ]

    def test_a_partly_released_country_is_released(self) -> None:
        """One card out makes the country released; the other still waits."""
        out = _region_in("CH", "Verbier", 1)
        waiting = _region_in("CH", "Arolla", 2)
        _release(out, _tomorrow(), "SLF", self._at(16))
        account = AccountFactory.create()
        _pin(account, out, waiting)
        (section,) = build_today_body(account.user, _today(), "next").sections
        assert not section.waiting
        assert [r["label"] for r in section.rows] == ["Arolla", "Verbier"]
        assert "isn't out yet" in section.rows[0]["missing"]

    def test_a_trip_crossing_two_countries_is_in_both(self) -> None:
        """A trip over CH and FR has a card in each country's section."""
        ch = _region_in("CH", "Verbier")
        fr = _region_in("FR", "Chamonix")
        account = AccountFactory.create()
        trip = TripFactory.create(
            created_by=account.user, date=_today(), name="Haute Route"
        )
        with patch(
            "apps.bulletins.services.alerts.track_regions", return_value=[fr, ch]
        ):
            body = build_today_body(account.user, _today(), "today")
        # Both wait, so A–Z by name: France before Switzerland.
        assert [s.country for s in body.sections] == ["FR", "CH"]
        assert [[r["label"] for r in s.rows] for s in body.sections] == [
            [f"{trip.name} · Chamonix"],
            [f"{trip.name} · Verbier"],
        ]

    def test_release_time_in_the_readers_zone(self) -> None:
        """The heading's time is the account's zone; Alps time with none saved."""
        ch = _region_in("CH", "Verbier")
        _release(ch, _today(), "SLF", self._at(16))
        london = AccountFactory.create(time_zone="Europe/London")
        unset = AccountFactory.create(time_zone="")
        _pin(london, ch)
        _pin(unset, ch)
        (section,) = build_today_body(london.user, _today(), "today").sections
        assert section.released == "16:00"
        (section,) = build_today_body(unset.user, _today(), "today").sections
        assert section.released == "17:00"

    def test_card_count_totals_every_section(self) -> None:
        """``card_count`` counts the cards of every section."""
        account = AccountFactory.create()
        _pin(account, _region_in("CH", "Verbier"), _region_in("FR", "Chamonix"))
        body = build_today_body(account.user, _today(), "today")
        assert body.card_count == 2
        assert len(body.rows) == 2
        assert "2 cards in 2 sections" in str(body)
