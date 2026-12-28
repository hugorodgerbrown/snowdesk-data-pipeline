"""
tests/map/test_weather_panel.py — the phone's Weather panel body
(apps.map.weather_panel, SNOW-1750).

Covers:
  - The guards: a plain GET and a malformed ``?d=`` are a 400, and the
    answer, which names the reader's places, is ``private, no-store``.
  - The line saying which days the weather points cover, on a day outside
    them.
  - Across the Alps: open until a place is followed; four days round the
    map's day, moved along at either end; the map's day marked; a past day
    labelled; a day the run does not reach, and no run at all; no snow told
    apart from no data; the wind in words; the full forecast's link only for
    a reader who can open it.
  - Your places: each kind of place, what each row opens and says, a place
    with no forecast, A to Z whatever the snow, the first three and "Show
    all", other readers' places never shown, and a query count that does not
    grow with the list.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import uuid
from collections.abc import Iterator
from typing import Any
from unittest import mock

import pytest
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import connection
from django.test import Client
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone
from waffle.testutils import override_flag

from apps.favourites.models import Favourite
from apps.locations.models import Location
from apps.map import weather_panel
from apps.regions.models import Resort
from apps.weather.services.climate_bands import BAND_NAMES, BANDS, NORTH, SOUTH
from apps.weather_site.services.story import BandStory, DaySummary, Story, Wind
from tests.factories import (
    FavouriteFactory,
    LocationFactory,
    MicroRegionFactory,
    ResortFactory,
    ResortLocationFactory,
    UserFactory,
    WeatherFactory,
)

pytestmark = pytest.mark.django_db

URL = "/partials/weather-panel/"


def _summary(day: dt.date, top: float | None) -> DaySummary:
    """Return a band's summary for ``day`` with this top tenth of new snow."""
    return DaySummary(
        day=day,
        points=10,
        snow_mid=top,
        snow_top=top,
        freezing_m=None,
        temperature_c=None,
        gust_kmh=None,
        rain_share=0.0,
    )


def _story(
    snow: dict[str, dict[int, float | None]] | None = None, wind: Wind | None = None
) -> Story:
    """Return today's run, two past days before it, with snow by band and offset."""
    today = timezone.localdate()
    days = [today + dt.timedelta(days=n) for n in range(7)]
    past = [today - dt.timedelta(days=2), today - dt.timedelta(days=1)]
    shown = [*past, *days]
    return Story(
        run=today,
        runs=[today],
        days=days,
        past=past,
        points={},
        snow={},
        wind=dict.fromkeys(shown, wind) if wind else {},
        bands=[
            BandStory(
                band=band,
                name=BAND_NAMES[band],
                days=[
                    _summary(
                        day, (snow or {}).get(band, {}).get((day - today).days, 0.0)
                    )
                    for day in shown
                ],
            )
            for band in BANDS
        ],
    )


@pytest.fixture(autouse=True)
def story() -> Iterator[mock.Mock]:
    """Give the panel a run to tell; a test sets ``return_value`` for another."""
    cache.clear()
    with mock.patch.object(weather_panel, "cached_story") as patched:
        patched.return_value = _story(wind=Wind(direction_deg=315.0, speed_kmh=45.0))
        yield patched


@pytest.fixture
def user() -> User:
    """Return a signed-in reader."""
    return UserFactory.create()


@pytest.fixture
def reader(client: Client, user: User) -> Client:
    """Return a client signed in as ``user``."""
    client.force_login(user)
    return client


def _day(offset: int) -> dt.date:
    """Return the day ``offset`` days from today."""
    return timezone.localdate() + dt.timedelta(days=offset)


def _get(client: Client, day: dt.date | None = None) -> str:
    """Return the panel's body as the script asks for it."""
    url = f"{URL}?d={day.isoformat()}" if day else URL
    response = client.get(url, HTTP_HX_REQUEST="true")
    assert response.status_code == 200
    return str(response.content.decode())


def _text(markup: str) -> str:
    """Return ``markup``'s text, tags dropped and whitespace collapsed."""
    return " ".join(re.sub(r"<[^>]+>", " ", markup).split())


