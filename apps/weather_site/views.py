"""
apps/weather_site/views.py — the staff weather page (SNOW-1655, SNOW-1690).

* ``weather_page`` — the page: a heading for the map's day, the map on
  that day and, under it, the week's snowfall by climate band, Northern,
  Inner and Southern Alps, and day, as snow symbols (``services/snowfall.py``;
  Hugo, 18 Dec 2026, retiring SNOW-1690's band cards). Each day's heading,
  wind line and storm outlines follow the day shown (Hugo, 18 Dec 2026),
  and the forecast-run arrows sit in a staff line at the foot. ``?run=``
  picks a run (default: the latest complete one) and ``?day=`` the map's
  day (default: the first storm day, else tomorrow).
  Every day of the run is in the page at once, so ``static/js/storm_days.js``
  switches days with no request (SNOW-1661). The map is MapLibre on the
  swisstopo winter basemap (SNOW-1665), drawn by ``static/js/storm_map.js``
  from the GeoJSON ``services/map_layers.py`` builds, with the winter
  style carried past the Swiss border as the GPX Explorer does
  (``apps.public.map_shared.beyond_switzerland_context``). Each day link's
  ``href`` is the full page for that day. The fronts ``detect_fronts``
  stored for the run (SNOW-1676) are drawn as lines and summed up under
  each day's heading, both marked Beta: they are a first sketch, read in
  one query on every request beside the cached story.
* ``robots`` — the host's ``/robots.txt``: nothing here is for a crawler.

Staff only: anyone else gets the not-found page, so the page does not
admit it exists.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from django.conf import settings
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_GET

from apps.public.map_shared import beyond_switzerland_context
from apps.weather.models import Front
from apps.weather_site.services import map_layers, narrative, snowfall
from apps.weather_site.services.story import Story, cached_story

logger = logging.getLogger(__name__)


def _require_staff(request: HttpRequest) -> None:
    """Raise ``Http404`` unless the request is from signed-in staff.

    Args:
        request: The incoming request.

    Raises:
        Http404: The reader is not staff.

    """
    if not (request.user.is_authenticated and request.user.is_staff):
        raise Http404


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


def _run_fronts(story: Story) -> list[Front]:
    """Return the run's fronts, with only the fields the page reads.

    Args:
        story: The run.

    Returns:
        Its front snapshots; none without a run.

    """
    if story.run is None:
        return []
    return list(
        Front.objects.for_run(story.run)
        .only("valid_to", "kind", "points", "mean_direction_deg")
        .order_by("valid_to", "kind")
    )


def _map_context(story: Story, day: dt.date | None) -> dict[str, Any]:
    """Return the map's template context: every day of the run, one selected.

    Args:
        story: The run.
        day: The day the map opens on.

    Returns:
        The map's GeoJSON under ``map_layers`` (dots, storm outlines and
        fronts for every day, and the bounds), ``map_borders`` and
        ``map_climate_bands`` (not per day), the winter style's URL, the
        legend with the climate bands' key, and one entry per day under
        ``map_days`` with its title, wind, wind arrows and fronts.

    """
    fronts = _run_fronts(story)
    front_days = map_layers.front_days(fronts, story.days)
    map_days = []
    for each in story.days:
        wind = story.wind.get(each)
        map_days.append(
            {
                "day": each,
                "storm": bool(story.storms_on(each)),
                "selected": each == day,
                "title": narrative.day_title(story, each),
                "wind": wind,
                "wind_arrows": map_layers.wind_arrows(wind),
                "fronts": front_days.get(each, []),
            }
        )
    return {
        "map_day": day,
        "map_run": story.run,
        "map_days": map_days,
        "map_layers": {
            "dots": map_layers.dots(story),
            "outlines": map_layers.outlines(story.region_days),
            "fronts": map_layers.fronts(fronts, story.days),
            "bounds": map_layers.bounds(story),
        },
        "map_borders": map_layers.borders(),
        "map_climate_bands": map_layers.climate_bands(),
        "climate_key": map_layers.CLIMATE_KEY,
        "map_style_url": settings.BASEMAP_STYLES["swisstopo_winter"],
        "page_url": reverse("weather_page"),
        "bands": map_layers.BANDS,
        "dry_fill": map_layers.DRY_FILL,
    }


def _day_for(story: Story, request: HttpRequest) -> dt.date | None:
    """Return the map's day: the one asked for if in the run, else the opening day."""
    day = _date(request, "day")
    if day is not None and day in story.days:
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
        Http404: The reader is not staff.

    """
    _require_staff(request)
    story = cached_story(_date(request, "run"))
    day = _day_for(story, request)
    title = narrative.day_title(story, day) if day else None
    context = {
        "story": story,
        "title": title,
        "snowfall": snowfall.table(story, day),
        **_map_context(story, day),
        **beyond_switzerland_context(request),
    }
    return render(request, "weather_site/weather_page.html", context)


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
