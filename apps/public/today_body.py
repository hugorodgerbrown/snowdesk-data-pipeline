"""
apps/public/today_body.py — What Today shows: one builder, two containers.

SNOW-1507. The Today page (``/today/``, ``public:today``) and the map's
Today card (``public:today_sheet_partial``) show the same cards, so both
call ``build_today_body`` and render ``public/partials/_today_body.html``
around it (docs/decisions/today-is-one-body-in-two-shells.md, after
docs/decisions/the-sheet-is-the-page.md). Moved here from
``apps/public/alert_views.py``, where SNOW-1328 and SNOW-1497 built it.

One card per name a place is followed by, per region it covers, A–Z, with
that day's danger tile, level and how it moved since the day before, the
avalanche problems with their aspects and heights, the forecast new snow,
the provider and when it released the bulletin, and a link to the map (or
the trip, SNOW-947).

Every card, waiting or not, also carries its region's snow strip
(SNOW-1574, ``apps.weather.services.snow_strip``): a bar for each of the
seven days before the real today, today and the three days after, read at
the region's centroid location as ``alerts.forecast_new_snow`` reads its
line. ``build_today_body`` reads every card's centroid rows in one query.

Which day: ``as_of`` is taken as today. With no choice it is today until
any followed place has tomorrow's bulletin (the evening release), then
tomorrow (``alerts.today_target``); ``"today"`` and ``"next"`` pick one.
A place still waiting keeps its card and says so. On tomorrow, a trip on
``as_of`` keeps its own card, labelled with its day, so the alert announcing
it does not lose it.

Sections (SNOW-1621): the cards are grouped by the country of their region
(``MajorRegion.country``), one ``TodaySection`` per country, so an evening
when one country's bulletin is out before another's says so. A country
counts as released once any of its cards has the shown day's bulletin, and
its other cards keep their "isn't out yet" line. Released countries come
first, in release order; waiting ones follow, A–Z, headed "not yet
available". Austria and Italy are apart although ALBINA releases both. The
heading's release time is in the reader's zone (``account_zone``). Cards
inside a section stay A–Z, and ``card_count`` counts every section, so a
card folds exactly as it did before the sections.

A visitor gets the signed-out body (``signed_in=False``, no cards): both
containers then show the page's own sign-in prompt.
"""

from __future__ import annotations

import datetime
import logging
from dataclasses import dataclass, field
from typing import Any, Literal

from django.urls import reverse
from django.utils import timezone
from django.utils.formats import date_format
from django.utils.translation import gettext as _

from apps.accounts.services.time_zone import account_zone
from apps.bulletins.models import Bulletin
from apps.bulletins.services import alerts as alerts_service
from apps.bulletins.services.alert_wording import (
    ALERT_TZ,
    hhmm,
    level_word,
    new_snow,
    provider_name,
    trend,
)
from apps.bulletins.services.bulletin_change import BulletinState, summarise_change
from apps.public.bulletin_panels import headline_tile, problem_cards_for_bulletin
from apps.regions.countries import country_name
from apps.regions.models import MicroRegion
from apps.weather.models import Weather
from apps.weather.services.snow_strip import (
    AHEAD_DAYS,
    PAST_DAYS,
    SnowRow,
    SnowStrip,
    build_snow_strip,
    local_today,
)

logger = logging.getLogger(__name__)

# Which day the caller asks for: as_of, the day after, or the alert's rule.
DayChoice = Literal["today", "next"] | None

# Each centroid location's Weather rows over the strip's window, by its id.
SnowRows = dict[int, list[SnowRow]]


@dataclass(frozen=True)
class TodaySection:
    """One country's cards on Today (SNOW-1621).

    Attributes:
        country: The ISO 3166-1 alpha-2 code, upper case ("CH").
        name: The country's name in the active language.
        provider: Who released its bulletin ("SLF"), or "" while waiting.
        released_at: The earliest release among its cards, or None while
            no card has the day's bulletin.
        released: The release time in the reader's zone ("16:00"), or "".
        rows: Its cards' contexts, A–Z by label.

    """

    country: str
    name: str
    provider: str = ""
    released_at: datetime.datetime | None = None
    released: str = ""
    rows: list[dict[str, Any]] = field(default_factory=list)

    @property
    def waiting(self) -> bool:
        """Return whether no card in the section has the day's bulletin."""
        return self.released_at is None

    def to_string(self) -> str:
        """Return the section in one line, for logs and test failures."""
        state = f"released {self.released}" if self.released_at else "waiting"
        return f"{self.country} ({state}): {len(self.rows)} cards"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass(frozen=True)