def _rows(content: str) -> list[str]:
    """Return each place's list item, in order."""
    start = content.find('data-testid="weather-places"')
    if start == -1:
        return []
    block = content[start : content.index("</ul>", start)]
    return re.findall(r"<li\b.*?</li>", block, re.S)


def _alps(content: str) -> str:
    """Return the Across the Alps ``<details>``."""
    match = re.search(r"<details.*?</details>", content, re.S)
    assert match is not None
    return match.group(0)


def _follow(
    user: User, name: str, snow: float | None = 0.0, **weather: Any
) -> Favourite:
    """Save a resort for ``user``, with weather of its own today."""
    location = LocationFactory.create(
        latitude=46.0 + Location.objects.count() * 0.05, elevation_m=1500.0
    )
    resort = ResortFactory.create(name=name, location=location)
    ResortLocationFactory.create(resort=resort, location=location)
    WeatherFactory.create(location=location, snowfall_sum=snow, **weather)
    return FavouriteFactory.create(user=user, resort=resort, location=None)


class TestGuards:
    """Who may ask, and what may keep the answer."""

    def test_the_route(self) -> None:
        """The path the script asks and the service worker never stores."""
        assert reverse("public:weather_panel_partial") == URL

    def test_a_plain_request_is_refused(self, client: Client) -> None:
        """The fragment is HTMX's alone."""
        assert client.get(URL).status_code == 400

    def test_a_malformed_day_is_refused(self, client: Client) -> None:
        """A bad ``?d=`` is a 400, never today's answer."""
        response = client.get(f"{URL}?d=tomorrow", HTTP_HX_REQUEST="true")
        assert response.status_code == 400

    def test_nothing_keeps_it(self, client: Client) -> None:
        """It names the reader's places."""
        response = client.get(URL, HTTP_HX_REQUEST="true")
        assert response["Cache-Control"] == "private, no-store"


class TestWeatherPoints:
    """The line naming the days the map's points cover."""

    @pytest.mark.parametrize("offset", [0, 6])
    def test_a_covered_day_says_nothing(self, client: Client, offset: int) -> None:
        """Today to six days ahead is what the layer draws."""
        assert "weather-points-window" not in _get(client, _day(offset))

    @pytest.mark.parametrize("offset", [-1, 7])
    def test_another_day_says_which_are(self, client: Client, offset: int) -> None:
        """A day outside the points' window names the window."""
        content = _get(client, _day(offset))
        first, last = (f"{d:%a} {d.day} {d:%b}" for d in (_day(0), _day(6)))
        assert f"Weather points cover {first} to {last}." in _text(content)


