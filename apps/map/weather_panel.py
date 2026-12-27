"""
apps/map/weather_panel.py — the body of the phone's Weather panel (SNOW-1750).

The Weather tab of the phone's bar by subject (SNOW-1754) opens a panel over
the map. Its switch is part of the page; the rest is this fragment, for the
day the map is showing (``?d=``), which ``static/js/weather_panel.js`` asks
for as the panel opens and again as the day changes:

  - WEATHER POINTS. On a day the map's points do not cover, one line says
    which days they do.
  - ACROSS THE ALPS. The weather page's own run (``cached_story``) and
    thresholds (``snowfall.table``): the prevailing wind in words, and four
    days of snow levels round the map's day for the Northern, Inner and
    Southern Alps. Open until the reader follows a place, then one row that
    opens it (Hugo, 27 Dec 2026).
  - YOUR PLACES. Each saved resort, village and dropped pin with its height,
    sky, high and new snow for the day, A to Z and never by weather, so a
    place stays where it was yesterday. The first three show, and "Show all"
    opens the rest in the same panel. A followed region is not a place: it
    is Avalanche's.

A place's weather is the curated forecast point nearest it
(``nearest_forecasts``), read in a fixed number of queries however many
places there are. Its details name the point.

The fragment holds one reader's places, so it is ``private, no-store``.
"""

from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass, field, replace
from typing import Any

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.core.decorators import require_htmx
from apps.favourites.device import device_ratelimit, posted_favourites
from apps.favourites.models import Favourite
from apps.favourites.today import place_states
from apps.locations.models import Location
from apps.map.place_sheet import _target_date
from apps.public.map_shared import weather_page_open
from apps.regions.models import Resort
from apps.weather.models import Weather
from apps.weather.services.fetch import FORECAST_DAYS
from apps.weather.services.nearest import nearest_forecasts
from apps.weather.services.snow_strip import NEW_SNOW_MIN_CM
from apps.weather.services.weather_display import build_point_forecast_panel
from apps.weather_site.services import snowfall
from apps.weather_site.services.story import Story, Wind, cached_story

logger = logging.getLogger(__name__)

# The Alpine table shows this many days, the first of them the day before
# the map's.
ALPS_DAYS = 4
ALPS_DAYS_BEFORE = 1

# How many places the panel's first view lists before "Show all".
FIRST_PLACES = 3

# Under this the wind is called light, whatever its direction.
LIGHT_WIND_KMH = 10.0
# Under this (``Wind.steadiness``) the points blow every way, and the mean's
# direction is nobody's.
STEADY_FROM = 0.5


@dataclass(frozen=True)
class AlpsForecast:
    """Across the Alps, for one day.

    Attributes:
        covered: Whether the run says anything about the day. False leaves
            only the message and the way back to today.
        wind_line: The day's prevailing wind in words, or "".
        table: The snow levels, four days round the map's, or None.
        past: Whether the day is before the run, told by its last forecast.

    """

    covered: bool
    wind_line: str = ""
    table: snowfall.SnowfallTable | None = None
    past: bool = False


@dataclass(frozen=True)
class PlaceRow:
    """One followed place, with its weather for the day.

    Attributes:
        kind: ``resort``, ``place`` (a village) or ``pin``.
        name: Its name; "" for an unnamed pin.
        open_id: What the map opens it by: a slug, a short id or the pin's
            uuid.
        url: Its own page; "" for a pin, which has none.
        point: Its ``(latitude, longitude)``, or None when not known.
        height_m: Its height in metres, or None when not known.
        day: The day's weather at the forecast point nearest it, or None.

    """

    kind: str
    name: str
    open_id: str
    url: str
    point: tuple[float, float] | None
    height_m: float | None
    day: dict[str, Any] | None = None

    @property
    def snow_cm(self) -> float | None:
        """Return the day's new snow in cm, or None when unknown."""
        return self.day["snowfall_sum"] if self.day else None