class TodayBody:
    """What Today shows for one reader and one day.

    Attributes:
        signed_in: Whether the reader is signed in; a visitor has no cards.
        as_of: The date taken as today.
        shown: The day the cards are for: ``as_of`` or the day after.
        has_next: Whether any followed place has the next day's bulletin.
        sections: The cards by country: released countries in release
            order, then waiting ones A–Z (SNOW-1621).

    """

    signed_in: bool
    as_of: datetime.date
    shown: datetime.date
    has_next: bool = False
    sections: list[TodaySection] = field(default_factory=list)

    @property
    def rows(self) -> list[dict[str, Any]]:
        """Return every card, section by section, in the order Today shows them."""
        return [row for section in self.sections for row in section.rows]

    @property
    def card_count(self) -> int:
        """Return how many cards Today shows, across every section."""
        return len(self.rows)

    @property
    def next_day(self) -> datetime.date:
        """Return the day after ``as_of``."""
        return self.as_of + datetime.timedelta(days=1)

    @property
    def heading(self) -> str:
        """Return the shown day in full ("Monday 16 November"), or "Today"."""
        if not self.signed_in:
            return _("Today")
        return date_format(self.shown, "l j F")

    def to_string(self) -> str:
        """Return the body in one line, for logs and test failures."""
        who = "signed in" if self.signed_in else "signed out"
        return (
            f"today {self.shown.isoformat()} ({who}): {self.card_count} cards"
            f" in {len(self.sections)} sections"
        )

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def build_today_body(user: Any, as_of: datetime.date, choice: DayChoice) -> TodayBody:
    """
    Build what Today shows for a reader, taking ``as_of`` as today.

    Args:
        user: The reader (``request.user``); an anonymous user gets the
            signed-out body.
        as_of: The date taken as today.
        choice: ``"today"`` for ``as_of``, ``"next"`` for the day after, or
            None for the alert's rule: the day after once any followed
            place has its bulletin, else ``as_of``.

    Returns:
        The body: the shown day and its cards.

    """
    if not getattr(user, "is_authenticated", False):
        return TodayBody(signed_in=False, as_of=as_of, shown=as_of)

    real_today = timezone.localdate()
    next_day = as_of + datetime.timedelta(days=1)
    pins = alerts_service.account_places(user, alerts_only=False)
    next_places = alerts_service.places_on(
        pins,
        alerts_service.trip_places(user, next_day),
    )
    has_next = alerts_service.today_target(next_places, as_of) == next_day
    if choice == "next":
        shown = next_day
    elif choice == "today":
        shown = as_of
    else:
        shown = next_day if has_next else as_of

    places = (
        next_places
        if shown == next_day
        else alerts_service.places_on(
            pins,
            alerts_service.trip_places(user, shown),
        )
    )
    # An alert opens the day it was about, so a trip on the day before (as_of,
    # under the next day) would vanish from the page it was announced on.
    # Its cards keep their own day, while that day is not before as_of.
    previous_date = shown - datetime.timedelta(days=1)
    previous = (
        alerts_service.trip_places(user, previous_date)
        if previous_date >= as_of
        else []
    )
    # Weather rows are dated in Alpine local time, which the server's UTC
    # date can lag by a day around midnight, so the strip has its own anchor.
    snow = _snow_rows([*places, *previous], local_today(timezone.now()))
    rows = [row for place in places for row in _rows(place, shown, real_today, snow)]
    rows += [
        row
        for place in previous
        for row in _rows(place, previous_date, real_today, snow, day_label=True)
    ]
    zone = account_zone(user.account) if getattr(user, "account", None) else ALERT_TZ
    return TodayBody(
        signed_in=True,
        as_of=as_of,
        shown=shown,
        has_next=has_next,
        sections=_sections(rows, zone),
    )


