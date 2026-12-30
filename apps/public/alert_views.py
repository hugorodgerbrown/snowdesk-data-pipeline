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
``public/partials/_today_body.html``, which the map's old Today card
(``today_sheet_partial``, ``/partials/today/``) renders too: one body, two
containers. Nothing on the map has asked for that one since SNOW-1779; it is
kept for one release, for a map left open across the deploy. The page keeps
its frame: the another-day strip, the Today · Tomorrow switch and the title.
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
from apps.public.today_body import DayChoice, TodayBody, build_today_body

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
    # SNOW-1751: the phone's bar by subject opens the map's Avalanche panel
    # in place of this page (static/js/today_to_map.js). Only a day the
    # reader's address chose is named; the panel finds today itself.
    in_the_panel = "panel=today"
    if day is not None or choice == "next":
        in_the_panel = f"tab=avalanche&d={body.shown.isoformat()}"
    context: dict = {
        "map_url": f"{reverse('public:map')}?{in_the_panel}",
        "another_day": as_of != real_today,
        "as_of": as_of,
        "today_url": reverse("public:today"),
        "body": body,
        "sections": body.sections,
        "switch": switch,
        "target_date": body.shown,
        "heading": body.heading,
    }
    return render(request, "public/today.html", context)


def _day_word(day: datetime.date, real_today: datetime.date) -> str:
    """
    Return the word for a day against the server's today, or "".

    Args:
        day: The day.
        real_today: The server's today.

    Returns:
        "Today", "Tomorrow" or "Yesterday", or "" for any other day.

    """
    words = {
        real_today: _("Today"),
        real_today + datetime.timedelta(days=1): _("Tomorrow"),
        real_today - datetime.timedelta(days=1): _("Yesterday"),
    }
    return words.get(day, "")


def _day_head(body: TodayBody, real_today: datetime.date) -> dict | None:
    """
    Return the Today card's title for its day, and the days it can pick.

    The title names the day the cards are for, on one line: "Today
    Tue 1 Dec", "Tomorrow Wed 2 Dec", "Yesterday Mon 30 Nov", or the date
    alone (Hugo, 1 Dec 2026). On the real today or tomorrow, once tomorrow
    has a bulletin for a followed place, the title is a dropdown offering
    both days; any other day is the date row's alone.

    Args:
        body: What the card shows.
        real_today: The server's today.

    Returns:
        ``{"word", "date", "choices"}``, each choice ``{"value", "word",
        "date", "checked"}`` and ``choices`` empty without a pick; None
        for a visitor, whose title stays "Today".

    """
    if not body.signed_in:
        return None
    choices = []
    next_out = body.has_next or body.shown == body.next_day
    if body.as_of == real_today and next_out:
        choices = [
            {
                "value": day.isoformat(),
                "word": _day_word(day, real_today),
                "date": date_format(day, "D j M"),
                "checked": body.shown == day,
            }
            for day in (body.as_of, body.next_day)
        ]
    return {
        "word": _day_word(body.shown, real_today),
        "date": date_format(body.shown, "D j M"),
        "choices": choices,
    }


@require_htmx
def today_sheet_partial(request: HttpRequest) -> HttpResponse:
    """
    Render the map's Today card: the Today page's cards for one day.

    Kept for one release (SNOW-1779): the Avalanche panel took the card's
    place, and only a map left open across the deploy asks for this. Remove
    it, its URL and its templates after the next production release.

    ``?d=YYYY-MM-DD`` is the map's day. Today and tomorrow read as the page
    reads them (``/today/?day=today`` and ``/today/?day=next``); any other
    day as the page taking that day as today (``/today/<day>/``), so a day
    shows the same cards in both containers. Without ``?d`` it is today,
    whether or not tomorrow's bulletin is out (Hugo, 1 Dec 2026), and a
    signed-in reader's response names it in ``HX-Trigger``
    (``snowdesk:today-shown``), which the card's script moved the
    map's date row to.

    The card's title names the day the cards are for (``day_head``), and
    once tomorrow's bulletin is out, on today or tomorrow, it is a dropdown
    of both days; picking one moves the date row, which the card follows.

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
        as_of, choice = real_today, "today"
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
            "sections": body.sections,
            "target_date": body.shown,
            "day_head": _day_head(body, real_today),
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
