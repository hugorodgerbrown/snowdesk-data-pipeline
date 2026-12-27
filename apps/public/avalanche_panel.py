"""
apps/public/avalanche_panel.py — Your regions, in the phone's Avalanche panel.

SNOW-1751. The Avalanche tab of the phone's bar by subject (SNOW-1754) opens
a panel over the map. Its switches are part of the page; the regions under
them are this fragment, which ``static/js/subject_panel_body.js`` asks
for as the panel opens and again as the map's day changes.

One row per region, where Today has one card per place: three resorts in one
region share one bulletin. A region is listed because the reader follows it,
follows a resort in it, or has a saved trip that crosses it that day, the
reads Today makes (``alerts.account_places``, ``alerts.trip_places``). A
dropped pin adds none, as in Today.

A to Z and never by danger, so a region stays where it was yesterday. The
first three show; "Show all" names the region with the highest danger and
opens the full list, grouped by country with who released its bulletin and
when (``today_body.country_sections``).

A region with no rating says why in words. Nothing here reads as safe.

WHICH DAY. ``?d=`` is the map's day. Without it the server answers today and
names it in ``HX-Trigger`` (``snowdesk:today-shown``), which is how an alert
opens the panel: the date row then moves there, as for the Today card.

It lives beside ``today_body`` and not in ``apps/map``, which may not import
Today's builders (tests/map/test_boundary.py).

The fragment holds one reader's regions, so it is ``private, no-store``.
"""

from __future__ import annotations

import datetime
import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control
from django.utils.formats import date_format
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods

from apps.accounts.services.time_zone import account_zone
from apps.bulletins.models import RegionDayRating
from apps.bulletins.services import alerts as alerts_service
from apps.bulletins.services.alert_wording import ALERT_TZ
from apps.core.decorators import require_htmx
from apps.favourites.device import device_ratelimit, posted_favourites
from apps.favourites.models import Favourite
from apps.public.alert_views import TODAY_SHOWN_EVENT
from apps.public.today_body import TodaySection, country_sections
from apps.regions.models import MicroRegion

logger = logging.getLogger(__name__)

# How many regions the panel's first view lists before "Show all".
FIRST_REGIONS = 3

# Danger from least to most, then the sub-level inside a level.
_LEVELS = ("low", "moderate", "considerable", "high", "very_high")
_SUBLEVELS = ("-", "=", "+")


@dataclass(frozen=True)
class FollowedRegions:
    """The reader's regions for one day.

    Attributes:
        rows: Every region, A to Z.
        sections: The same rows by country, as Today groups its cards.
        highest: The row with the highest danger, the first of equals, or
            None when none is rated.

    """

    rows: list[dict[str, Any]] = field(default_factory=list)
    sections: list[TodaySection] = field(default_factory=list)
    highest: dict[str, Any] | None = None

    @property
    def has_more(self) -> bool:
        """Return whether the first view leaves any out."""
        return len(self.rows) > FIRST_REGIONS

    @property
    def only_section(self) -> TodaySection | None:
        """Return the one country every region is in, or None for several."""
        return self.sections[0] if len(self.sections) == 1 else None

    def to_string(self) -> str:
        """Return the list in one line, for logs and test failures."""
        return f"{len(self.rows)} regions in {len(self.sections)} countries"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def _letters(name: str) -> str:
    """Return a name's letters and digits alone: "Saas-Fee" is "Saas Fee"."""
    return "".join(filter(str.isalnum, name)).casefold()


def _names_by_region(
    places: Iterable[alerts_service.AlertPlace],
) -> dict[int, set[str]]:
    """Return the names that put each region in the list, by region pk.

    A name that only repeats the region's own adds nothing to the row.
    """
    out: dict[int, set[str]] = {}
    for place in places:
        for region in place.covered:
            out.setdefault(region.pk, set()).update(
                label
                for label in place.labels
                if _letters(label) != _letters(region.name)
            )
    return out


def _message(
    rating: RegionDayRating | None, day: datetime.date, today: datetime.date
) -> str:
    """Return why a region has no level for the day, or "" when it has one."""
    if rating is not None and rating.source_bulletin is not None:
        if rating.max_rating != RegionDayRating.Rating.NO_RATING:
            return ""
        return _("No danger rating")
    if day > today:
        return _("%(weekday)s's bulletin isn't out yet.") % {
            "weekday": date_format(day, "l")
        }
    return _("No bulletin for this day.")


def _danger(row: dict[str, Any]) -> tuple[int, int]:
    """Order rows by level, then sub-level; an unrated row is below them all."""
    rating = row["rating"]
    if rating is None or rating.max_rating not in _LEVELS:
        return (-1, -1)
    sub = rating.max_subdivision
    # A provider with no sub-levels stands where "=" does.
    return (
        _LEVELS.index(rating.max_rating),
        _SUBLEVELS.index(sub) if sub in _SUBLEVELS else 1,
    )


