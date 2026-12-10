"""
apps/weather_site/views.py — the staff storm page and its map fragment (SNOW-1655).

* ``storm_page`` — the page: the run's title, the map on one day and a card
  per country telling its storm. ``?run=`` picks a run (default: the latest
  complete one) and ``?day=`` the map's day (default: the first storm day).
* ``storm_map`` — the map for another day, swapped in by htmx when a day
  line is tapped. Each day line's ``href`` is the full page for that day,
  so the page works without it.
* ``robots`` — the host's ``/robots.txt``: nothing here is for a crawler.

Staff only: anyone else gets the not-found page, so the page does not
admit it exists.
"""

from __future__ import annotations

import datetime as dt
import logging
from typing import Any

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET

from apps.core.decorators import require_htmx
from apps.weather_site.services import map_svg, narrative
from apps.weather_site.services.story import Story, load_story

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


# The border toggles: (EAWS level, label, on at first). National borders
# are always drawn. Labels are lazy so they translate per request.
BORDER_LEVELS = (
    ("l1", _("Major regions (L1)"), True),
    ("l2", _("Sub-regions (L2)"), False),
    ("l4", _("Micro-regions (L4)"), False),
)


def _map_context(story: Story, day: dt.date | None) -> dict[str, Any]:
    """Return the map's template context for one day.

    Args:
        story: The run.
        day: The map's day.

    Returns:
        The geometry, the legend and the day it shows.

    """
    outlines = map_svg.outlines(story.region_ids)
    wind = story.wind.get(day) if day else None
    box, wind_arrows = map_svg.wind_frame(map_svg.view_box(story, outlines), wind)
    stormy = {
        candidate.first_day + dt.timedelta(days=n)
        for candidate in story.candidates
        for n in range((candidate.last_day - candidate.first_day).days + 1)
    }
    return {
        "map_day": day,
        "map_run": story.run,
        "map_wind": wind,
        "wind_arrows": wind_arrows,
        "day_tabs": [
            {"day": each, "storm": each in stormy, "selected": each == day}
            for each in story.days
        ],
        "borders": map_svg.borders(),
        "page_url": reverse("storm_page"),
        "map_url": reverse("storm_map"),
        "view_box": box,
        "ground": map_svg.ground_path(),
        "dots": map_svg.dots(story, day) if day else [],
        "outlines": outlines,
        "bands": map_svg.BANDS,
        "dry_fill": map_svg.DRY_FILL,
    }


def _day_for(story: Story, request: HttpRequest) -> dt.date | None:
    """Return the map's day: the one asked for if in the run, else the opening day."""
    day = _date(request, "day")
    if day is not None and day in story.days:
        return day
    return story.opening_day()


@require_GET
def storm_page(request: HttpRequest) -> HttpResponse:
    """Render the storm page for one run.

    Args:
        request: The incoming request; ``?run=`` and ``?day=`` are optional.

    Returns:
        The page.

    Raises:
        Http404: The reader is not staff.

    """
    _require_staff(request)
    story = load_story(_date(request, "run"))
    day = _day_for(story, request)
    heading, dates = narrative.title(story.lead)
    cards = [
        {
            "story": country,
            "lead": narrative.lead(country, story.run) if story.run else "",
            "lines": narrative.day_lines(country),
        }
        for country in story.countries
    ]
    context = {
        "story": story,
        "heading": heading,
        "dates": dates,
        "cards": cards,
        "border_levels": BORDER_LEVELS,
        "page_url": reverse("storm_page"),
        "map_url": reverse("storm_map"),
        **_map_context(story, day),
    }
    return render(request, "weather_site/storm_page.html", context)


@require_GET
@require_htmx
def storm_map(request: HttpRequest) -> HttpResponse:
    """Render the map for one day of one run, for htmx to swap in.

    Args:
        request: An htmx request with ``?run=`` and ``?day=``.

    Returns:
        The map fragment.

    Raises:
        Http404: The reader is not staff.

    """
    _require_staff(request)
    story = load_story(_date(request, "run"))
    return render(
        request,
        "weather_site/_storm_map.html",
        _map_context(story, _day_for(story, request)),
    )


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