def _sections(rows: list[dict[str, Any]], zone: datetime.tzinfo) -> list[TodaySection]:
    """
    Group cards into one section per country (SNOW-1621).

    Args:
        rows: Every card, each carrying its ``country`` and ``other_day``,
            and with a bulletin its ``source`` and ``released_at``.
        zone: The reader's zone, for the heading's release time.

    Returns:
        The sections: released countries by their earliest release, then
        waiting ones A–Z by name; cards A–Z by label inside each.

    """
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(row["country"], []).append(row)
    sections = []
    for country, cards in grouped.items():
        cards.sort(key=lambda r: r["label"].casefold())
        out = [
            c
            for c in cards
            if c.get("released_at") is not None and not c.get("other_day")
        ]
        first = min(out, key=lambda c: c["released_at"]) if out else None
        sections.append(
            TodaySection(
                country=country,
                name=country_name(country),
                provider=provider_name(first["source"]) if first else "",
                released_at=first["released_at"] if first else None,
                released=(
                    first["released_at"].astimezone(zone).strftime("%H:%M")
                    if first
                    else ""
                ),
                rows=cards,
            )
        )
    sections.sort(
        key=lambda s: (
            s.waiting,
            s.released_at or datetime.datetime.max.replace(tzinfo=datetime.UTC),
            s.name.casefold(),
        )
    )
    return sections


def _country_of(region: MicroRegion) -> str:
    """
    Return a region's country, upper case, from its EAWS major region.

    Args:
        region: The region.

    Returns:
        The ISO 3166-1 alpha-2 code ("CH").

    """
    return region.subregion.major.country.upper()


def _snow_rows(
    places: list[alerts_service.AlertPlace], today: datetime.date
) -> SnowRows:
    """
    Read the snow strip's rows for every card's centroid, in one query.

    Args:
        places: Every place a card is drawn for.
        today: The Alpine local date the strip's window is anchored on.

    Returns:
        Each centroid location's rows over the window, by location id; empty,
        with no query, when no region has a centroid.

    """
    ids = {
        region.centroid_location_id
        for place in places
        for region in place.covered
        if region.centroid_location_id is not None
    }
    out: SnowRows = {}
    if not ids:
        return out
    first = today - datetime.timedelta(days=PAST_DAYS)
    for row in (
        Weather.objects.filter(location_id__in=ids)
        .window(first, PAST_DAYS + 1 + AHEAD_DAYS)
        .only("location_id", "observed_on", "snowfall_sum", "hourly")
    ):
        out.setdefault(row.location_id, []).append(row)
    return out


def _rows(
    place: alerts_service.AlertPlace,
    day: datetime.date,
    today: datetime.date,
    snow: SnowRows,
    *,
    day_label: bool = False,
) -> list[dict[str, Any]]:
    """
    Return a place's cards: one per name it is followed by, per region.

    Args:
        place: The place.
        day: The day its bulletin is read for.
        today: The local date, for the new snow forecast.
        snow: Every centroid's rows for the snow strip, by location id.
        day_label: Name the day after the label, for a card not on the
            body's own day.

    Returns:
        The cards' contexts.

    """
    regions = place.covered
    out = []
    for name in place.labels or [place.region.name]:
        for region in regions:
            label = name if len(regions) == 1 else f"{name} · {region.name}"
            if day_label:
                label = f"{label} · {date_format(day, 'l')}"
            # A name's own trip page, never another name's: two trips in
            # one region are one place, and a pin beside a trip opens the map.
            url = place.label_urls.get(name, "")
            strip = _snow_strip(region, snow)
            card = _card(label, region, day, today, url, strip, waiting=day > today)
            # A card kept from the day before does not make its country's
            # section released for the shown day.
            card["other_day"] = day_label
            out.append(card)
    return out


def _snow_strip(region: MicroRegion, snow: SnowRows) -> SnowStrip:
    """
    Return a region's snow strip, read at its centroid location.

    Args:
        region: The region.
        snow: Every centroid's rows, by location id.

    Returns:
        The strip, anchored on the Alpine local date; a region with no
        centroid has no rows, so no data.

    """
    rows = (
        snow.get(region.centroid_location_id, [])
        if region.centroid_location_id is not None
        else []
    )
    now = timezone.now()
    return build_snow_strip(rows, local_today(now), now)


