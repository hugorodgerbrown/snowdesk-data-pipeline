"""
apps/map/place_sheet.py — the body of the map's place sheet (SNOW-1100).

A tap on a resort pin or a saved pin opened a 320px MapLibre popup anchored
above it, which on a phone covered much of the ground around the place the
reader had asked about. On a phone the tap now opens ``#place-sheet``, a
sheet with the three detents SNOW-1097 gave
``includes/_overlay_sheet.html``, at PEEK. Since SNOW-1161 a resort opens
this sheet on a desktop too, as the inset panel with no detents
(``docs/decisions/the-map-opens-a-resort-in-the-sheet.md``), and since
SNOW-1519 so does a saved pin; the desktop popup is gone.

One fragment serves both kinds and all three detents. PEEK is one row for
both: the region's danger tile, the place's name over the region's code,
the level and the region's name, then the place's actions and ×. A
resort's action is its Save star; a saved pin's are the panel row's own
"…" menu (Share → Rename → Delete, the order every list keeps).

Under the peek row a RESORT shows the resort page's own body for the map's
day (SNOW-1164, ``bulletin_panels.build_resort_body`` and
``public/partials/_resort_body.html``), so on a phone the sheet at full
height is the page: the bulletin card, the day's problem cards, the
forecast, the season calendar and the facts. The sheet's own links
onward ("Read the bulletin", "View resort") went with it. A SAVED PIN
keeps its own: HALF the day's weather at the place and the link to its
forecast page, FULL the region's problems annotated against
the pin's altitude, then the day's bulletin and a saved resort's page.

SNOW-1395 adds a third kind: YOUR LOCATION, the sheet a tap on the map's
locate-me dot opens (``location_sheet_partial``). Its title is the ground
under the fix — height, aspect and slope band, read by
``apps.map.your_location`` — and under it the region's bulletin row for
the day, what the map paints there, and the day's weather borrowed from
the nearest curated point, as a saved pin's is.
The star saves the spot as a dropped pin. What the map paints there is, on
Swiss ground the SLABS model rates, its risk class and the four facts behind
it (SNOW-1721, ``track.slabs.ground_class``); in any other region, one warning
row when the fix stands in the day's problem terrain
(``apps.ingest.public.problems_at``). Both are the map layer's own test.

SNOW-1608 adds a fourth kind: a PLACE, a named village staff listed without
curating it into a resort (``place_sheet_partial``). Its header says
"Village", its name, and its region and country; under it a status ladder
(Located · Described · Curated resort, Located lit), the region's bulletin
row for the day, the day's weather borrowed from the nearest curated point,
and its facts, each with where it came from — "Not known yet" for what we do
not have. Once a resort is created at it, its sheet is the resort's.
SNOW-1610: readers suggest its facts (``PlaceSuggestions``); an open one is
shown tagged unchecked, a checked one lights Described.

SNOW-1750: a resort's, a village's and a saved pin's sheet carry the Today
card's snow strip, seven days back and three ahead of today, at the point
their weather is read from (a resort's: its snow week's lead point).

Every view reads the day the map is showing (``?d=``, today by default), as
the region sheet does, so a reader looking at a past day reads that day's
weather and rating. A saved pin with no rating for the day and no resort
page has nothing for FULL to reveal, and the fragment narrows its detents
to peek and half.
"""

from __future__ import annotations

import logging
from datetime import date
from typing import Any
from uuid import UUID

import waffle
from django.contrib.humanize.templatetags.humanize import intcomma
from django.db.models import Q
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.translation import gettext as _
from django.views.decorators.http import require_POST

from apps.accounts.identity import attest_principal
from apps.bulletins.models import RegionDayRating
from apps.bulletins.services.selection import select_bulletin_for_date
from apps.core.coordinates import parse_coordinates
from apps.core.decorators import require_htmx
from apps.favourites.device import device_ratelimit, posted_favourites
from apps.favourites.models import Favourite
from apps.favourites.relevance import annotate_problem_relevance
from apps.ingest.public import CoreZone, problems_at
from apps.locations.models import Location, PlaceSuggestion
from apps.locations.services.place_suggestions import (
    MAX_TEXT,
    WHOLE_NUMBER_RANGES,
    display_value,
)
from apps.locations.services.what3words import what3words_map_url
from apps.map.problem_terrain import bulletin_core_zone
from apps.map.region_sheet import CURRENT_DAY_MAX_AGE_S
from apps.map.your_location import STEEP_BAND, Ground, read_ground
from apps.public.bulletin_panels import (
    COUNTRY_NAMES,
    DANGER_PANEL_META,
    PROBLEM_LABELS,
    build_resort_body,
    problem_cards_for_bulletin,
    resort_own_points,
    week_point_name,
)
from apps.public.errors import error_response
from apps.regions.models import MicroRegion, Resort
from apps.regions.services.point_match import region_for_point
from apps.weather.services.nearest import nearest_forecast
from apps.weather.services.resort_weather_request import request_resort_weather
from apps.weather.services.snow_depth import resort_snow_depths
from apps.weather.services.snow_strip import (
    SnowStrip,
    build_snow_strip,
    local_today,
    strip_rows,
)
from apps.weather.services.snow_week import lead_index
from apps.weather.services.weather_display import (
    build_point_forecast_panel,
    build_weather_display,
)
from track.slabs import ground_class

