"""
apps/weather_site/views.py — the staff storm page and its map fragment (SNOW-1655).

* ``storm_page`` — the page: the run's title, the map on one day and a card
  per country telling its storm. ``?run=`` picks a run (default: the latest
  complete one) and ``?day=`` the map's day (default: the first storm day).
  Every day of the run is drawn into the map at once, each day's dots
  and wind in its own layer, so ``static/js/storm_days.js`` switches days
  with no request (SNOW-1661). Each day link's ``href`` is the full page
  for that day, so the page works without it.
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

from apps.weather_site.services import map_svg, narrative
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


# The border toggles: (EAWS level, label, on at first). National borders
# are always drawn. Labels are lazy so they translate per request.
BORDER_LEVELS = (
    ("l1", _("Major regions (L1)"), True),
    ("l2", _("Sub-regions (L2)"), False),
    ("l4", _("Micro-regions (L4)"), False),
)


def _map_context(story: Story, day: dt.date | None) -> dict[str, Any]:
    """Return the map's template context: every day of the run, one selected.

    Args:
        story: The run.
        day: The day the map opens on.

    Returns:
        The geometry, the legend and one entry per day under ``map_days``,
        each with its own dots, wind, arrows and viewBox.

    """
    outlines = map_svg.outlines(story.region_ids)
    base_box = map_svg.view_box(story, outlines)
    stormy = {
        candidate.first_day + dt.timedelta(days=n)
        for candidate in story.candidates
        for n in range((candidate.last_day - candidate.first_day).days + 1)
    }
    map_days = []
    for each in story.days:
        wind = story.wind.get(each)
        box, arrows = map_svg.wind_frame(base_box, wind)
        map_days.append(
            {
                "day": each,
                "storm": each in stormy,
                "selected": each == day,
                "wind": wind,
                "wind_arrows": arrows,
                "view_box": box,
                "dots": map_svg.dots(story, each),
            }
        )
    shown = next((entry for entry in map_days if entry["selected"]), None)
    return {
        "map_day": day,
        "map_run": story.run,
        "map_days": map_days,
        "view_box": shown["view_box"] if shown else base_box,
        "borders": map_svg.borders(),
        "page_url": reverse("storm_page"),
        "ground": map_svg.ground_path(),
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
    story = cached_story(_date(request, "run"))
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
        **_map_context(story, day),
    }
    return render(request, "weather_site/storm_page.html", context)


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