def _card(
    label: str,
    region: MicroRegion,
    day: datetime.date,
    today: datetime.date,
    trip_url: str,
    snow_strip: SnowStrip,
    *,
    waiting: bool = False,
) -> dict[str, Any]:
    """
    Return one card's context: a region's bulletin on a day.

    Args:
        label: The card's name.
        region: The region whose bulletin it shows.
        day: The day.
        today: The local date.
        trip_url: The trip page when the card is a trip's, else "".
        snow_strip: The region's snow strip, shown whether or not the
            bulletin is out, so waiting cards line up with the rest.
        waiting: The day is after the real today, so a missing bulletin
            is not out yet rather than absent.

    Returns:
        The card. ``region_id`` is what the map opens the region by when
        the card is drawn over the map (``in_map``).

    """
    bulletin = alerts_service.authoritative_bulletin(region, day)
    current = alerts_service.day_state(region, day)
    card: dict[str, Any] = {
        "label": label,
        "url": f"{reverse('public:map')}?d={day.isoformat()}#{region.region_id}",
        "region_id": region.region_id,
        "country": _country_of(region),
        "trip_url": trip_url,
        "rating": None,
        "snow_strip": snow_strip,
        "missing": (
            _("%(weekday)s's bulletin isn't out yet.")
            % {"weekday": date_format(day, "l")}
            if waiting
            else _("No bulletin for this day.")
        ),
    }
    if bulletin is None or current is None:
        return card
    previous = alerts_service.day_state(region, day - datetime.timedelta(days=1))
    card.update(
        rating=_tile(bulletin, current),
        level=level_word(current),
        trend=trend(summarise_change(previous, current)) if previous else "",
        problems=_problems(bulletin),
        new_snow=new_snow(alerts_service.forecast_new_snow(region, day, today)),
        provenance=_provenance(bulletin),
        source=bulletin.source,
        released_at=bulletin.issued_at,
    )
    return card


def _problems(bulletin: Bulletin) -> list[dict[str, Any]]:
    """
    Return a bulletin's problems as its own page lists them.

    Read from the bulletin page's problem cards, not the alert state, which
    merges a problem's periods into one zone: a split-day bulletin keeps
    each period's aspects and band apart, named by its period.

    Args:
        bulletin: The bulletin.

    Returns:
        One entry per card: name, aspects, elevation and period.

    """
    out = []
    for card in problem_cards_for_bulletin(bulletin):
        aspects = list(card.get("aspects") or [])
        out.append(
            {
                "name": card.get("label", ""),
                "aspects": aspects,
                # ElevationBounds: falsy with no bound; the component
                # reads its bound_type for the icon and display for the band.
                "elevation": card.get("elevation") or None,
                "period": (
                    card.get("time_period_label", "")
                    if card.get("time_period") not in ("", None, "all_day")
                    else ""
                ),
            }
        )
    return out


def _tile(bulletin: Bulletin, state: BulletinState) -> dict[str, Any]:
    """
    Return what ``_danger_tile.html`` reads for a card's bulletin.

    The sub-rating comes off the render model as the provider sent it, so
    SLF's "3=" reads "3=" and a provider with none reads a bare "3". The
    alert state is no source for it: it folds "=" into none for comparison.

    Args:
        bulletin: The card's authoritative bulletin.
        state: Its alert state, the fallback for an unrated bulletin.

    Returns:
        ``max_rating`` and ``max_subdivision``.

    """
    return headline_tile(bulletin.render_model or {}) or {
        "max_rating": state.rating or "no_rating",
        "max_subdivision": "",
    }


def _provenance(bulletin: Bulletin) -> str:
    """
    Write who released a bulletin, when, and until when it holds.

    Args:
        bulletin: The bulletin.

    Returns:
        "SLF · released Thu 17:00 · valid to Fri 17:00".

    """
    released = bulletin.issued_at.astimezone(ALERT_TZ)
    until = bulletin.valid_to.astimezone(ALERT_TZ)
    return _("%(provider)s · released %(released)s · valid to %(until)s") % {
        "provider": provider_name(bulletin.source) or _("Unknown provider"),
        "released": f"{date_format(released, 'D')} {hhmm(released)}",
        "until": f"{date_format(until, 'D')} {hhmm(until)}",
    }