@dataclass(frozen=True)
class FollowedPlaces:
    """Your places, for one day.

    Attributes:
        rows: Every followed place, A to Z.
        snowiest: The place with the most new snow, or None when none has
            enough to speak of.

    """

    rows: list[PlaceRow] = field(default_factory=list)
    snowiest: PlaceRow | None = None

    @property
    def has_more(self) -> bool:
        """Return whether the first view leaves any place out."""
        return len(self.rows) > FIRST_PLACES


def wind_line(wind: Wind | None) -> str:
    """Return a day's prevailing wind as a line of words.

    Args:
        wind: The day's wind, or None when the run has none.

    Returns:
        "Northwesterly winds at 3,000 m"; "Light" or "Variable" where a
        direction would claim more than the forecast does; "" for None.

    """
    if wind is None:
        return ""
    if wind.speed_kmh < LIGHT_WIND_KMH:
        return _("Light winds at 3,000 m")
    if wind.steadiness < STEADY_FROM:
        return _("Variable winds at 3,000 m")
    lines = (
        _("Northerly winds at 3,000 m"),
        _("Northeasterly winds at 3,000 m"),
        _("Easterly winds at 3,000 m"),
        _("Southeasterly winds at 3,000 m"),
        _("Southerly winds at 3,000 m"),
        _("Southwesterly winds at 3,000 m"),
        _("Westerly winds at 3,000 m"),
        _("Northwesterly winds at 3,000 m"),
    )
    return lines[round((wind.direction_deg % 360) / 45) % 8]


def _window(days: list[datetime.date], day: datetime.date) -> slice:
    """Return the four days round ``day``, moved along at either end."""
    first = days.index(day) - ALPS_DAYS_BEFORE
    first = max(0, min(first, len(days) - ALPS_DAYS))
    return slice(first, first + ALPS_DAYS)


def build_alps(story: Story, day: datetime.date) -> AlpsForecast:
    """Build Across the Alps from the weather page's run.

    Args:
        story: The latest complete run (``cached_story()``).
        day: The day the map is showing.

    Returns:
        The day's wind and four days of snow, or an uncovered forecast when
        the run does not reach the day, or there is no run.

    """
    days = story.shown_days
    if story.run is None or day not in days:
        return AlpsForecast(covered=False)
    whole = snowfall.table(story, day)
    shown = _window(days, day)
    return AlpsForecast(
        covered=True,
        wind_line=wind_line(story.wind.get(day)),
        table=snowfall.SnowfallTable(
            days=whole.days[shown],
            rows=[
                snowfall.Row(
                    band=row.band,
                    name=row.name,
                    short=row.short,
                    cells=row.cells[shown],
                )
                for row in whole.rows
            ],
        ),
        past=day in story.past,
    )


def _resort_row(resort: Resort) -> PlaceRow:
    """Return a saved resort's row."""
    location = resort.location
    return PlaceRow(
        kind="resort",
        name=resort.name,
        open_id=resort.slug or "",
        url=resort.get_absolute_url() if resort.slug else "",
        point=resort.pin_coordinates,
        height_m=location.elevation_m if location is not None else None,
    )


def _location_row(favourite: Favourite, location: Location, kind: str) -> PlaceRow:
    """Return the row of a saved village, or of a dropped pin."""
    village = kind == "place"
    return PlaceRow(
        kind=kind,
        name=(location.name or favourite.name) if village else favourite.name,
        open_id=location.short_id if village else str(favourite.uuid),
        url=location.get_absolute_url() if village else "",
        point=(location.latitude, location.longitude),
        height_m=location.elevation_m,
    )


def _place_row(
    favourite: Favourite, states: dict[int, Resort | None]
) -> PlaceRow | None:
    """Return a favourite's row, or None when it is a region.

    The kinds are the Saved list's (``apps.favourites.today``): a village a
    resort has since been created at is that resort, and a retired resort is
    a pin.

    Args:
        favourite: The favourite, its relations joined.
        states: ``place_states`` for the reader's favourites.

    """
    if favourite.pk in states:
        resort = states[favourite.pk]
        if resort is not None:
            return _resort_row(resort)
        if favourite.location is not None:
            return _location_row(favourite, favourite.location, "place")
    if favourite.resort is not None and not favourite.is_retired_resort:
        return _resort_row(favourite.resort)
    if favourite.location is not None:
        return _location_row(favourite, favourite.location, "pin")
    return None


