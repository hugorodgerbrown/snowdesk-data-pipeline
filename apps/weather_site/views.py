"""
apps/weather_site/views.py — the weather page (SNOW-1655, SNOW-1690, SNOW-1707).

* ``weather_page`` — the page: a heading for the map's day, the map on
  that day and, under it, the week's snowfall by climate band, Northern,
  Inner and Southern Alps, and day, as snow symbols (``services/snowfall.py``;
  Hugo, 18 Dec 2026, retiring SNOW-1690's band cards). Each day's heading
  and wind line follow the day shown (Hugo, 18 Dec 2026),
  and the forecast-run arrows sit in a staff line at the foot. ``?run=``
  picks a run for staff only (default, and always for anyone else: the
  latest complete one, SNOW-1707) and ``?day=`` the map's
  day (default: the first storm day, else tomorrow). Before the run's
  days come up to three past days (SNOW-1698), each told by its own last
  forecast, headed "What happened, per the model" and muted; ``?day=``
  may name one, and on one the timeline is off.
  Every day of the run is in the page at once, so ``static/js/storm_days.js``
  switches days with no request (SNOW-1661). The map is MapLibre on the
  swisstopo winter basemap (SNOW-1665), drawn by ``static/js/storm_map.js``
  from the GeoJSON ``services/map_layers.py`` builds, with the winter
  style carried past the Swiss border as the GPX Explorer does
  (``apps.public.map_shared.beyond_switzerland_context``). Each day link's
  ``href`` is the full page for that day. The fronts ``detect_fronts``
  stores (SNOW-1676) are not drawn: the front study (SNOW-1675) found the
  6-hour 850 hPa change mostly follows the day/night cycle, so Hugo took
  them off the page on 20 Dec 2026. The data is kept for staff.
  Under the map, on the latest complete run only, and only while at least
  90% of grid points hold its hours, a timeline plays the week hour by
  hour (SNOW-1693); ``static/js/storm_timeline.js`` fetches
  its hours from ``weather_hours`` the first time it is used.
* ``weather_hours`` — the timeline's JSON (``services/hours.py``): each
  grid point's rolling 24-hour snowfall at every hour of the run, gzipped.
  404 unless ``?run=`` is still the latest complete run and enough points
  hold its hours, so a page left open past a newer run falls back to days.
* ``weather_wind`` — the Wind switch's JSON (``services/wind.py``,
  SNOW-1695): each grid point's 700 hPa wind as u/v at every hour of the
  run, gzipped, fetched by ``static/js/storm_wind.js`` only when the switch
  is first turned on. Guarded as ``weather_hours`` is.
* ``weather_air`` — the "Warmer or colder air" switch's JSON
  (``services/air.py``, SNOW-1708): each grid point's 850 hPa change from
  the same hour the day before, at every hour of the run, gzipped, fetched
  by ``static/js/storm_air.js`` only while the switch is on. Guarded as
  ``weather_hours`` is.
* ``weather_point`` — the point sheet's JSON (``services/point.py``,
  SNOW-1709): one grid point's elevation and its hours of temperature,
  freezing level and 3,000 m wind, gzipped, fetched by
  ``static/js/storm_point.js`` once per tapped dot. Guarded by
  ``_json_run`` as the others are, but not by coverage: a point's own
  row is enough. 404 for a ``?lon=``/``?lat=`` that is not a number or
  names no grid point. The page carries its URL (``point_url``) only on
  the latest complete run; an older run's sheet fetches nothing.
* Since SNOW-1711 the first three answer from bytes encoded once per run
  state (``services/json_body.py``), with an ETag and a five-minute private
  ``Cache-Control``, so a return visit fetches nothing new.
* ``robots`` — the host's ``/robots.txt``: nothing here is for a crawler.

The page's share card (Hugo, 21 Dec 2026) goes through
``includes/_page_meta.html`` like every public page's: the tab's title
names the opening day's weather (``_page_title``), and the card takes the
evergreen ``share_title`` beside a static image,
``static/social/og-weather.jpg``, so a chat app's cached card never shows
a day that has passed. ``og:url`` is ``canonical_url`` (``_canonical_url``),
whatever ``?day=`` a link carries.

Staff always see it; anyone else, signed in or not, only while the
``weather_page`` waffle flag is on for them (SNOW-1707). Without it they
get the not-found page, so the page does not admit it exists.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
from decimal import Decimal
from typing import Any

import waffle
from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.cache import patch_vary_headers
from django.utils.formats import date_format
from django.utils.translation import gettext
from django.views.decorators.gzip import gzip_page
from django.views.decorators.http import require_GET

from apps.core import tunables
from apps.public.map_shared import beyond_switzerland_context
from apps.weather_site import tunables as weather_tunables
from apps.weather_site.services import map_layers, narrative, snowfall
from apps.weather_site.services.air import air_body
from apps.weather_site.services.hours import hours_body, is_covered
from apps.weather_site.services.json_body import JsonBody
from apps.weather_site.services.links import weather_page_url
from apps.weather_site.services.point import point_payload
from apps.weather_site.services.story import Story, cached_story, latest_complete_run
from apps.weather_site.services.wind import wind_body

logger = logging.getLogger(__name__)

# How long a browser may reuse hours.json, wind.json or air.json before it
# asks again with its ETag (SNOW-1711). ``private``: the page is flag-gated.
JSON_CACHE_CONTROL = "private, max-age=300"

# A client that accepts gzip, as django.middleware.gzip reads the header.
_ACCEPTS_GZIP = re.compile(r"\bgzip\b")


def _is_staff(request: HttpRequest) -> bool:
    """Return whether the request is from signed-in staff.

    Args:
        request: The incoming request.

    Returns:
        True for a signed-in staff user.

    """
    return bool(request.user.is_authenticated and request.user.is_staff)


def _require_access(request: HttpRequest) -> None:
    """Raise ``Http404`` unless the reader may see the weather page.

    Staff always may; anyone else, signed in or not, only while the
    ``weather_page`` flag is on for them (SNOW-1707).

    Args:
        request: The incoming request.

    Raises:
        Http404: The reader is not staff and the flag is off for them.

    """
    if _is_staff(request):
        return
    if not waffle.flag_is_active(request, "weather_page"):
        raise Http404


def _asked_run(request: HttpRequest) -> dt.date | None:
    """Return the run ``?run=`` names, for staff only.

    Stepping back through earlier forecasts is a staff tool (SNOW-1707):
    anyone else always reads the latest complete run.

    Args:
        request: The incoming request.

    Returns:
        The asked run for staff, else None.

    """
    return _date(request, "run") if _is_staff(request) else None


def _json_run(request: HttpRequest) -> dt.date:
    """Return the run a JSON endpoint answers for, or raise ``Http404``.

    Only the latest complete run is served, to staff and readers alike;
    a reader asking for any other run is not served.

    Args:
        request: The incoming request; ``?run=`` names the page's run.

    Returns:
        The run, which is the latest complete one.

    Raises:
        Http404: The reader has no access; ``?run=`` is missing or not a
            date; or the run is no longer the latest complete one.

    """
    _require_access(request)
    run = _date(request, "run")
    if run is None or run != latest_complete_run():
        raise Http404
    return run


def _date(request: HttpRequest, key: str) -> dt.date | None:
    """Return the query string's ``key`` as an ISO date, or None.

    Args:
        request: The incoming request.
        key: ``run`` or ``day``.

    Returns:
        The date, or None when absent or not a date.

    """
    raw = request.GET.get(key, "")
    try:
        return dt.date.fromisoformat(raw) if raw else None
    except ValueError:
        return None


_DECIMAL = re.compile(r"-?\d{1,3}(?:\.\d{1,10})?")


def _coordinate(request: HttpRequest, key: str, limit: float) -> float | None:
    """Return the query string's ``key`` as a finite coordinate, or None.

    Args:
        request: The incoming request.
        key: ``lon`` or ``lat``.
        limit: The largest magnitude allowed: 180 or 90.

    Returns:
        The number, or None when absent, not a number or out of range.

    """
    raw = request.GET.get(key, "")
    # Only plain decimals: float() would also take "nan", "inf" and "1e3".
    if not _DECIMAL.fullmatch(raw):
        return None
    value = float(Decimal(raw))
    if abs(value) > limit:
        return None
    return value


def _map_context(
    story: Story,
    day: dt.date | None,
    *,
    latest: bool = False,
    newest: bool = False,
) -> dict[str, Any]:
    """Return the map's template context: every shown day, one selected.

    Args:
        story: The run.
        day: The day the map opens on.
        latest: Whether the run is the latest complete one and enough
            grid points hold its hours, the only run the timeline plays
            (SNOW-1693).
        newest: Whether the run is the latest complete one, however many
            points hold its hours: the only run ``point.json`` serves
            (SNOW-1709).

    Returns:
        The map's GeoJSON under ``map_layers`` (dots for every
        day, and the bounds), ``map_borders`` and
        ``map_climate_bands`` (not per day), the winter style's URL, the
        legend with the climate bands' key, and one entry per shown day
        under ``map_days`` with its title, wind, wind arrows and
        ``past`` (a day before the run, SNOW-1698; ``map_layers["past"]``
        lists them for the scripts); and
        the timeline's ``timeline`` (whether to show it), ``hours_url``
        (its JSON, for this run), ``band_scale`` (the bands' thresholds,
        for its script), ``timeline_days`` (each day's label, by ISO
        date), ``timeline_last`` (its last hour's index) and
        ``timeline_hour`` (the shown day's 12:00, where the cursor rests on a
        whole day) and
        ``timeline_past`` (the page opens on a past day, off its axis); and
        ``wind_url``, the Wind switch's JSON for this run (SNOW-1695),
        and ``air_url``, the air-change wash's (SNOW-1708), both empty
        unless the timeline is shown; and ``point_url``, the point
        sheet's JSON for this run (SNOW-1709), without its ``lon`` and
        ``lat``, empty unless ``newest``; and ``layer_defaults``, the
        Layers panel's switch and slider defaults, set in the admin
        (SNOW-1713).

    """
    shown_days = story.shown_days
    past = set(story.past)
    map_days = []
    for each in shown_days:
        wind = story.wind.get(each)
        map_days.append(
            {
                "day": each,
                "past": each in past,
                "storm": each not in past and bool(story.storms_on(each)),
                "selected": each == day,
                "title": narrative.day_title(story, each),
                "wind": wind,
                "wind_arrows": map_layers.wind_arrows(wind),
            }
        )
    return {
        "map_day": day,
        "map_run": story.run,
        "map_days": map_days,
        "map_layers": {
            "dots": map_layers.dots(story),
            "bounds": map_layers.bounds(story),
            "grid": map_layers.GRID_BOX,
            "past": [each.isoformat() for each in story.past],
        },
        "layer_defaults": tunables.values(weather_tunables.PREFIX),
        "map_borders": map_layers.borders(),
        "map_climate_bands": map_layers.climate_bands(),
        "climate_key": map_layers.CLIMATE_KEY,
        "map_style_url": settings.BASEMAP_STYLES["swisstopo_winter"],
        "page_url": reverse("weather_page"),
        "bands": map_layers.BANDS,
        "dry_fill": map_layers.DRY_FILL,
        "timeline": latest and story.run is not None,
        "hours_url": (
            f"{reverse('weather_hours')}?run={story.run.isoformat()}"
            if story.run
            else ""
        ),
        "band_scale": map_layers.band_scale(),
        "timeline_days": {
            each.isoformat(): date_format(each, "D j M") for each in story.days
        },
        "timeline_last": len(story.days) * 24 - 1,
        "timeline_hour": (story.days.index(day) * 24 + 12 if day in story.days else 12),
        "timeline_past": day in past,
        "wind_url": (
            f"{reverse('weather_wind')}?run={story.run.isoformat()}"
            if latest and story.run
            else ""
        ),
        "air_url": (
            f"{reverse('weather_air')}?run={story.run.isoformat()}"
            if latest and story.run
            else ""
        ),
        "point_url": (
            f"{reverse('weather_point')}?run={story.run.isoformat()}"
            if newest and story.run
            else ""
        ),
    }


def _page_title(title: narrative.DayTitle | None) -> str:
    """Return the page's ``<title>``: the opening day's heading and its storms.

    Args:
        title: The opening day's title, or None before any run has landed.

    Returns:
        "<heading> · <country> <dates> … · Snowdesk Weather", or
        "No forecast yet · Snowdesk Weather".

    """
    parts = [title.heading] if title else [gettext("No forecast yet")]
    if title:
        parts += [f"{place.country} {place.dates}" for place in title.storms]
    return " · ".join([*parts, gettext("Snowdesk Weather")])


def _canonical_url(request: HttpRequest) -> str:
    """Return the page's own absolute URL, for ``og:url``.

    At ``/weather/`` (production and staging) it is on ``SITE_BASE_URL``;
    on the weather host (``WEATHER_SITE_AT_PATH`` off) it is that host's
    root. Never the request's ``Host`` header or query string, so every
    link to the page shares one card.

    The rule is ``services.links.weather_page_url`` (SNOW-1794), which the
    public MCP server's ``get_alps_week`` links with too.

    Args:
        request: The incoming request, for its scheme on the weather host.

    Returns:
        The URL.

    """
    return weather_page_url(request.scheme or "https")


def _day_for(story: Story, request: HttpRequest) -> dt.date | None:
    """Return the map's day: the one asked for if shown (past too), else the opening."""
    day = _date(request, "day")
    if day is not None and day in story.shown_days:
        return day
    return story.opening_day()


@require_GET
def weather_page(request: HttpRequest) -> HttpResponse:
    """Render the weather page for one run.

    Args:
        request: The incoming request; ``?run=`` and ``?day=`` are optional.

    Returns:
        The page.

    Raises:
        Http404: The reader is not staff and the ``weather_page`` flag is
            off for them.

    """
    _require_access(request)
    staff = _is_staff(request)
    asked = _asked_run(request)
    story = cached_story(asked)
    day = _day_for(story, request)
    title = narrative.day_title(story, day) if day else None
    # With no ?run= the story is the latest complete run already; an asked
    # run is compared, so an older one, or the latest asked by name, is told
    # apart without a second read on the common path.
    newest = story.run is not None and (
        asked is None or story.run == latest_complete_run()
    )
    # The timeline is not offered on a run too few points hold the hours of;
    # the point sheet's data is (SNOW-1709): a point's own row is enough.
    latest = newest and story.run is not None and is_covered(story.run)
    context = {
        "story": story,
        "staff": staff,
        "title": title,
        "page_title": _page_title(title),
        "canonical_url": _canonical_url(request),
        "snowfall": snowfall.table(story, day),
        **_map_context(story, day, latest=latest, newest=newest),
        **beyond_switzerland_context(request),
    }
    return render(request, "weather_site/weather_page.html", context)


def _body_response(request: HttpRequest, body: JsonBody | None) -> HttpResponse:
    """Answer a JSON endpoint from its encoded body (SNOW-1711).

    Sends the cached gzip bytes as they are to a client that accepts gzip,
    and plain JSON otherwise, with the body's ETag and ``JSON_CACHE_CONTROL``;
    a request whose ``If-None-Match`` holds that ETag gets a 304 and no body.

    Args:
        request: The incoming request.
        body: The endpoint's body, or None for a run that is not covered.

    Returns:
        The response.

    Raises:
        Http404: ``body`` is None.

    """
    if body is None:
        raise Http404
    if body.etag in request.headers.get("If-None-Match", ""):
        response = HttpResponse(status=304)
    elif _ACCEPTS_GZIP.search(request.headers.get("Accept-Encoding", "")):
        response = HttpResponse(body.gzipped, content_type="application/json")
        response["Content-Encoding"] = "gzip"
    else:
        response = HttpResponse(body.plain(), content_type="application/json")
    response["ETag"] = body.etag
    response["Cache-Control"] = JSON_CACHE_CONTROL
    patch_vary_headers(response, ("Accept-Encoding",))
    return response


@require_GET
def weather_hours(request: HttpRequest) -> HttpResponse:
    """Serve the latest complete run's hour-by-hour snow, for the timeline.

    Args:
        request: The incoming request; ``?run=`` names the page's run.

    Returns:
        The ``services/hours.py`` payload as JSON, from bytes encoded once
        (``_body_response``): gzipped when the client accepts it, with an
        ETag; a 304 when the client holds it already.

    Raises:
        Http404: The reader has no access; ``?run=`` is missing or not a
            date; the run is no longer the latest complete one; or too few
            grid points hold its hours.

    """
    return _body_response(request, hours_body(_json_run(request)))


@require_GET
def weather_wind(request: HttpRequest) -> HttpResponse:
    """Serve the latest complete run's hour-by-hour wind, for the Wind switch.

    Args:
        request: The incoming request; ``?run=`` names the page's run.

    Returns:
        The ``services/wind.py`` payload as JSON, from bytes encoded once
        (``_body_response``): gzipped when the client accepts it, with an
        ETag; a 304 when the client holds it already.

    Raises:
        Http404: The reader has no access; ``?run=`` is missing or not a
            date; the run is no longer the latest complete one; or too few
            grid points hold its hours.

    """
    return _body_response(request, wind_body(_json_run(request)))


@require_GET
def weather_air(request: HttpRequest) -> HttpResponse:
    """Serve the latest complete run's hour-by-hour air change, for its wash.

    Args:
        request: The incoming request; ``?run=`` names the page's run.

    Returns:
        The ``services/air.py`` payload as JSON, from bytes encoded once
        (``_body_response``): gzipped when the client accepts it, with an
        ETag; a 304 when the client holds it already.

    Raises:
        Http404: The reader has no access (staff, or the ``weather_page``
            flag, SNOW-1707); ``?run=`` is missing or not a date; the run is
            no longer the latest complete one; or too few
            grid points hold its hours.

    """
    return _body_response(request, air_body(_json_run(request)))


@gzip_page
@require_GET
def weather_point(request: HttpRequest) -> JsonResponse:
    """Serve one grid point's weather for the latest run, for the point sheet.

    Args:
        request: The incoming request; ``?run=`` names the page's run,
            ``?lon=`` and ``?lat=`` the tapped dot.

    Returns:
        The ``services/point.py`` payload as JSON, gzipped when the client
        accepts it.

    Raises:
        Http404: The reader has no access (staff, or the ``weather_page``
            flag, SNOW-1707); ``?run=`` is missing, not a date or no longer
            the latest complete run; ``?lon=`` or ``?lat=`` is not a
            coordinate; or no grid point is there.

    """
    run = _json_run(request)
    lon = _coordinate(request, "lon", 180.0)
    lat = _coordinate(request, "lat", 90.0)
    if lon is None or lat is None:
        raise Http404
    payload = point_payload(run, lon, lat)
    if payload is None:
        raise Http404
    return JsonResponse(payload)


def robots(request: HttpRequest) -> HttpResponse:
    """Serve the weather host's ``/robots.txt``: disallow everything.

    Args:
        request: The incoming request, on the weather host.

    Returns:
        The ``text/plain`` robots body.

    """
    return HttpResponse(
        "User-agent: *\nDisallow: /\n", content_type="text/plain; charset=utf-8"
    )