def build_followed_regions(
    user: Any,
    day: datetime.date,
    today: datetime.date,
    device: list[Favourite] | None = None,
) -> FollowedRegions:
    """Build Your regions for a reader and a day.

    Args:
        user: The reader.
        day: The day the map is showing.
        today: The local date, which tells "not out yet" from "none".
        device: A guest's favourites, posted by their device (SNOW-1760);
            read only for a reader with no account.

    Returns:
        One row per region. The query count does not grow with the list.

    """
    if user.is_authenticated:
        places = [
            *alerts_service.account_places(user, alerts_only=False),
            *alerts_service.trip_places(user, day),
        ]
    else:
        places = alerts_service.favourite_places(
            favourite
            for favourite in reversed(device or [])
            if favourite.is_region_pin
            or (favourite.resort is not None and not favourite.is_retired_resort)
        )
    names = _names_by_region(places)
    if not names:
        return FollowedRegions()
    ratings = {
        rating.region_id: rating
        for rating in RegionDayRating.objects.filter(
            region_id__in=names, date=day
        ).select_related("source_bulletin")
    }
    # A trip's regions come without their country, so one read joins them all.
    regions = MicroRegion.objects.select_related("subregion__major").in_bulk(names)
    rows: list[dict[str, Any]] = []
    for pk, region in regions.items():
        rating = ratings.get(pk)
        bulletin = rating.source_bulletin if rating is not None else None
        message = _message(rating, day, today)
        rows.append(
            {
                "label": region.name,
                "names": ", ".join(sorted(names[pk], key=str.casefold)),
                "region_id": region.region_id,
                "url": region.get_absolute_url(day),
                "country": region.subregion.major.country.upper(),
                "rating": None if message else rating,
                "message": message,
                "source": bulletin.source if bulletin is not None else "",
                "released_at": bulletin.issued_at if bulletin is not None else None,
            }
        )
    rows.sort(key=lambda row: (row["label"].casefold(), row["region_id"]))
    zone = account_zone(user.account) if getattr(user, "account", None) else ALERT_TZ
    # max() keeps the first of equals, so a tie goes to A before B.
    highest = max(rows, key=_danger)
    return FollowedRegions(
        rows=rows,
        sections=country_sections(rows, zone),
        highest=highest if _danger(highest)[0] >= 0 else None,
    )


def next_day_is_out(rows: list[dict[str, Any]], day: datetime.date) -> bool:
    """Return whether any listed region has a bulletin for the day after.

    Args:
        rows: The regions listed for ``day``.
        day: The day they are listed for.

    """
    return RegionDayRating.objects.filter(
        region__region_id__in=[row["region_id"] for row in rows],
        date=day + datetime.timedelta(days=1),
        source_bulletin__isnull=False,
    ).exists()


@require_htmx
@require_http_methods(["GET", "POST"])
@device_ratelimit
def avalanche_panel_partial(request: HttpRequest) -> HttpResponse:
    """Render Your regions for the day the map is showing.

    Args:
        request: The incoming HTMX request; ``?d=`` is the day. Without it
            the answer is for today, and names it in ``HX-Trigger``. A
            guest's device posts its saves (SNOW-1760); an account's are
            read here and a body is ignored.

    Returns:
        ``public/partials/_avalanche_panel_body.html``, ``private,
        no-store``; 400 for a malformed day or saves, 429 past a guest's
        rate limit.

    """
    device: list[Favourite] | HttpResponse = []
    if request.method == "POST" and not request.user.is_authenticated:
        device = posted_favourites(request)
    if isinstance(device, HttpResponse):
        return device
    today = timezone.localdate()
    asked = request.GET.get("d") or ""
    try:
        day = datetime.date.fromisoformat(asked) if asked else today
    except ValueError:
        return JsonResponse({"error": "bad_date"}, status=400)
    regions = build_followed_regions(request.user, day, today, device)
    next_day = day + datetime.timedelta(days=1)
    response = render(
        request,
        "public/partials/_avalanche_panel_body.html",
        {
            "day": day,
            "regions": regions,
            "first_rows": regions.rows[:FIRST_REGIONS],
            "next_day": next_day
            if day == today and regions.rows and next_day_is_out(regions.rows, day)
            else None,
            "signin_url": (
                f"{reverse('accounts:sign_in')}?next="
                f"{quote(reverse('public:map') + '?tab=avalanche', safe='/')}"
            ),
        },
    )
    if not asked:
        response["HX-Trigger"] = json.dumps(
            {TODAY_SHOWN_EVENT: {"date": day.isoformat()}}
        )
    patch_cache_control(response, private=True, no_store=True)
    return response