def _name_key(row: PlaceRow) -> tuple[bool, str, str]:
    """Order rows by name, an unnamed pin after the named ones."""
    return (not row.name, row.name.casefold(), row.open_id)


def _with_weather(rows: list[PlaceRow], day: datetime.date) -> list[PlaceRow]:
    """Return the rows with the day's weather at the point nearest each."""
    points = {
        index: row.point for index, row in enumerate(rows) if row.point is not None
    }
    forecasts = nearest_forecasts(points, day)
    return [
        replace(row, day=_day_of(forecasts[index].row)) if index in forecasts else row
        for index, row in enumerate(rows)
    ]


def _day_of(weather: Weather) -> dict[str, Any] | None:
    """Return one row's own day, as every outlook draws a day."""
    panel = build_point_forecast_panel(weather, [])
    return dict(panel["days"][0]) if panel else None


def _followed(user: Any) -> list[Favourite]:
    """Return an account's favourites, every relation a row reads joined."""
    if not user.is_authenticated:
        return []
    return list(
        Favourite.objects.for_user(user).select_related(
            "location", "resort__location", "resort__region", "region"
        )
    )


def build_followed_places(
    favourites: list[Favourite], day: datetime.date
) -> FollowedPlaces:
    """Build Your places: the reader's places with the day's weather.

    Args:
        favourites: The reader's, an account's or a guest's
            (``apps.favourites.device``).
        day: The day the map is showing.

    Returns:
        Every followed place by name, and the one with the most new snow.
        The query count does not grow with the list.

    """
    states = place_states(favourites)
    found = [_place_row(favourite, states) for favourite in favourites]
    rows = sorted((row for row in found if row is not None), key=_name_key)
    if not rows:
        return FollowedPlaces()
    rows = _with_weather(rows, day)
    # max() keeps the first of equals, so a tie goes to A before B.
    snowiest = max(rows, key=lambda row: row.snow_cm or 0.0)
    return FollowedPlaces(
        rows=rows,
        snowiest=snowiest if (snowiest.snow_cm or 0.0) >= NEW_SNOW_MIN_CM else None,
    )


def _weather_page_url(request: HttpRequest) -> str:
    """Return the full Alpine forecast's address, or "" when it would not open.

    The page has a URL conf of its own (``apps/weather_site/urls.py``), served
    at ``/weather/`` only where ``WEATHER_SITE_AT_PATH`` is on, so its name is
    looked up there and not in this site's.
    """
    if not (settings.WEATHER_SITE_AT_PATH and weather_page_open(request)):
        return ""
    return reverse("weather_page", urlconf="apps.weather_site.prefixed_urls")


@require_htmx
@require_http_methods(["GET", "POST"])
@device_ratelimit
def weather_panel_partial(request: HttpRequest) -> HttpResponse:
    """Render the Weather panel's body for the day the map is showing.

    Args:
        request: The incoming HTMX request; ``?d=`` is the day, today when
            it is absent. A guest's device posts its saves (SNOW-1760); an
            account's are read here and a body is ignored.

    Returns:
        ``public/partials/_weather_panel_body.html``, ``private, no-store``;
        400 for a malformed day or saves, 429 past a guest's rate limit.

    """
    favourites: list[Favourite] | HttpResponse = _followed(request.user)
    if request.method == "POST" and not request.user.is_authenticated:
        favourites = posted_favourites(request)
    if isinstance(favourites, HttpResponse):
        return favourites
    day = _target_date(request)
    if day is None:
        return JsonResponse({"error": "bad_date"}, status=400)
    today = timezone.localdate()
    points_until = today + datetime.timedelta(days=FORECAST_DAYS - 1)
    response = render(
        request,
        "public/partials/_weather_panel_body.html",
        {
            "day": day,
            "today": today,
            "points_until": points_until,
            "points_cover_day": today <= day <= points_until,
            "alps": build_alps(cached_story(), day),
            "places": build_followed_places(favourites, day),
            "first_places": FIRST_PLACES,
            "weather_page_url": _weather_page_url(request),
        },
    )
    patch_cache_control(response, private=True, no_store=True)
    return response