logger = logging.getLogger(__name__)

FIELD_REMOVAL = PlaceSuggestion.FIELD.REMOVAL
STATUS_OPEN = PlaceSuggestion.STATUS.OPEN
STATUS_CHECKED = PlaceSuggestion.STATUS.CHECKED

# SNOW-1628: the header the service worker sends when it warms a sheet for a
# downloaded area (``sw.js`` ``WARM_REQUEST_HEADER``). A warm is not a reader
# opening the resort, so it requests no weather.
WARM_REQUEST_HEADER = "X-Snowdesk-Warm"


def _target_date(request: HttpRequest) -> date | None:
    """Return the day the map is showing, or None for a malformed ``?d=``.

    Args:
        request: The incoming request.

    Returns:
        The ``d`` query parameter as a date, today when it is absent, or
        None when it does not parse.

    """
    raw = request.GET.get("d")
    if not raw:
        return timezone.localdate()
    try:
        return date.fromisoformat(raw)
    except ValueError:
        return None


def _peek_context(region: MicroRegion | None, target_date: date) -> dict[str, Any]:
    """Build what the peek row says about the place's region on the day.

    Args:
        region: The region the place sits in, or None outside coverage.
        target_date: The day the map is showing.

    Returns:
        ``region``, ``day_rating`` (a RegionDayRating or None) and
        ``level_label`` (the level's name, or "").

    """
    day_rating = (
        RegionDayRating.objects.filter(region=region, date=target_date).first()
        if region is not None
        else None
    )
    level_meta = DANGER_PANEL_META.get(day_rating.max_rating) if day_rating else None
    return {
        "region": region,
        "day_rating": day_rating,
        "level_label": level_meta["label"] if level_meta else "",
    }


def _place_context(
    *,
    region: MicroRegion | None,
    location: Location | None,
    target_date: date,
    elevation: float | None,
    point: tuple[float, float] | None = None,
) -> dict[str, Any]:
    """Build what a saved pin or a fix says about its region and weather.

    Args:
        region: The region the place sits in, or None outside coverage.
        location: The place's own Location; its weather is borrowed from
            the curated point nearest it.
        target_date: The day the map is showing.
        elevation: The place's altitude, to judge each problem against; None
            leaves the problems unannotated, as the favourite card does for
            a place with no stated height.
        point: ``(latitude, longitude)`` for a place with no Location (a
            locate-me fix, SNOW-1395); a Location's own wins.

    Returns:
        The shared half of the template context, with the day's
        ``bulletin`` (or None) for a caller that reads more of it.

    """
    if location is not None:
        point = (location.latitude, location.longitude)
    problem_cards: list[dict[str, Any]] = []
    bulletin = None
    if region is not None:
        bulletin = select_bulletin_for_date(region, target_date)
        if bulletin is not None:
            cards = problem_cards_for_bulletin(bulletin)
            problem_cards = (
                annotate_problem_relevance(cards, elevation)
                if elevation is not None
                else cards
            )
    # A forward day has no row of its own: the fetch writes today's row and
    # carries the days after it in that row's ``forecast`` column, which is
    # what the map's weather layer draws from too. So a forward day reads
    # today's row, and the day itself is that row's matching forecast entry.
    #
    # The row is BORROWED (Hugo, 2026-10-28): a pin buys no fetch of its
    # own, so the sheet reads the curated point nearest it, at any
    # distance, and names it under the weather.
    today = timezone.localdate()
    row_date = min(target_date, today)
    source = (
        nearest_forecast(point[0], point[1], row_date) if point is not None else None
    )
    weather = source.row if source is not None else None
    now = timezone.now()
    # The week is on the forecast point's own page. "" for a location with
    # no short id (from before SNOW-797): it has no page yet, so
    # the sheet offers no link rather than a bare "?date=".
    base_url = source.location.get_absolute_url() if source is not None else ""
    forecast_panel = build_point_forecast_panel(weather)
    forward_day = None
    if forecast_panel is not None and target_date > today:
        forward_day = next(
            (day for day in forecast_panel["days"] if day["date"] == target_date),
            None,
        )
    weather_display = (
        build_weather_display(weather, now) if row_date == target_date else None
    )
    return {
        **_peek_context(region, target_date),
        "bulletin": bulletin,
        "target_date": target_date,
        "bulletin_url": region.get_absolute_url(target_date)
        if region is not None
        else "",
        "problem_cards": problem_cards,
        "location": location,
        "forecast_source": source,
        "weather_display": weather_display,
        "forward_day": forward_day,
        # The page opens a forward day inside today's row with that day
        # selected (SNOW-1105), so the link names the day itself.
        "forecast_url": f"{base_url}?date={target_date.isoformat()}"
        if base_url
        else "",
        # SNOW-1313: the point's short id rides on the link, so the map can
        # open its weather sheet in place (map_place_sheet.js) rather than
        # navigate — the sheet a download saved, readable offline.
        "forecast_short_id": source.location.short_id or ""
        if source is not None and base_url
        else "",
    }


