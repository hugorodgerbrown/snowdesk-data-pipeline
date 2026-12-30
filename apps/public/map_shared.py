"""
apps/public/map_shared.py — What the map shares with the help and offline pages.

The answers the map and an apps/public page must give identically:

- ``map_modes_enabled`` — whether a request gets the map's Conditions
  switch (SNOW-1586; the Dated / Terrain toggle until then). The /help/
  page reads it too, so the topic describing the switch shows exactly
  where the switch does.
- ``phone_tabs_enabled`` — whether a request's pages carry the phone's bar
  by subject (SNOW-1754). base.html reads it too, through the
  ``{% phone_tabs_on %}`` tag, since the bar is on every page.
- ``desktop_tabs_enabled`` and ``subject_tabs_enabled`` — whether the map has
  the sidebar, and whether it renders the panels at all (SNOW-1774).
- ``phone_tabs_in_browser`` — whether phone browsers get that bar too, and
  not the installed app alone (SNOW-1768).
- ``map_3d_view_enabled`` — whether a request gets the map's 3D view: the
  ``map_3d`` flag alone (SNOW-1451) for any reader, or a route
  share's 3D grant for anyone (SNOW-1469). The home page and ``/offline/``
  read it too.
- ``map_beyond_switzerland_contours_enabled`` — whether the winter map
  past the Swiss border (SNOW-1460, always on since SNOW-1615) also traces
  contour lines on the device (SNOW-1533).
- ``trip_url_templates`` — the ``__UUID__`` / ``__TOKEN__`` URL templates a
  trip's geometry and page are composed from. The map renders them onto
  ``#map``, and the /offline/ page's Update composes an area's trips from
  the same two.
- ``basemap_context`` — the basemap catalogue and the default's key that a
  page's own small map resolves the reader's stored basemap against: the
  trip pages (SNOW-829) and the resort page's map card (SNOW-1627). Moved
  here from apps/trips/views.py when the resort page became its third
  caller.
- ``offline_audit_context`` — what the offline report's host element
  renders: ``/offline/``'s panel and, since SNOW-1488, the map's Downloads
  sheet, whose Copy report must run the same checks.
- ``intro_cards`` — the first-launch intro's cards (SNOW-1729): the map's
  intro and, since SNOW-1730, the phone homepage, which is the same intro.

One of the modules ``apps.map`` may import from apps/public
(SNOW-1428, docs/decisions/public-splits-by-surface.md).
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

import waffle
from django.conf import settings
from django.http import (
    HttpRequest,
)
from django.urls import reverse
from django.utils import timezone

from apps.routes.services.map_3d_grant import map_3d_granted

logger = logging.getLogger(__name__)


def map_modes_enabled(request: HttpRequest) -> bool:
    """Whether this request gets the map's Conditions switch (SNOW-1394, SNOW-1586).

    Behind the ``map_modes`` waffle flag, read for every request, signed in
    or not: the launch opened every feature to every reader (Hugo,
    15 Nov 2026), so the flag is now a kill switch rather than an audience.
    The /help/ page reads the same answer, so the topic describing the
    switch shows exactly where the switch does.

    Args:
        request: The incoming HTTP request.

    Returns:
        True when the switch (and its help topic) should render.

    """
    return bool(waffle.flag_is_active(request, "map_modes"))


def phone_tabs_enabled(request: HttpRequest) -> bool:
    """Whether this request's pages carry the phone's bar by subject (SNOW-1754).

    Behind the ``phone_tabs`` waffle flag. The answer is the page's, not the
    screen's: the bar is then drawn on a phone, in the installed app or, with
    ``phone_tabs_in_browser``, in a browser, by the stylesheets and
    ``static/js/phone_tabs_core.js``. Waffle keeps a
    flag it has read, so the bar, ``<html>`` and the map ask it freely.

    Args:
        request: The incoming HTTP request.

    Returns:
        True when the pages render the five subject tabs in place of the
        installed app's first bar.

    """
    return bool(waffle.flag_is_active(request, "phone_tabs"))


def phone_tabs_in_browser(request: HttpRequest) -> bool:
    """Whether a phone browser gets the bar by subject as well (SNOW-1768).

    Behind the ``phone_tabs_browser`` waffle flag, and only where
    ``phone_tabs`` is on: a browser never had the first bar.

    Args:
        request: The incoming HTTP request.

    Returns:
        True when the bar is drawn in a phone browser, not only in the
        installed app.

    """
    return phone_tabs_enabled(request) and bool(
        waffle.flag_is_active(request, "phone_tabs_browser")
    )


def desktop_tabs_enabled(request: HttpRequest) -> bool:
    """Whether the map gets the sidebar on a tablet or a desktop (SNOW-1774).

    Behind the ``desktop_tabs`` waffle flag, on its own: it does not ask
    ``phone_tabs``. The sidebar is the phone's bar by subject, laid out as a
    column by ``src/css/main.css`` from 640px.

    Args:
        request: The incoming HTTP request.

    Returns:
        True when ``/map/`` carries the sidebar for this reader.

    """
    return bool(waffle.flag_is_active(request, "desktop_tabs"))


def subject_tabs_enabled(request: HttpRequest) -> bool:
    """Whether the map renders the five subject panels, for any screen.

    One set of panels serves a phone's bar and a desktop's sidebar; which of
    the two is in use is the screen's to say (``<html data-subject-nav>``).

    Args:
        request: The incoming HTTP request.

    Returns:
        True when either flag gives this reader the panels.

    """
    return phone_tabs_enabled(request) or desktop_tabs_enabled(request)


def subject_panels_on(request: HttpRequest) -> str:
    """Say on which screens this reader's map has the five panels (SNOW-1775).

    For Help, which says where a control is on each kind of screen. The three
    flags give six answers; ``apps/public/templates/public/help/_on_a_phone.html``
    has the words for each.

    Args:
        request: The incoming HTTP request.

    Returns:
        ``""`` none, ``"app"`` the installed app on a phone, ``"phone"``
        every phone, ``"wide"`` tablets and desktops, ``"app-wide"`` those and
        the app, ``"all"`` every screen.

    """
    if phone_tabs_in_browser(request):
        phone = "phone"
    else:
        phone = "app" if phone_tabs_enabled(request) else ""
    if not desktop_tabs_enabled(request):
        return phone
    return {"": "wide", "app": "app-wide", "phone": "all"}[phone]


# Where ``map_3d_view_enabled`` keeps its answer on the request: /map/ asks
# twice (the view, then the nav's tag), and a granted visitor's answer costs
# queries.
_MAP_3D_VIEW_ATTR = "_snowdesk_map_3d_view"


def map_3d_view_enabled(request: HttpRequest) -> bool:
    """Whether the map shows this request its 3D view (SNOW-1453).

    The gate ``apps/map/views.py`` renders ``#map-view-toggle`` on
    (``map_3d_view``). Two ways in:

    - any reader, signed in or not, inside the ``map_3d`` flag (SNOW-1451:
      the flag alone, so a reader without ``map_modes`` gets 3D on the map's
      one dated view);
    - anyone, signed in or not, whose session holds a route share's 3D
      grant that still holds (SNOW-1469,
      ``apps.routes.services.map_3d_grant``): the share is claimable and
      its sharer is inside ``map_3d``.

    Signed-out visitors were short-circuited to flat until the launch
    opened every feature to every reader (Hugo, 15 Nov 2026); the flag is
    now a kill switch. The answer is kept on the request. Here so that
    ``/offline/`` can ask it without importing apps/map, which only the URL
    modules may (tests/map/test_boundary.py).

    Args:
        request: The incoming HTTP request.

    Returns:
        True when the map would pin elevation tiles for this reader.

    """
    cached = getattr(request, _MAP_3D_VIEW_ATTR, None)
    if cached is not None:
        return bool(cached)
    enabled = bool(waffle.flag_is_active(request, "map_3d"))
    if not enabled:
        session = getattr(request, "session", None)
        enabled = session is not None and map_3d_granted(session)
    setattr(request, _MAP_3D_VIEW_ATTR, enabled)
    return enabled


def map_beyond_switzerland_contours_enabled(request: HttpRequest) -> bool:
    """Whether the map past the border draws its contour lines (SNOW-1533).

    Behind the ``map_beyond_switzerland_contours`` waffle flag, on for
    everyone: a kill switch for the on-device contour tracing should it make
    panning and zooming too slow in practice. The winter map past the border
    it applies to is always on since SNOW-1615.

    Args:
        request: The incoming HTTP request.

    Returns:
        True when the map should load the contour workers and layers.

    """
    return bool(waffle.flag_is_active(request, "map_beyond_switzerland_contours"))


def beyond_switzerland_context(request: HttpRequest) -> dict[str, Any]:
    """Return what a map needs to draw the winter style past the border.

    The same switch and URLs as /map/ (``apps.map.views``, SNOW-1460 and
    SNOW-1533), rendered by ``explorer/partials/_beyond_switzerland_attrs.html``
    on the element ``map_beyond_switzerland.js`` attaches to. Without them a
    map outside Switzerland on the winter basemap is blank. The GPX Explorer
    (SNOW-1540) and the resort page's map card (SNOW-1627) use it. Always on
    since SNOW-1615; only the contour lines keep a kill switch. No relief
    tuning: that panel is /map/'s, for staff.

    Args:
        request: The current request.

    Returns:
        The contours switch, the OpenFreeMap style URL (the OpenStreetMap
        data source past the border) and the DEM tile URL.

    """
    return {
        "map_beyond_switzerland_contours": map_beyond_switzerland_contours_enabled(
            request
        ),
        "osm_style_url": settings.OPENFREEMAP_STYLE_URL,
        "map_3d_dem_tile_url": settings.MAP_3D_DEM_TILE_URL,
    }


def trip_url_templates() -> dict[str, Any]:
    """Build the map's context for the trip deep links (SNOW-828).

    Two URL templates and nothing else — the map has no trips panel, no
    trips overlay and no eligibility question to answer. It draws a trip
    only when it arrives carrying ``?trip=`` or ``?trip_share=``, and all
    it needs is where to fetch the geometry from once it does.

    NO ELIGIBILITY GATE, deliberately, unlike ``routes_eligible`` beside
    it. Both endpoints scope themselves — the uuid one to participants,
    the token one to a live link — so emitting the templates to every
    visitor gives an ineligible one a URL that answers 403 or 404, which is
    what it should answer. Gating them here would additionally require the
    server to know, before any parameter has been read, which trip the
    visitor is about to ask for.

    Templated on ``__UUID__`` / ``__TOKEN__`` for the reason
    ``_routes_context`` states: ``static/js`` must not know how this
    project spells its URLs. The two placeholders differ because the two
    endpoints are addressed by different things, and a link-holder must
    never be handed a uuid.

    SNOW-1733 adds ``line_route_url_template``, for ``?line=<token>``: a
    line's own link (``lines:geojson``), followed by anyone it does not
    belong to.

    SNOW-965 adds ``trip_page_url_template``: an area download carries
    the trips inside it (``/api/area-items/``), and composes each one's
    page and route from these two uuid templates.

    Returns:
        Dict with ``trip_route_url_template``,
        ``trip_share_route_url_template``, ``line_route_url_template`` and
        ``trip_page_url_template``.

    """
    dummy_uuid = uuid.UUID(int=0)
    return {
        "trip_route_url_template": reverse(
            "trips:route_geojson", args=[dummy_uuid]
        ).replace(str(dummy_uuid), "__UUID__"),
        "trip_page_url_template": reverse("trips:detail", args=[dummy_uuid]).replace(
            str(dummy_uuid), "__UUID__"
        ),
        # ``__TOKEN__`` survives ``<str:token>``'s converter, which accepts
        # any non-empty run without a slash.
        "trip_share_route_url_template": reverse(
            "trips:share_route_geojson", args=["__TOKEN__"]
        ),
        # SNOW-1733: a line's own link, ``?line=<token>``.
        "line_route_url_template": reverse("lines:geojson", args=["__TOKEN__"]),
    }


# The credit a page's sources line names for each basemap (SNOW-1627): the
# provider, as its own attribution writes it. Proper names, not translated.
BASEMAP_CREDITS: dict[str, str] = {
    "swisstopo_winter": "swisstopo",
    "swisstopo_light": "swisstopo",
    "ign_plan": "IGN",
    "basemap_at": "basemap.at",
}


def basemap_context() -> dict[str, Any]:
    """Return the basemap catalogue a page's own small map resolves from.

    SNOW-829. The CATALOGUE and the default's key, never one resolved URL:
    the page picks between them client-side from
    ``localStorage['snowdesk.map.basemap']``, which is scoped per ORIGIN
    and so is readable there exactly as it is on the map page.

    Shared by the trip surfaces — an organiser placing the meeting pin and
    a reader looking at the result must be shown the same terrain — and,
    since SNOW-1627, the resort page's map card.

    ``settings.BASEMAP_STYLES`` itself, without the picker's labels: these
    pages render no basemap menu, so a label would be markup nothing shows.

    Returns:
        A dict with ``basemaps`` and ``default_basemap_key``.

    """
    return {
        "basemaps": dict(settings.BASEMAP_STYLES),
        "default_basemap_key": settings.BASEMAP,
    }


def offline_audit_context(request: HttpRequest, *, map_3d_view: bool) -> dict[str, Any]:
    """Return what the offline report's host element renders, for one request.

    The offline report (static/js/offline_audit.js) reads its inputs off the
    element it is collected against: the default basemap, the content feeds
    an area's Update resolves, the bulletin day, and the terrain-class and
    elevation tile templates an area is judged on. ``/offline/`` renders
    them on ``[data-offline-audit]``; since SNOW-1488 the map's Downloads
    sheet renders the same set on its own hidden host, so the report it
    copies runs the same checks. Every value is a ``reverse()`` or a setting,
    so this costs no query.

    Args:
        request: The current HTTP request (its user gates the account feeds).
        map_3d_view: Whether this request gets the map's 3D view, which is
            the gate on the elevation tile template (SNOW-1453). The caller
            passes the answer it already holds rather than reading the flag
            twice.

    Returns:
        Dict with ``default_basemap_key``, ``content_feeds``,
        ``content_countries``, ``today``, ``terrain_class_tile_url``,
        ``terrain_msa_tile_url`` and ``dem_tile_url``: the keys
        ``includes/_offline_audit_host_attrs.html`` reads.

    """
    trips = trip_url_templates()
    return {
        "default_basemap_key": settings.BASEMAP,
        # SNOW-925: what the per-row "Update" control needs in order to
        # resolve an area's content from a page with no map on it. The
        # map reads the same endpoints off `#map`'s own dataset; this
        # page has no `#map`, and re-deriving them client-side would be
        # a second copy of the routing that only this view can answer
        # for. `today` is the bulletin day the content is taken for,
        # matching the map's `data-today`.
        "content_feeds": {
            "regions": reverse("api:regions_geojson"),
            "weather": reverse("api:weather_geojson"),
            "weather_detail": reverse(
                "api:weather_detail", kwargs={"short_id": "__SHORTID__"}
            ),
            "favourites": reverse("favourites:geojson")
            if request.user.is_authenticated
            else "",
            "routes": reverse("routes:geojson")
            if request.user.is_authenticated
            else "",
            "community_reports": reverse("api:community_reports_geojson"),
            # SNOW-953: what an area's boundary contains, answered
            # server-side. The region feeds above are still WARMED —
            # the map needs them offline — but nothing here parses
            # them to plan from any more.
            "area_content": reverse("api:area_content"),
            # SNOW-965: the reader's own trips and pins inside an
            # area, and the two templates a trip's urls are composed
            # from. Account-only, like favourites and routes above: a
            # signed-out reader has none, so the Update asks nothing.
            "area_items": reverse("api:area_items")
            if request.user.is_authenticated
            else "",
            "trip_page": trips["trip_page_url_template"],
            "trip_route": trips["trip_route_url_template"],
            # SNOW-1312: the dated ratings feed the map boots its
            # colours from, and the map's region sheet — the two
            # forward-day families the map's download warms besides
            # the bulletin pages, so an area updated from here holds
            # what one updated from the map does. The sheet template
            # is the one `_map_embed.html` renders onto `#map`.
            "ratings": reverse("api:ratings"),
            # SNOW-1529: and SLF's sub-levels, the feed the map's
            # download warms beside the ratings.
            "rating_subdivisions": reverse("api:rating_subdivisions"),
            "region_sheet": reverse(
                "public:region_sheet_partial", kwargs={"region_id": "XX-0000"}
            ),
            # SNOW-1318: and each resort's place sheet, per day — the
            # ``__SLUG__`` template ``_map_embed.html`` renders.
            "resort_sheet": reverse(
                "public:resort_sheet_partial", kwargs={"slug": "__SLUG__"}
            ),
            # SNOW-1313: a saved pin's place sheet, warmed per pin the
            # area-items answer names — the nil-uuid template
            # `_map_embed.html` renders onto `#map`. Account-only, as
            # area_items is.
            "favourite_sheet": reverse(
                "public:favourite_sheet_partial",
                kwargs={"uuid": "00000000-0000-0000-0000-000000000000"},
            )
            if request.user.is_authenticated
            else "",
        },
        # The countries whose region geometry a boundary may overlap.
        # SNOW-931's lesson, applied where there is no
        # `pwaMapCountries` to ask: resolve against EVERY country, not
        # the ones some client-side state happens to hold, or a border
        # area silently drops a country's bulletins.
        "content_countries": " ".join(settings.MAP_COUNTRY_CODES),
        "today": timezone.localdate().isoformat(),
        # SNOW-1138: the terrain-class tile template, so the report
        # judges an area downloaded WITH terrain data on its class
        # tiles, as the Manage downloads sheet does. The map reads the
        # same value off `#map`; empty while the filter is unconfigured,
        # which is the sheet's "not judged" case too.
        "terrain_class_tile_url": settings.TERRAIN_CLASS_TILE_URL,
        # SNOW-1728: and the steepest-ground-within-40-m tiles beside them,
        # on the map's gate: neither without the class tiles.
        "terrain_msa_tile_url": settings.TERRAIN_MSA_TILE_URL
        if settings.TERRAIN_CLASS_TILE_URL
        else "",
        # SNOW-1453: the elevation tile template, on the map's own gate
        # for its 3D view (`map_3d_view` in apps/map/views.py).
        "dem_tile_url": settings.MAP_3D_DEM_TILE_URL if map_3d_view else "",
    }


# SNOW-1729: the first-launch intro's cards, in the order they swipe. Each
# is (key, picture, Show me). The heading and line live in
# public/partials/_map_intro.html, chosen by key, so they are translated
# there (i18n-lint); a Show me is one of the guides the intro hands off to.
# Moved here from apps/map/views.py by SNOW-1730, when the phone homepage
# became the intro's second caller.
# The pictures are 2:1 card art under static/img/intro/; the weather map's
# is the still of its loop (weather.mp4), which the partial plays over it.
INTRO_CARDS: tuple[tuple[str, str, str], ...] = (
    ("bulletins", "img/intro/bulletins.webp", "region"),
    ("forecasts", "img/intro/forecasts.webp", "resort"),
    ("weather-map", "img/intro/weather-map.webp", ""),
    ("terrain", "img/intro/terrain.webp", ""),
    ("routes", "img/intro/routes.webp", "example"),
    ("alerts", "img/intro/alerts.webp", ""),
    ("offline", "img/intro/offline.webp", ""),
    ("ai", "img/intro/ai.webp", ""),
)

# The waffle flag that opens the weather page (/weather/) to non-staff.
WEATHER_PAGE_FLAG = "weather_page"


def weather_page_open(request: HttpRequest) -> bool:
    """Return whether this reader can open the weather page (``/weather/``).

    The gate of ``apps/weather_site/views.py``: staff, or anyone the
    ``weather_page`` flag is on for. A link to the page asks here first.

    Args:
        request: The incoming request.

    Returns:
        True when the page would open, False when it would be a 404.

    """
    if request.user.is_authenticated and request.user.is_staff:
        return True
    return bool(waffle.flag_is_active(request, WEATHER_PAGE_FLAG))


def intro_cards(
    request: HttpRequest, *, has_example: bool, has_popular: bool
) -> list[dict[str, str]]:
    """Return the intro's cards for this request (SNOW-1729, SNOW-1730).

    The weather map's card is shown only to a reader who can open the
    weather page: staff, or anyone the ``weather_page`` flag is on for
    (apps/weather_site/views.py's gate). A Show me is dropped when its
    guide has nothing to show: the region bulletin guide needs a popular
    resort to open, the example route needs one set.

    Args:
        request: The incoming request.
        has_example: Whether an example route is set (``routes:example``).
        has_popular: Whether the resort guide has a popular resort, whose
            region the bulletins card's Show me opens.

    Returns:
        One ``{key, image, show_me}`` dict per card, in swipe order;
        ``show_me`` is ``""`` for none.

    """
    weather_open = weather_page_open(request)
    available = {"region": has_popular, "resort": True, "example": has_example}
    cards = []
    for key, image, show_me in INTRO_CARDS:
        if key == "weather-map" and not weather_open:
            continue
        cards.append(
            {
                "key": key,
                "image": image,
                "show_me": show_me if show_me and available[show_me] else "",
            }
        )
    return cards