class TestAcrossTheAlps:
    """The Alpine forecast."""

    def test_open_with_no_place(self, reader: Client) -> None:
        """It is what a new reader sees first."""
        assert re.search(r"<details[^>]*\sopen\b", _get(reader))

    def test_shut_once_a_place_is_followed(self, reader: Client, user: User) -> None:
        """One row, with the wind on it."""
        _follow(user, "Verbier")
        content = _get(reader)
        assert not re.search(r"<details[^>]*\sopen\b", content)
        summary = content[content.index("<summary") : content.index("</summary>")]
        assert "Northwesterly winds at 3,000 m" in summary

    def test_open_with_only_a_region_followed(self, reader: Client, user: User) -> None:
        """A region is Avalanche's, and no place."""
        FavouriteFactory.create(
            user=user, region=MicroRegionFactory.create(), location=None, resort=None
        )
        content = _get(reader)
        assert re.search(r"<details[^>]*\sopen\b", content)
        assert _rows(content) == []

    @pytest.mark.parametrize(
        ("offset", "first"), [(-2, -2), (-1, -2), (0, -1), (3, 2), (5, 3), (6, 3)]
    )
    def test_four_days_round_the_maps(
        self, client: Client, offset: int, first: int
    ) -> None:
        """One day before and two after, moved along at either end."""
        head = _alps(_get(client, _day(offset))).split("</thead>")[0]
        days = re.findall(r">\s*(\w{3} \d+)\s*</th>", head)
        assert days == [f"{d:%a} {d.day}" for d in (_day(first + n) for n in range(4))]

    def test_the_maps_day_is_marked(self, client: Client) -> None:
        """Its heading and its cell in each band."""
        alps = _alps(_get(client))
        assert alps.count("data-shown ") + alps.count("data-shown\n") >= 4
        marked = re.findall(r'aria-current="date"\s*>\s*([^<]+?)\s*<', alps)
        assert marked == [f"{_day(0):%a} {_day(0).day}"]

    def test_a_past_day_is_labelled(self, client: Client) -> None:
        """What the model said, not what is to come."""
        assert "What happened, per the model" in _get(client, _day(-1))
        assert "What happened, per the model" not in _get(client)

    def test_no_snow_and_no_data_differ(self, client: Client, story: mock.Mock) -> None:
        """A dot named "No snow", a dash named "No data"."""
        story.return_value = _story({NORTH: {0: 12.0}, SOUTH: {0: None}})
        alps = _alps(_get(client))
        assert alps.count('data-snow-level="no_data"') == 1
        assert 'aria-label="No data"' in alps
        assert 'aria-label="No snow"' in alps
        assert 'data-snow-level="moderate"' in alps

    @pytest.mark.parametrize("offset", [-3, 7])
    def test_a_day_the_run_does_not_reach(self, client: Client, offset: int) -> None:
        """It says so and leads back to today."""
        alps = _alps(_get(client, _day(offset)))
        assert "There is no Alpine forecast for this day." in alps
        assert f'data-panel-go-to="{_day(0).isoformat()}"' in alps
        assert "<table" not in alps

    def test_no_run_at_all(self, client: Client, story: mock.Mock) -> None:
        """Today says so with nowhere to lead back to."""
        story.return_value = Story(
            run=None, runs=[], days=[], points={}, snow={}, bands=[]
        )
        alps = _alps(_get(client))
        assert "There is no Alpine forecast for this day." in alps
        assert "data-panel-go-to" not in alps

    @pytest.mark.parametrize(
        ("wind", "line"),
        [
            (None, ""),
            (Wind(0.0, 30.0), "Northerly winds at 3,000 m"),
            (Wind(350.0, 30.0), "Northerly winds at 3,000 m"),
            (Wind(46.0, 30.0), "Northeasterly winds at 3,000 m"),
            (Wind(180.0, 30.0), "Southerly winds at 3,000 m"),
            (Wind(270.0, 30.0), "Westerly winds at 3,000 m"),
            (Wind(270.0, 9.9), "Light winds at 3,000 m"),
            (Wind(270.0, 30.0, steadiness=0.3), "Variable winds at 3,000 m"),
        ],
    )
    def test_the_wind_in_words(self, wind: Wind | None, line: str) -> None:
        """A direction only where the forecast has one to give."""
        assert weather_panel.wind_line(wind) == line

    def test_the_full_forecast_needs_the_page(
        self, client: Client, settings: Any
    ) -> None:
        """The link is there only where, and for whom, the page would open."""
        settings.WEATHER_SITE_AT_PATH = True
        with override_flag("weather_page", active=False):
            assert "Full Alpine forecast" not in _get(client)
        with override_flag("weather_page", active=True):
            assert 'href="/weather/"' in _get(client)
            settings.WEATHER_SITE_AT_PATH = False
            assert "Full Alpine forecast" not in _get(client)