def _snow_strip(location_id: int) -> SnowStrip | None:
    """Return a forecast point's snow strip, or None when it has no figures.

    Anchored on today whatever day the map shows, as every Today card's is.

    Args:
        location_id: The point's Location.

    """
    now = timezone.now()
    today = local_today(now)
    rows = strip_rows([location_id], today).get(location_id, [])
    strip = build_snow_strip(rows, today, now)
    # A new point has the days ahead before it has a past, and they are worth
    # drawing: ``state`` speaks for the past week alone.
    return strip if any(day.cm is not None for day in strip.days) else None


def _place_snow_strip(context: dict[str, Any]) -> SnowStrip | None:
    """Return the strip of the point a pin's or a village's weather is from.

    Args:
        context: ``_place_context``'s answer.

    """
    source = context["forecast_source"]
    return _snow_strip(source.location.pk) if source is not None else None


def _resort_snow_strip(resort: Resort, points: list[dict[str, Any]]) -> dict[str, Any]:
    """Return a resort's strip and the name of the point it is for.

    The point is the one the resort page's "Snow this week" leads with, so
    the sheet and the page never give two figures for one day.

    Args:
        resort: The resort.
        points: ``build_resort_body``'s ``forecast_points``.

    Returns:
        ``snow_strip`` (or None) and ``snow_strip_place``.

    """
    if not points:
        return {"snow_strip": None, "snow_strip_place": ""}
    lead = points[lead_index([(p["role"], p["elevation_m"]) for p in points])]
    name = week_point_name(resort, lead)
    height = lead["elevation_m"]
    return {
        "snow_strip": _snow_strip(lead["location_id"]),
        "snow_strip_place": f"{name}, {intcomma(height)} m" if height else name,
    }


@require_htmx
def resort_sheet_partial(request: HttpRequest, slug: str) -> HttpResponse:
    """Render the place sheet's body for one resort.

    Public: resorts are a reference layer, and since SNOW-1318 the body
    reads nothing about the reader — no ``request.user`` at all. The Save
    star is rendered neutral (a disabled outline, and a hidden sign-in
    link beside it) and ``map_place_sheet.js`` paints it from the
    favourites feed ``map.js`` already holds (``window.pwaFavouritedResorts``).
    So one copy serves every reader, and an area download keeps it
    unstamped for an offline read (``'public-partial'`` in
    basemap_cache_core.js), as it keeps the region sheet.

    Args:
        request: The incoming HTMX GET request.
        slug: The Resort's slug, the ``id`` the resorts feed emits.

    Returns:
        The rendered ``public/partials/_place_sheet_body.html`` fragment,
        privately cacheable for ten minutes; 404 for an unknown resort, 410
        for a retired one (SNOW-1404), 400 for a malformed date.

    """
    target_date = _target_date(request)
    if target_date is None:
        return JsonResponse({"error": "bad_date"}, status=400)
    resort = get_object_or_404(
        Resort.all_objects.select_related("region__subregion__major", "location"),
        slug=slug,
    )
    if resort.is_retired:
        # SNOW-1404: the same answer the resort page gives.
        return error_response(request, "410")
    if not resort.curated and not request.headers.get(WARM_REQUEST_HEADER):
        # SNOW-1628: a reader opened a listed resort, so it gets weather of
        # its own from now on. This sheet still shows the borrowed forecast.
        request_resort_weather(resort, resort_own_points(resort))

    # SNOW-1164: under the peek row, the resort page's own body for the
    # map's day — built by the page's own builder, so the two cannot drift.
    body = build_resort_body(resort, target_date)
    context = {
        # The body states the region's level itself (its bulletin callout).
        **body,
        **_resort_snow_strip(resort, body["forecast_points"]),
        # The depth the resort page shows below its weather, below the
        # snowfall here (Hugo, 1 Jan 2027). Today's map only, as on the page:
        # a depth is what is on the ground now.
        "snow_depths": (
            resort_snow_depths(resort, timezone.now())
            if target_date == timezone.localdate()
            else []
        ),
        # The day the body's dated eyebrows name (includes/_dated_eyebrow.html;
        # Hugo, 29 Oct 2026) — the sheet's only, since the page's title names it.
        "section_day": target_date,
        "another_day": target_date != timezone.localdate(),
        "kind": "resort",
        "name": resort.name,
        # The ski area it is part of, after the name (Hugo, 27 Nov 2026:
        # "Verbier · 4 Vallées"); "" for a resort that stands alone.
        "ski_area": resort.name_alt.strip(),
    }
    response = render(request, "public/partials/_place_sheet_body.html", context)
    # SNOW-1318: ``private`` keeps it out of shared caches; the worker keeps
    # its own copy for a downloaded area under path and ``d``. Ten minutes on
    # every day (SNOW-1750), not a day for a past one as the region sheet
    # has: the snow strip is about today whatever day the body is for.
    patch_cache_control(
        response,
        private=True,
        max_age=CURRENT_DAY_MAX_AGE_S,
    )
    return response


