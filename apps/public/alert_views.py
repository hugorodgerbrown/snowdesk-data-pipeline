"""
apps/public/alert_views.py — The Today page, where every alert lands.

SNOW-1328 built it as the alert landing page; SNOW-1497 made it a page of
its own.

``/today/`` lists the bulletin for every place the signed-in person follows:
one card each, A–Z, with that day's danger tile, level and how it moved
since the day before, the avalanche problems with their aspects and heights,
the forecast new snow, the provider and when it released the bulletin, and
links to the map and the provider's own bulletin. Every alert opens it
(Hugo, 2026-11-12): the alert itself only says a bulletin is out.

Which day: today, until any followed place has tomorrow's bulletin (the
evening release), then tomorrow, with a Today · Tomorrow switch either way
(``?day=today`` / ``?day=next``). A place still waiting keeps its card and
says so.

``/today/<date>/`` takes that date as today, to check what the page showed
on a past day (Hugo, 2026-11-14). It opens on the date itself, since every
past day already has the next day's bulletin, and the switch offers the day
after. ``/alerts/<date>/`` redirects there, so an alert sent before SNOW-1497
still opens the day it named.

Nothing is merged or summarised: two favourites in one region are two cards,
and a trip crossing several regions is a card per region. A saved trip on
that day is a card too (SNOW-947), and its link opens the trip. Every region
pin and saved resort is listed, alert switch on or off; dropped pins are not.

Not flag-gated, and open to a visitor, who sees what the page is for and a
way to sign in.

SNOW-1507: the cards are built by ``apps.public.today_body`` and drawn by
``public/partials/_today_body.html``, which the map's Today card
(``today_sheet_partial``, ``/partials/today/``) renders too: one body, two
containers. The page keeps its frame: the another-day strip, the
Today · Tomorrow switch and the title.
"""

from __future__ import annotations

import datetime
import json
import logging
from urllib.parse import quote

from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.core.decorators import require_htmx
from apps.public.today_body import DayChoice, build_today_body

logger = logging.getLogger(__name__)

# The HX-Trigger event naming the day the Today card opened on (SNOW-1507).
TODAY_SHOWN_EVENT = "snowdesk:today-shown"


def _parse_day(day: str) -> datetime.date:
    """
    Return a ``YYYY-MM-DD`` path segment as a date.

    Args:
        day: The segment.

    Returns:
        The date.

    Raises:
        Http404: For a malformed date.

    """
    try:
        return datetime.date.fromisoformat(day)
    except ValueError as exc:
        raise Http404 from exc


def alerts_day(request: HttpRequest, day: str) -> HttpResponse:
    """
    Send an alert link from before SNOW-1497 to the Today page on its day.

    Args:
        request: The incoming request.
        day: ``YYYY-MM-DD``.

    Returns:
        A permanent redirect to ``/today/<day>/``.

    Raises:
        Http404: For a malformed date.

    """
    target = _parse_day(day)
    return redirect("public:today_as_of", day=target.isoformat(), permanent=True)


def today(request: HttpRequest, day: str | None = None) -> HttpResponse:
    """
    Render the Today page: every followed place's bulletin for one day.

    Args:
        request: The incoming request.
        day: ``YYYY-MM-DD`` to take as today, or None for the real today.

    Returns:
        The page.

    Raises:
        Http404: For a malformed date.

    """
    real_today = timezone.localdate()
    as_of = real_today if day is None else _parse_day(day)
    base_url = (
        reverse("public:today")
        if day is None
        else reverse("public:today_as_of", kwargs={"day": as_of.isoformat()})
    )
    asked = request.GET.get("day")
    choice: DayChoice
    if asked == "next":
        choice = "next"
    elif asked == "today" or day is not None:
        choice = "today"
    else:
        choice = None
    body = build_today_body(request.user, as_of, choice)
    switch = []
    if body.signed_in and (body.has_next or body.shown == body.next_day):
        switch = [
            {
                "label": _("Today · %(day)s") % {"day": date_format(as_of, "D j")},
                "href": f"{base_url}?day=today",
                "selected": body.shown == as_of,
            },
            {
                "label": _("Tomorrow · %(day)s")
                % {"day": date_format(body.next_day, "D j")},
                "href": f"{base_url}?day=next",
                "selected": body.shown == body.next_day,
            },
        ]
    context: dict = {
        "another_day": as_of != real_today,
        "as_of": as_of,
        "today_url": reverse("public:today"),
        "body": body,
        "rows": body.rows,
        "switch": switch,
        "target_date": body.shown,
        "heading": body.heading,
    }
    return render(request, "public/today.html", context)


@require_htmx
def today_sheet_partial(request: HttpRequest) -> HttpResponse:
    """
    Render the map's Today card: the Today page's cards for one day.

    ``?d=YYYY-MM-DD`` is the map's day. Today and tomorrow read as the page
    reads them (``/today/`` and ``/today/?day=next``); any other day as the
    page taking that day as today (``/today/<day>/``), so a day shows the
    same cards in both containers. Without ``?d`` the alert's rule picks
    the day (``alerts.today_target``), and a signed-in reader's response
    names it in ``HX-Trigger`` (``snowdesk:today-shown``), which
    static/js/today_panel.js moves the map's date row to.

    A visitor gets 200 and the page's own sign-in prompt: the card is drawn
    for every reader.

    Args:
        request: The incoming HTMX request.

    Returns:
        ``public/partials/_today_sheet_body.html``.

    Raises:
        Http404: For a malformed ``?d``.

    """
    real_today = timezone.localdate()
    asked = request.GET.get("d") or ""
    choice: DayChoice
    if not asked:
        as_of, choice = real_today, None
    else:
        target = _parse_day(asked)
        if target == real_today:
            as_of, choice = real_today, "today"
        elif target == real_today + datetime.timedelta(days=1):
            as_of, choice = real_today, "next"
        else:
            as_of, choice = target, "today"
    body = build_today_body(request.user, as_of, choice)
    response = render(
        request,
        "public/partials/_today_sheet_body.html",
        {
            "body": body,
            "rows": body.rows,
            "target_date": body.shown,
            # Sign in comes back to the map with this card open, not to
            # this fragment's own URL.
            "sign_in_url": (
                f"{reverse('accounts:sign_in')}?next="
                f"{quote(reverse('public:map') + '?panel=today', safe='/')}"
            ),
        },
    )
    if not asked and body.signed_in:
        response["HX-Trigger"] = json.dumps(
            {TODAY_SHOWN_EVENT: {"date": body.shown.isoformat()}}
        )
    # A reader's own places: never stored by a shared cache.
    patch_cache_control(response, private=True, no_store=True)
    return response