class TestYourPlaces:
    """The followed places."""

    def test_nothing_followed(self, reader: Client) -> None:
        """It says how to follow one."""
        content = _get(reader)
        assert _rows(content) == []
        assert "Tap a resort or a village on the map, then its star" in content
        assert "Sign in" not in content

    def test_signed_out(self, client: Client) -> None:
        """The same: a guest's star works too (SNOW-1760)."""
        content = _get(client)
        assert "Tap a resort or a village on the map, then its star" in content
        assert "Sign in" not in content

    def test_a_resort(self, reader: Client, user: User) -> None:
        """Its height, sky, high and new snow, and a link the map opens."""
        saved = _follow(
            user, "Verbier", snow=14.2, weather_code=75, temperature_2m_max=-1.2
        )
        assert saved.resort is not None
        (row,) = _rows(_get(reader))
        assert _text(row) == "Verbier 1,500 m -1° 14 cm"
        assert 'data-panel-open="resort"' in row
        assert f'data-panel-id="{saved.resort.slug}"' in row
        assert f'href="{saved.resort.get_absolute_url()}"' in row
        assert 'alt="Heavy snow"' in row

    def test_a_village(self, reader: Client, user: User) -> None:
        """A listed place opens by its short id."""
        village = LocationFactory.create(
            name="Evolène", listed=True, elevation_m=1371.0
        )
        FavouriteFactory.create(
            user=user, location=village, resort=None, region=MicroRegionFactory.create()
        )
        (row,) = _rows(_get(reader))
        assert "Evolène 1,371 m" in _text(row)
        assert 'data-panel-open="place"' in row
        assert f'data-panel-id="{village.short_id}"' in row

    def test_a_dropped_pin_borrows_the_nearest_point(
        self, reader: Client, user: User
    ) -> None:
        """It has no page, so its row is a button the script answers."""
        near = ResortFactory.create(location=LocationFactory.create(latitude=46.1))
        assert near.location is not None
        WeatherFactory.create(
            location=near.location, snowfall_sum=6.0, temperature_2m_max=-4.0
        )
        pin = FavouriteFactory.create(
            user=user,
            name="Hut",
            resort=None,
            location=LocationFactory.create(
                latitude=46.12, longitude=7.4, elevation_m=2600.0
            ),
        )
        (row,) = _rows(_get(reader))
        assert _text(row) == "Hut 2,600 m -4° 6 cm"
        assert f'data-weather-pin="{pin.uuid}"' in row
        assert 'data-lat="46.120000"' in row
        assert "href" not in row

    def test_a_place_with_no_forecast(self, reader: Client, user: User) -> None:
        """It stays in the list and says so."""
        _follow(user, "Verbier")
        (row,) = _rows(_get(reader, _day(-5)))
        assert _text(row) == "Verbier 1,500 m No forecast"

    def test_a_missing_figure_is_not_zero(self, reader: Client, user: User) -> None:
        """Unknown snow is a dash named "No data"; none is 0 cm."""
        _follow(user, "Arosa", snow=0.0)
        _follow(user, "Verbier", snow=None)
        none, unknown = _rows(_get(reader))
        assert "0 cm" in _text(none)
        assert "cm" not in _text(unknown)
        assert "No data" in _text(unknown)

    def test_a_to_z_whatever_the_snow(self, reader: Client, user: User) -> None:
        """A place stays where it was yesterday; an unnamed pin is last."""
        FavouriteFactory.create(user=user, name="", resort=None)
        for name, snow in (("Zermatt", 40.0), ("andermatt", 0.0), ("Engelberg", 22.0)):
            _follow(user, name, snow=snow)
        names = [_text(row).split()[0] for row in _rows(_get(reader))]
        assert names == ["andermatt", "Engelberg", "Zermatt", "Unnamed"]

    def test_three_places_show_with_nothing_more(
        self, reader: Client, user: User
    ) -> None:
        """Three fit, so there is no row to show more."""
        for name in ("Arosa", "Davos", "Verbier"):
            _follow(user, name)
        content = _get(reader)
        assert "data-panel-show-all" not in content
        assert all("data-panel-view" not in row for row in _rows(content))

    def test_more_than_three_fold(self, reader: Client, user: User) -> None:
        """The rest are in the full list, and the snowiest is named."""
        for name, snow in (("A", 1.0), ("B", 2.0), ("C", 0.0), ("D", 22.4), ("E", 3.0)):
            _follow(user, name, snow=snow)
        content = _get(reader)
        folded = ['data-panel-view="all" hidden' in row for row in _rows(content)]
        assert folded == [False, False, False, True, True]
        assert "Show all 5 places" in _text(content)
        assert "Most snow: D 22 cm" in _text(content)

    def test_no_snowiest_without_snow(self, reader: Client, user: User) -> None:
        """Under a centimetre anywhere names nobody."""
        for name in "ABCD":
            _follow(user, name, snow=0.4)
        content = _get(reader)
        assert "Show all 4 places" in _text(content)
        assert "Most:" not in content

    def test_a_tie_names_the_first(self, reader: Client, user: User) -> None:
        """Equal most snow goes to the first in the list's own order."""
        for name, snow in (("D", 9.0), ("C", 1.0), ("B", 9.0), ("A", 2.0)):
            _follow(user, name, snow=snow)
        assert "Most snow: B 9 cm" in _text(_get(reader))

    def test_an_unnamed_pin_can_be_the_snowiest(
        self, reader: Client, user: User
    ) -> None:
        """Called what its row calls it, and listed last."""
        for name in "ABC":
            _follow(user, name, snow=1.0)
        pin = _follow(user, "Z", snow=30.0)
        assert pin.resort is not None
        pin.location, pin.resort, pin.name = pin.resort.location, None, ""
        pin.save()
        content = _get(reader)
        assert "Most snow: Unnamed pin 30 cm" in _text(content)
        assert "Unnamed pin" in _rows(content)[-1]

    def test_a_retired_resort_is_a_pin(self, reader: Client, user: User) -> None:
        """Its page is gone, so its row links to none."""
        saved = _follow(user, "Verbier")
        assert saved.resort is not None and saved.resort.location is not None
        saved.location = saved.resort.location
        saved.name = "Verbier"
        saved.save()
        saved.resort.retired_at = timezone.now()
        saved.resort.retired_reason = Resort.RetiredReason.CLOSED
        saved.resort.save()
        (row,) = _rows(_get(reader))
        assert "href" not in row
        assert f'data-weather-pin="{saved.uuid}"' in row

    def test_only_the_readers_own(self, reader: Client, user: User) -> None:
        """Another reader's places are never in it."""
        _follow(UserFactory.create(), "Zermatt")
        _follow(user, "Verbier")
        content = _get(reader)
        assert "Verbier" in content
        assert "Zermatt" not in content

    def test_the_queries_do_not_grow(self, reader: Client, user: User) -> None:
        """Twenty places cost what two do, promoted villages among them."""

        def follow(n: int) -> None:
            _follow(user, f"Resort {n}")
            village = LocationFactory.create(name=f"Village {n}", listed=True)
            FavouriteFactory.create(user=user, location=village, resort=None)
            ResortFactory.create(name=f"Was a village {n}", location=village)

        def count() -> int:
            with CaptureQueriesContext(
                connection,
            ) as queries:
                _get(reader)
            return len(queries)

        for n in range(2):
            follow(n)
        assert "Was a village 1" in _get(reader)
        count()
        two = count()
        for n in range(2, 20):
            follow(n)
        assert count() == two