@require_htmx
def favourite_sheet_partial(request: HttpRequest, uuid: UUID) -> HttpResponse:
    """Render the phone place sheet's body for one of the reader's saved pins.

    Owner-scoped, as the favourite card is: another reader's uuid is a 404,
    never a 403, so the endpoint is no existence oracle.

    Args:
        request: The incoming HTMX GET request.
        uuid: The Favourite's uuid.

    Returns:
        The rendered ``public/partials/_place_sheet_body.html`` fragment,
        404 for a pin that is not the reader's, 400 for a malformed date.

    """
    target_date = _target_date(request)
    if target_date is None:
        return JsonResponse({"error": "bad_date"}, status=400)
    if not request.user.is_authenticated:
        return HttpResponse(status=404)
    favourite = get_object_or_404(
        Favourite.objects.for_user(request.user).select_related(
            "region__subregion__major", "location", "resort"
        ),
        uuid=uuid,
    )
    response = _render_favourite_sheet(request, favourite, target_date)
    # SNOW-1313: ``private, no-cache`` rather than ``no-store``, so the
    # service worker may keep the owner's copy for an offline read of a
    # downloaded area — stamped with the principal the answer names
    # (``attest_principal``) and served back to that principal alone
    # (``'private-partial'`` in basemap_cache_core.js). ``private`` keeps it
    # out of every shared cache; ``no-cache`` makes an online read
    # revalidate, so a pin deleted elsewhere stops opening the moment the
    # network can say so (its 404 drops the kept copy).
    response["Cache-Control"] = "private, no-cache"
    return attest_principal(response, request)


@require_htmx
@require_POST
@device_ratelimit
def device_pin_sheet_partial(request: HttpRequest) -> HttpResponse:
    """Render the place sheet's body for a pin saved on a guest's device.

    Args:
        request: The incoming HTMX POST request: ``saves`` is a list of the
            one pin (``apps.favourites.device``), ``?d=`` the day.

    Returns:
        ``favourite_sheet_partial``'s fragment, ``private, no-store``; 400
        for a malformed date or pin, 404 for a save that is gone, 429 past
        the rate limit.

    """
    target_date = _target_date(request)
    if target_date is None:
        return JsonResponse({"error": "bad_date"}, status=400)
    favourites = posted_favourites(request)
    if isinstance(favourites, HttpResponse):
        return favourites
    if len(favourites) != 1 or favourites[0].location is None:
        return HttpResponse(status=404)
    response = _render_favourite_sheet(request, favourites[0], target_date)
    response["Cache-Control"] = "private, no-store"
    return response


def _render_favourite_sheet(
    request: HttpRequest, favourite: Favourite, target_date: date
) -> HttpResponse:
    """Render the place sheet's body for one saved pin.

    Args:
        request: The request being answered.
        favourite: The pin, with ``region``, ``location`` and ``resort``.
        target_date: The day the map is showing.

    """
    # The row menu's Share hands over "<name> - <what3words link>", composed
    # here so autoescaping owns the name (favourites.views._attach_share_text).
    location = favourite.location
    words = (
        location.three_word_address
        if location is not None and waffle.flag_is_active(request, "what3words")
        else None
    )
    url = what3words_map_url(words)
    favourite.w3w_share_text = (  # type: ignore[attr-defined]
        f"{favourite.name} - {url}" if url and favourite.name else (url or "")
    )

    elevation = favourite.pin_elevation
    context = _place_context(
        region=favourite.region,
        location=location,
        target_date=target_date,
        elevation=elevation,
    )
    context.update(
        {
            "kind": "favourite",
            "snow_strip": _place_snow_strip(context),
            "name": favourite.name,
            "favourite": favourite,
            "resort": favourite.resort,
            # A resort with no slug (from before SNOW-796) has no page yet,
            # and reversing a null slug raises.
            "resort_url": favourite.resort.get_absolute_url()
            if favourite.resort is not None and favourite.resort.slug
            else "",
        }
    )
    return render(request, "public/partials/_place_sheet_body.html", context)


