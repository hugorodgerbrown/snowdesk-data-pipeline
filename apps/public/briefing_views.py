"""
apps/public/briefing_views.py — The daily social briefing's two pages (SNOW-1630).

- ``/_briefing/<slug>/<YYYY-MM-DD>/`` (``briefing_preview``): staff only. All
  five slides scaled down, a link to each at full size and the caption in a
  read-only textarea, to check a day's post before it goes out. With no
  bulletin for the day it says so and renders no slide.
- ``/social/briefing/<slug>/<YYYY-MM-DD>/<n>/`` (``briefing_slide``): one
  slide at exactly 1080 × 1350 and nothing else, the page a later ticket
  screenshots. Public, because it shows only public data and the screenshot
  job must reach it without a session; ``noindex``, no share card, and
  nothing links to it but the staff page. 404 for an unknown resort, a bad
  date, a slide outside 1–5 or no bulletin.

No JavaScript and no htmx on either. The slides are built by
``apps.public.social_briefing``; why the copy is templated:
docs/decisions/the-social-briefing-is-templated.md.
"""

from __future__ import annotations

import datetime
import logging

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, render

from apps.core.admin_urls import staff_member_required
from apps.public.social_briefing import SLIDE_COUNT, build_briefing, build_caption
from apps.regions.models import Resort

logger = logging.getLogger(__name__)

# The slide partials, by slide number.
SLIDE_TEMPLATES: dict[int, str] = {
    1: "public/social/_slide_cover.html",
    2: "public/social/_slide_snow.html",
    3: "public/social/_slide_problems.html",
    4: "public/social/_slide_weather.html",
    5: "public/social/_slide_snowpack.html",
}


def _resort_and_day(slug: str, day_str: str) -> tuple[Resort, datetime.date]:
    """Resolve a briefing URL's resort and day, or raise 404.

    Args:
        slug: The resort's slug.
        day_str: The ``YYYY-MM-DD`` segment.

    Returns:
        The resort, with its region and pin loaded, and the day.

    Raises:
        Http404: The date is malformed or no resort has the slug.

    """
    try:
        day = datetime.date.fromisoformat(day_str)
    except ValueError as exc:
        raise Http404("Not a date") from exc
    resort = get_object_or_404(
        Resort.objects.select_related("region", "location"), slug=slug
    )
    return resort, day


@staff_member_required
def briefing_preview(request: HttpRequest, slug: str, day: str) -> HttpResponse:
    """Render a day's five slides, scaled down, with the caption.

    Args:
        request: The staff request.
        slug: The resort's slug.
        day: The ``YYYY-MM-DD`` day.

    Returns:
        The preview page; it says "No bulletin for this day" and renders no
        slide when the region has none.

    """
    resort, target = _resort_and_day(slug, day)
    briefing = build_briefing(resort, target)
    slides = []
    if briefing is not None:
        slides = [
            {"number": n, "template": template, "day": target.isoformat()}
            for n, template in SLIDE_TEMPLATES.items()
        ]
    return render(
        request,
        "public/social/briefing.html",
        {
            "resort": resort,
            "day": target,
            "briefing": briefing,
            "slides": slides,
            "caption": build_caption(briefing) if briefing is not None else "",
        },
    )


def briefing_slide(request: HttpRequest, slug: str, day: str, n: int) -> HttpResponse:
    """Render one slide at 1080 × 1350, alone on its page.

    Args:
        request: The request; no session is needed.
        slug: The resort's slug.
        day: The ``YYYY-MM-DD`` day.
        n: The slide, 1–5.

    Returns:
        The slide page.

    Raises:
        Http404: Unknown resort, bad date, ``n`` outside 1–5 or no bulletin.

    """
    if not 1 <= n <= SLIDE_COUNT:
        raise Http404("No such slide")
    resort, target = _resort_and_day(slug, day)
    briefing = build_briefing(resort, target)
    if briefing is None:
        raise Http404("No bulletin for this day")
    return render(
        request,
        "public/social/slide.html",
        {"briefing": briefing, "slide_template": SLIDE_TEMPLATES[n], "number": n},
    )