class TestADevicesPlaces:
    """SNOW-1760: a guest's saves are on their device, which posts them."""

    @staticmethod
    def _post(client: Client, saves: str) -> Any:
        """Post saves as static/js/device_saves.js does."""
        return client.post(URL, {"saves": saves}, HTTP_HX_REQUEST="true")

    @staticmethod
    def _save(slug: str | None) -> str:
        """Return the payload of one saved resort."""
        row = {"id": str(uuid.uuid4()), "kind": "resort", "ref": slug}
        return json.dumps([row])

    def test_a_guests_places_are_an_accounts(self, client: Client) -> None:
        """The same row, and "Across the Alps" folded above it."""
        other = UserFactory.create()
        saved = _follow(other, "Verbier", snow=14.2, weather_code=75)
        assert saved.resort is not None
        account = Client()
        account.force_login(other)

        response = self._post(client, self._save(saved.resort.slug))

        content = response.content.decode()
        assert _rows(content) == _rows(_get(account))
        assert "Verbier" in _rows(content)[0]
        assert "no-store" in response["Cache-Control"]

    def test_an_accounts_own_are_read_here(self, reader: Client, user: User) -> None:
        """What a signed-in reader posts is not looked at."""
        _follow(user, "Verbier")
        other = _follow(UserFactory.create(), "Zinal")
        assert other.resort is not None
        for saves in (self._save(other.resort.slug), "nope"):
            (row,) = _rows(self._post(reader, saves).content.decode())
            assert "Verbier" in row

    def test_what_cannot_be_read(self, client: Client) -> None:
        """A 400, as the Places list gives."""
        assert self._post(client, "nope").status_code == 400