# SNOW-1610: the facts a reader can suggest, in reading order, with the key
# the row's ``data-testid`` carries and the input the Add form draws.
_SUGGESTABLE: tuple[tuple[str, str], ...] = (
    (PlaceSuggestion.FIELD.LIFTS, "lifts"),
    (PlaceSuggestion.FIELD.BASE_HEIGHT, "base_height"),
    (PlaceSuggestion.FIELD.TOP_HEIGHT, "top_height"),
    (PlaceSuggestion.FIELD.WEBSITE, "website"),
    (PlaceSuggestion.FIELD.WHY_IT_MATTERS, "why_it_matters"),
)


def _suggestion_labels() -> dict[str, str]:
    """Return each suggestable fact's label, translated for this request."""
    return {
        PlaceSuggestion.FIELD.LIFTS: _("Lifts"),
        PlaceSuggestion.FIELD.BASE_HEIGHT: _("Base lift height"),
        PlaceSuggestion.FIELD.TOP_HEIGHT: _("Top lift height"),
        PlaceSuggestion.FIELD.WEBSITE: _("Website"),
        PlaceSuggestion.FIELD.WHY_IT_MATTERS: _("Why it matters"),
    }


def _input_for(field: str) -> dict[str, Any]:
    """Return the Add form's input for one fact: its type and bounds."""
    bounds = WHOLE_NUMBER_RANGES.get(field)
    if bounds is not None:
        return {"type": "number", "min": bounds[0], "max": bounds[1]}
    if field == PlaceSuggestion.FIELD.WEBSITE:
        return {"type": "url", "maxlength": MAX_TEXT}
    return {"type": "text", "maxlength": MAX_TEXT}


class PlaceSuggestions:
    """What a place's suggestions say to one reader (SNOW-1610).

    Read in one query. ``checked`` holds each fact's checked suggestion;
    ``shown`` the open one its row shows — the reader's own if they sent
    one, otherwise the newest — and ``removal_sent`` whether this reader has
    said "Not a ski village?". Another reader's removal is never read.

    "You" is decided here, by ``suggestion.user_id == viewer_id``: no
    sender's identity reaches the template.
    """

    def __init__(self, location: Location, viewer_id: int | None) -> None:
        """Read the place's live suggestions for this reader.

        Args:
            location: The place.
            viewer_id: The signed-in reader's user id, or None.

        """
        live = Q(status__in=[STATUS_OPEN, STATUS_CHECKED]) & ~Q(field=FIELD_REMOVAL)
        if viewer_id is not None:
            live |= Q(field=FIELD_REMOVAL, user_id=viewer_id)
        rows = (
            PlaceSuggestion.objects.for_place(location)
            .filter(live)
            .only("field", "value", "status", "user_id", "created_at")
        )
        self.checked: dict[str, PlaceSuggestion] = {}
        self.shown: dict[str, tuple[PlaceSuggestion, bool]] = {}
        self.removal_sent = False
        for row in rows.order_by("-created_at"):
            if row.field == FIELD_REMOVAL:
                self.removal_sent = True
            elif row.status == STATUS_CHECKED:
                self.checked[row.field] = row
            else:
                mine = viewer_id is not None and row.user_id == viewer_id
                held = self.shown.get(row.field)
                # Newest first, so the first open row is the newest; the
                # reader's own replaces it wherever it falls.
                if held is None or (mine and not held[1]):
                    self.shown[row.field] = (row, mine)

    @property
    def described(self) -> bool:
        """Whether any fact has a checked value — the ladder's Described."""
        return bool(self.checked)


def _suggestable_fact(
    field: str, key: str, label: str, suggestions: PlaceSuggestions
) -> dict[str, Any]:
    """Return one suggestable fact's row: checked, unchecked or not known.

    Args:
        field: The ``PlaceSuggestion.FIELD`` value.
        key: The row's key.
        label: Its label.
        suggestions: The place's suggestions, read for this reader.

    Returns:
        ``_place_facts``' row shape, plus ``field``, ``suggestable``,
        ``unchecked`` (None, or ``{"mine": bool}``), ``input`` and ``prose``.

    """
    checked = suggestions.checked.get(field)
    shown = suggestions.shown.get(field)
    row: dict[str, Any] = {
        "key": key,
        "label": label,
        "field": field,
        "value": _("Not known yet"),
        "source": "",
        "missing": True,
        "suggestable": checked is None,
        "unchecked": None,
        "input": _input_for(field),
        "prose": field == PlaceSuggestion.FIELD.WHY_IT_MATTERS,
    }
    if checked is not None:
        row.update(
            value=display_value(field, checked.value),
            source=_("From skiers · checked"),
            missing=False,
        )
        # A checked website links; an unchecked one never does — nobody
        # has looked at where it goes.
        if field == PlaceSuggestion.FIELD.WEBSITE:
            row["href"] = checked.value
    elif shown is not None:
        suggestion, mine = shown
        row.update(
            value=display_value(field, suggestion.value),
            missing=False,
            unchecked={"mine": mine},
        )
    return row


def _place_facts(
    region: MicroRegion | None,
    location: Location,
    source: Any,
    suggestions: PlaceSuggestions,
) -> list[dict[str, Any]]:
    """Return a place's facts, each with where it came from (SNOW-1608).

    A place promises nothing beyond its point, its region's bulletin and a
    borrowed forecast, so what we do not have is said rather than left out:
    "Not known yet", with no source. The shape is ``resort_facts``' rows, so
    ``public/partials/_resort_facts_list.html`` draws them.

    SNOW-1610: lifts, the base and top lift heights, the website and why it
    matters are readers' to suggest. Each shows its checked value ("From
    skiers · checked"), else the open suggestion the reader should see,
    tagged unchecked, else "Not known yet" — and an Add while unchecked.

    Args:
        region: The region the place lies in, or None.
        location: The place.
        source: The NearestForecast its weather is borrowed from, or None.
        suggestions: The place's suggestions, read for this reader.

    Returns:
        ``{key, label, value, source, missing}`` per fact, in reading order.

    """
    not_known = _("Not known yet")
    map_data = _("Map data")
    # SNOW-1609: a place imported from OpenStreetMap credits it for its name
    # and point; one listed by hand from a map says only "Map data".
    named_by = _("Map data · OpenStreetMap") if location.osm_id else map_data

    def fact(key: str, label: str, value: str, origin: str) -> dict[str, Any]:
        """Return one fact, or its "Not known yet" form for an empty value."""
        return {
            "key": key,
            "label": label,
            "value": value or not_known,
            "source": origin if value else "",
            "missing": not value,
        }

    height = (
        f"{round(location.elevation_m):,} m" if location.elevation_m is not None else ""
    )
    forecast = ""
    if source is not None:
        parts = [source.label or _("Forecast point")]
        if source.elevation_m is not None:
            parts.append(f"{source.elevation_m:,} m")
        if not source.is_same_place:
            parts.append(f"{source.distance_km:.1f} km")
        forecast = " · ".join(parts)
    point = f"{location.name} · {location.latitude:.4f}, {location.longitude:.4f}"
    labels = _suggestion_labels()
    suggestable = {
        key: _suggestable_fact(field, key, labels[field], suggestions)
        for field, key in _SUGGESTABLE
    }
    return [
        fact("point", _("Name and point"), point, named_by),
        fact("region", _("Avalanche region"), region.name if region else "", map_data),
        fact("height", _("Height"), height, map_data),
        fact("forecast", _("Forecast from"), forecast, _("Nearest point")),
        suggestable["lifts"],
        suggestable["base_height"],
        suggestable["top_height"],
        # The Pistes row stays "Not known yet", with no Add (SNOW-1610).
        fact("pistes", _("Pistes"), "", ""),
        suggestable["website"],
        suggestable["why_it_matters"],
    ]


@require_htmx
def place_sheet_partial(request: HttpRequest, short_id: str) -> HttpResponse:
    """Render the place sheet's body for one listed place (SNOW-1608).

    A place is a named village staff listed without curating it into a
    resort (``Location.objects.places()``). Its body is the "Your location"
    sheet's region row and borrowed weather, under a status ladder, with its
    facts. Public; the star alone reads the reader — saved or not, or the
    sign-in link — so the answer is ``private, no-cache``.

    Once a resort is created at the place, it is the resort's: the answer is
    the resort's sheet. A removed place (``listed`` cleared) is a 404.

    Args:
        request: The incoming HTMX GET request.
        short_id: The place's ``Location.short_id``.

    Returns:
        The rendered ``public/partials/_place_sheet_body.html`` fragment, the
        resort's when the place is now one; 404 for an unknown or removed
        place, 400 for a malformed date.

    """
    target_date = _target_date(request)
    if target_date is None:
        return JsonResponse({"error": "bad_date"}, status=400)
    location = get_object_or_404(
        Location.objects.filter(listed=True), short_id=short_id
    )
    if not Location.objects.places().filter(pk=location.pk).exists():
        resort = Resort.objects.standing_at(location).first()
        if resort is not None and resort.slug:
            return resort_sheet_partial(request, resort.slug)
    region = location.place_region()
    context = _place_context(
        region=region,
        location=location,
        target_date=target_date,
        elevation=location.elevation_m,
    )
    saved = (
        Favourite.objects.filter(user=request.user, location=location).first()
        if request.user.is_authenticated
        else None
    )
    country = str(region.subregion.major.country).upper() if region else ""
    suggestions = PlaceSuggestions(
        location, request.user.pk if request.user.is_authenticated else None
    )
    context.update(
        {
            "kind": "place",
            "snow_strip": _place_snow_strip(context),
            "name": location.name,
            "place": location,
            "place_country": COUNTRY_NAMES.get(country, country),
            "place_facts": _place_facts(
                region, location, context["forecast_source"], suggestions
            ),
            # SNOW-1610: Described lights on a checked fact, never on an
            # unchecked one; "Not a ski village?" reads as sent for its
            # sender alone.
            "place_reached": 2 if suggestions.described else 1,
            "removal_sent": suggestions.removal_sent,
            # Empty for a signed-out reader, whose Add is the sign-in link.
            "suggest_url": reverse(
                "public:place_suggest", kwargs={"short_id": location.short_id}
            )
            if request.user.is_authenticated
            else "",
            "removal_field": FIELD_REMOVAL,
            # The forecast's source line names this place, not a pin.
            "forecast_anchor": "place",
            "saved_place": saved,
            "signin_url": reverse("accounts:sign_in"),
            "section_day": target_date,
            "another_day": target_date != timezone.localdate(),
        }
    )
    response = render(request, "public/partials/_place_sheet_body.html", context)
    response["Cache-Control"] = "private, no-cache"
    return attest_principal(response, request)


def _band_label(lower: int | None, upper: int | None) -> str:
    """Name a problem's elevation band in the fewest words.

    Args:
        lower: The band's lower bound in metres, or None.
        upper: The band's upper bound in metres, or None.

    Returns:
        "2,200 m+", "< 1,800 m", "2,000–2,600 m", or "" for no band.

    """
    if lower is not None and upper is not None:
        return f"{lower:,}–{upper:,} m"
    if lower is not None:
        return f"{lower:,} m+"
    if upper is not None:
        return f"< {upper:,} m"
    return ""


def _level_label(level: float) -> str:
    """Write a core zone's danger level as SLF does: "2−", "2" or "2+".

    Args:
        level: The level with its sub-level, 1.667, 2.0 or 2.333.

    Returns:
        The label. "2=" and a bulletin with no sub-level both read "2".

    """
    whole = round(level)
    if level < whole:
        return f"{whole}−"
    return f"{whole}+" if level > whole else str(whole)


def _height_fact(height_m: int, zone: CoreZone) -> str:
    """Say how far the ground lies above or below the critical height.

    Args:
        height_m: The ground's height in metres.
        zone: The day's core zone.

    Returns:
        "960 m above critical height". Where the danger lies BELOW the
        height, the fact also says whether the ground is inside the zone,
        since lower is then worse.

    """
    away = height_m - zone["elevation"]
    metres = f"{abs(away):,}"
    if away == 0:
        return _("At critical height")
    if zone["above"]:
        if away > 0:
            return _("%(metres)s m above critical height") % {"metres": metres}
        return _("%(metres)s m below critical height") % {"metres": metres}
    if away > 0:
        return _("%(metres)s m above critical height, outside") % {"metres": metres}
    return _("%(metres)s m below critical height, inside") % {"metres": metres}


def _risk_multiple(risk: float) -> str:
    """Say roughly how many times the average risk a slope carries.

    Args:
        risk: The model's risk, 1.0 at the average ski-touring point.

    Returns:
        A whole number from 1.5 up, one decimal below 0.95, and no more
        than that: the model does not hold a finer figure.

    """
    if risk >= 1.5:
        return _("About %(times)s× average risk") % {"times": round(risk)}
    if risk >= 0.95:
        return _("About average risk")
    if risk >= 0.1:
        return _("About %(times)s× average risk") % {"times": f"{risk:.1f}"}
    return _("Less than 0.1× average risk")


def _slope_fact(ground: Ground) -> str:
    """Say the slope the class was rated by.

    Args:
        ground: The ground under the fix.

    Returns:
        The steepest slope within 40 m where it is known, else the band of
        the slope under the point.

    """
    if ground.steepest_deg is not None:
        return _("%(degrees)s° within 40 m") % {"degrees": f"{ground.steepest_deg:g}"}
    return _("%(band)s slope") % {"band": ground.slope_label}


def _risk_explanation(
    bulletin: Any, ground: Ground, *, colours_gentle: bool = True
) -> dict[str, Any] | None:
    """Explain the colour the map paints under the fix (SNOW-1721).

    The class is ``track.slabs.ground_class`` on the stored core zone, the
    rule the map paints with, so the sheet and the map cannot disagree.

    Args:
        bulletin: The day's Bulletin, or None.
        ground: The ground under the fix.
        colours_gentle: Whether the reader's map colours ground that is
            itself under 30° (SNOW-1728).

    Returns:
        ``_place_sheet_risk_explainer.html``'s ``risk``, or None where the
        model gives no answer: no bulletin or core zone (every region
        outside Switzerland), level 4 and up, no terrain reading, or level
        ground.

    """
    if bulletin is None or ground.height_m is None:
        return None
    zone = bulletin_core_zone(bulletin)
    rated = ground_class(
        zone,
        ground.height_m,
        ground.octant_index,
        ground.slope_band,
        ground.steepest_deg,
    )
    if zone is None or rated is None:
        return None
    gentle = ground.slope_band is not None and ground.slope_band < STEEP_BAND
    if not zone["aspects"]:
        direction = _("%(aspect)s, every direction critical")
    elif ground.octant_index in zone["aspects"]:
        direction = _("%(aspect)s, critical direction")
    else:
        direction = _("%(aspect)s, not a critical direction")
    titles = {
        "slight": _("Slight risk"),
        "elevated": _("Elevated risk"),
        "high": _("High risk"),
    }
    return {
        "cls": rated.cls,
        "title": titles[rated.cls],
        "multiple": _risk_multiple(rated.risk),
        "facts": [
            _slope_fact(ground),
            _("Danger level %(level)s") % {"level": _level_label(zone["level"])},
            _height_fact(ground.height_m, zone),
            direction % {"aspect": ground.octant},
        ],
        "left_clear": gentle and not colours_gentle and rated.cls != "slight",
    }


def _in_problem_terrain(bulletin: Any, ground: Ground) -> list[str]:
    """Return the day's problems the fix stands in, labelled for the sheet.

    Args:
        bulletin: The day's Bulletin, or None.
        ground: The ground under the fix.

    Returns:
        One line per problem whose decided rule admits the ground — its
        name, the fix's aspect and the problem's band, "Wind slab · NE ·
        2,200 m+" — highest rating first; empty when the ground is not known
        well enough to test (no terrain reading, level ground) or nothing
        admits it.

    """
    if (
        bulletin is None
        or ground.height_m is None
        or ground.octant_index is None
        or ground.slope_band is None
    ):
        return []
    found = problems_at(
        bulletin.render_model,
        height_m=ground.height_m,
        octant=ground.octant_index,
        slope_band=ground.slope_band,
    )
    lines = []
    for problem in found:
        label = str(
            PROBLEM_LABELS.get(
                problem["problem_type"],
                problem["problem_type"].replace("_", " ").capitalize(),
            )
        )
        parts = [label, ground.octant, _band_label(problem["lower"], problem["upper"])]
        lines.append(" · ".join(part for part in parts if part))
    return lines


def _device_altitude(raw: str | None) -> float | None:
    """Parse the device's altitude reading, or None.

    Args:
        raw: The ``alt`` query parameter.

    Returns:
        The altitude in metres, or None when absent, unparseable or not a
        height anyone stands at (outside −500 to 9,000 m).

    """
    if not raw:
        return None
    try:
        value = float(raw)
    except ValueError:
        return None
    return value if -500.0 <= value <= 9000.0 else None


@require_htmx
def location_sheet_partial(request: HttpRequest) -> HttpResponse:
    """Render the place sheet's body for the reader's own fix (SNOW-1395).

    The coordinate is the device's, sent on a GET and read for this
    response alone: nothing stores it, and the response is ``no-store`` so
    no cache — the browser's or the service worker's — keeps where the
    reader stood. It names nobody, so it is public; the star the header
    carries is the sign-in link for a reader who cannot save.

    Args:
        request: The incoming HTMX GET request, with ``lat`` and ``lon``,
            and optionally ``alt`` (the device's altitude), ``d``, and the
            map's two risk settings (SNOW-1728): ``slope=point`` rates by
            the slope under the point rather than the steepest within 40 m,
            and ``gentle=0`` says the map leaves ground under 30° clear.
            Any other value is the default.

    Returns:
        The rendered ``public/partials/_place_sheet_body.html`` fragment;
        400 for a missing or malformed coordinate or date.

    """
    target_date = _target_date(request)
    if target_date is None:
        return JsonResponse({"error": "bad_date"}, status=400)
    coords = parse_coordinates(request.GET.get("lat"), request.GET.get("lon"))
    if coords is None:
        return JsonResponse({"error": "bad_coordinates"}, status=400)
    latitude, longitude = coords

    ground = read_ground(
        latitude,
        longitude,
        _device_altitude(request.GET.get("alt")),
        within_40_m=request.GET.get("slope") != "point",
    )
    region = region_for_point(latitude, longitude)
    context = _place_context(
        region=region,
        location=None,
        target_date=target_date,
        elevation=ground.height_m,
        point=coords,
    )
    risk = _risk_explanation(
        context["bulletin"], ground, colours_gentle=request.GET.get("gentle") != "0"
    )
    context.update(
        {
            "kind": "location",
            "name": "",
            "ground": ground,
            "risk": risk,
            # Where the model answers, the map no longer paints by the problems.
            "in_terrain": []
            if risk
            else _in_problem_terrain(context["bulletin"], ground),
            "fix_lat": latitude,
            "fix_lon": longitude,
            "section_day": target_date,
            "another_day": target_date != timezone.localdate(),
        }
    )
    response = render(request, "public/partials/_place_sheet_body.html", context)
    response["Cache-Control"] = "private, no-store"
    return response
