"""
apps/favourites/today.py — "Today" for pinned regions and resorts (SNOW-1366).

Grown from SNOW-1359's "Saved today".

The map's Today panel, opened from the sun roundel in the date row: one row
per avalanche region the user cares about, carrying that region's danger
today, with the user's pinned resorts in it nested underneath, each carrying
the resort's weather today. A region is in the list because the user pinned
it, or because they pinned a resort in it; the panel does not say which,
because pinning is a setting, not a condition (Hugo, 3 Nov 2026). Dropped
pins are not listed: a pin is the user's own spot, not somewhere Snowdesk
publishes a reading for (Hugo, 2 Nov 2026).

SNOW-1359 put these readings on top of the Favourites panel, one flat row
per saved place, every kind; that duplicated the pins listed beneath it,
and Hugo asked for today to be a surface of its own instead.

Built for a whole list at once and in a fixed number of queries, however
many places there are: today's ratings are passed in (the view reads them
once), and this borrows every resort's
forecast through ``nearest_forecasts``, which costs the same handful of
queries for one place or forty. ``nearest_forecast`` is deliberately NOT
called: it queries per place. A resort's own pin is a curated point, so in
practice it reads its own forecast; the rule
``docs/decisions/snowdesk-decides-where-a-forecast-is-fetched.md`` sets is
still the one applied, and the row names the point when it is elsewhere.
A region borrows nothing: the danger is the region's reading, and the
weather belongs to the places in it.

``no_rating`` is no bulletin. The panel once said how each level moved since
yesterday; that line went with the rest of the region's subtext when the
panel became a bare snapshot of today (Hugo, 3 Nov 2026).

PLACES (SNOW-1479; SNOW-1508). Saved's Places list: every region the user
pinned, or holds a saved resort or a dropped pin in, with the resorts and
the pins (with their height, ``Favourite.pin_elevation``) under it, and the
pins outside every region last, under "Elsewhere". A region is listed
because it is pinned, or holds a saved resort or a pin; only a pinned one
carries the region pin's uuid, which is what gives its row a menu. Since
SNOW-1508 ``build_places`` carries no danger and no weather and queries
nothing: Places is "for managing saved places, not viewing today" (Hugo,
15 Nov 2026), and Today shows the day.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from apps.bulletins.models import RegionDayRating
from apps.favourites.models import Favourite
from apps.public.templatetags.snowdesk_time import danger_level_digit
from apps.regions.models import MicroRegion
from apps.weather.services.nearest import NearestForecast, nearest_forecasts
from apps.weather.services.weather_display import (
    weather_code_icon_bucket,
    weather_icon_filename,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class TodayResort:
    """One pinned resort's row: its name and its weather today.

    Attributes:
        uuid: The favourite's uuid, for a stable DOM id.
        name: The resort's name (never the user's own label for it).
        slug: The resort's slug, which its map sheet is opened by; "" for
            a resort not yet backfilled with one.
        url: The resort's page, for a reader off the map; "" with no slug.
        icon: The forecast's day icon filename, or None.
        temp_max: The forecast's maximum, °C, or None.
        source: Which curated point the forecast is from, how high and how
            far away, or None when there is no forecast.

    """

    uuid: str
    name: str
    slug: str
    url: str
    icon: str | None
    temp_max: float | None
    source: NearestForecast | None = None

    def to_string(self) -> str:
        """Return the row in one line, for logs and test failures."""
        return f"resort {self.name}: {self.icon} {self.temp_max}"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass(frozen=True)
class TodayRegion:
    """One region's row: its danger today and its pinned resorts.

    Attributes:
        region_id: The micro-region's EAWS id ("CH-4115").
        name: The region's name.
        url: The region's canonical bulletin page.
        level: Today's ``max_rating`` key, or None when there is no bulletin.
        subdivision: Today's ``max_subdivision`` ("+", "-" or "").
        rating: Today's rating row, for the response's freshness headers.
        resorts: The user's pinned resorts in this region, by name.

    """

    region_id: str
    name: str
    url: str
    level: str | None
    subdivision: str
    rating: RegionDayRating | None
    resorts: list[TodayResort] = field(default_factory=list)

    def to_string(self) -> str:
        """Return the row in one line, for logs and test failures."""
        return f"region {self.region_id}: {self.level}"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def _rank(rating: RegionDayRating | None) -> int:
    """Return a rating's level as a number, 0 for no bulletin."""
    if rating is None:
        return 0
    digit = danger_level_digit(rating.max_rating)
    return int(digit) if digit else 0


def today_subjects(favourites: Iterable[Favourite]) -> list[Favourite]:
    """Return the favourites the Today panel lists: region pins and resorts.

    Args:
        favourites: Any of a user's favourites.

    Returns:
        The region pins and the saved resorts among them; dropped pins are
        left out.

    """
    return [f for f in favourites if f.resort_id is not None or f.location_id is None]


def today_region_pks(favourites: Iterable[Favourite]) -> set[int]:
    """Return the pks of every region the Today panel will list.

    A region pin's own region and each saved resort's region, read off
    already-joined relations, so the caller can fetch today's ratings for
    exactly these in one query.

    Args:
        favourites: The panel's subjects (``today_subjects``), with
            ``region`` and ``resort__region`` joined.

    Returns:
        The regions' primary keys.

    """
    pks: set[int] = set()
    for favourite in favourites:
        region = _parent(favourite)
        if region is not None:
            pks.add(region.pk)
    return pks


def _parent(favourite: Favourite) -> MicroRegion | None:
    """Return the region a subject is listed under: the resort's, or its own."""
    if favourite.resort is not None:
        return favourite.resort.region
    return favourite.region


def _resort_point(favourite: Favourite) -> tuple[float, float] | None:
    """Return where a saved resort reads its forecast from: its own pin."""
    if favourite.location is not None:
        return (favourite.location.latitude, favourite.location.longitude)
    if favourite.resort is not None:
        return favourite.resort.pin_coordinates
    return None


def build_today(
    favourites: Iterable[Favourite],
    day: datetime.date,
    today_ratings: Mapping[int, RegionDayRating],
) -> list[TodayRegion]:
    """Build the Today panel's regions, each with its pinned resorts.

    Args:
        favourites: A user's favourites, with ``region``, ``resort`` and
            ``resort__region`` (and ``resort__location``) already joined, so
            reading them queries nothing. Dropped pins are ignored.
        day: Today.
        today_ratings: Today's ``RegionDayRating`` rows by region pk, read
            once by the caller for every region the favourites name.

    Returns:
        The regions in name order, each with its resorts in name order: a
        fixed order, so a place is where it was yesterday whatever its
        danger today.

    """
    subjects = today_subjects(favourites)
    regions: dict[int, MicroRegion] = {}
    resorts_by_region: dict[int, list[Favourite]] = {}
    for favourite in subjects:
        region = _parent(favourite)
        if region is None:
            # A region pin always names its region and a resort always has
            # one (``Resort.region`` is not null), so this is a row whose
            # region was deleted under it: nothing to list it beneath.
            logger.debug("today: %s has no region to list it under", favourite.uuid)
            continue
        regions[region.pk] = region
        if favourite.resort is not None:
            resorts_by_region.setdefault(region.pk, []).append(favourite)

    points = {
        f.pk: point
        for group in resorts_by_region.values()
        for f in group
        if (point := _resort_point(f)) is not None
    }
    weather = nearest_forecasts(points, day)

    rows: list[TodayRegion] = []
    for pk, region in regions.items():
        today_rating = today_ratings.get(pk)
        if not _rank(today_rating):
            today_rating = None
        resorts = sorted(
            (_resort_row(f, weather.get(f.pk)) for f in resorts_by_region.get(pk, [])),
            key=lambda r: r.name.casefold(),
        )
        rows.append(
            TodayRegion(
                region_id=region.region_id,
                name=region.name,
                url=region.get_absolute_url(),
                level=today_rating.max_rating if today_rating else None,
                subdivision=(today_rating.max_subdivision or "")
                if today_rating
                else "",
                rating=today_rating,
                resorts=resorts,
            )
        )

    # Alphabetical, never by urgency (Hugo, 2 Nov 2026): a list that
    # reorders itself as the danger changes puts each place somewhere new
    # every morning, and a reader finds a place by where it was yesterday.
    rows.sort(key=lambda r: (r.name.casefold(), r.region_id))
    return rows


def _resort_row(favourite: Favourite, source: NearestForecast | None) -> TodayResort:
    """Build one saved resort's row from its favourite and its forecast."""
    resort = favourite.resort
    if resort is None:  # build_today passes resorts only
        raise ValueError(f"{favourite.uuid} is not a saved resort")
    row = source.row if source is not None else None
    slug = resort.slug or ""
    return TodayResort(
        uuid=str(favourite.uuid),
        name=resort.name,
        slug=slug,
        url=resort.get_absolute_url() if slug else "",
        icon=weather_icon_filename(weather_code_icon_bucket(row.weather_code), "day")
        if row is not None
        else None,
        temp_max=row.temperature_2m_max if row is not None else None,
        source=source,
    )


@dataclass(frozen=True)
class TodayPin:
    """One dropped pin in the Places list (SNOW-1479), with its height.

    Attributes:
        favourite: The pin itself, rendered through
            ``favourites/partials/_favourite.html`` so it keeps that row's
            menu (Share, Rename, Delete) and its wiring.
        height: The pin's height in metres (``Favourite.pin_elevation``),
            or None when its Location has none yet.

    """

    favourite: Favourite
    height: float | None

    @property
    def uuid(self) -> str:
        """Return the pin's uuid, as a string."""
        return str(self.favourite.uuid)

    def to_string(self) -> str:
        """Return the row in one line, for logs and test failures."""
        return f"pin {self.favourite.name or self.uuid}: {self.height}"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass(frozen=True)
class PlaceResort:
    """One saved resort in the Places list (SNOW-1508): its name and links.

    No weather: Places is for managing saved places, and Today carries the
    day's conditions (Hugo, 15 Nov 2026).

    Attributes:
        uuid: The favourite's uuid, for a stable DOM id and its menu.
        name: The resort's name (never the user's own label for it).
        slug: The resort's slug, which its map sheet is opened by; "" for
            a resort not yet backfilled with one.
        url: The resort's page, for a reader off the map; "" with no slug.

    """

    uuid: str
    name: str
    slug: str
    url: str

    def to_string(self) -> str:
        """Return the row in one line, for logs and test failures."""
        return f"resort {self.name}"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass(frozen=True)
class PlaceRegion:
    """One region's heading in the Places list (SNOW-1508): name and link.

    No danger level: the day's readings belong to Today.

    Attributes:
        region_id: The micro-region's EAWS id ("CH-4115").
        name: The region's name.
        url: The region's canonical bulletin page.
        resorts: The user's saved resorts in this region, by name.

    """

    region_id: str
    name: str
    url: str
    resorts: list[PlaceResort] = field(default_factory=list)

    def to_string(self) -> str:
        """Return the row in one line, for logs and test failures."""
        return f"region {self.region_id} (+{len(self.resorts)} resorts)"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass(frozen=True)
class PlacesRegion:
    """One region in the Places list: its heading, resorts and pins.

    Attributes:
        region: The region's heading, with its saved resorts.
        pin_uuid: The region pin's uuid when the user pinned this region,
            else "". A region listed only because a resort or a pin of the
            user's sits in it has nothing of its own to share or delete, so
            its row has no menu.
        pins: The user's dropped pins in this region, by name.

    """

    region: PlaceRegion
    pin_uuid: str = ""
    pins: list[TodayPin] = field(default_factory=list)

    def to_string(self) -> str:
        """Return the group in one line, for logs and test failures."""
        return f"{self.region.to_string()} (+{len(self.pins)} pins)"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass(frozen=True)
class Places:
    """The Places list: regions in name order, then the pins outside them.

    Attributes:
        regions: Every region the user pinned, or holds a saved resort or
            a dropped pin in, in name order.
        elsewhere: The dropped pins that fall in no region, by name.

    """

    regions: list[PlacesRegion] = field(default_factory=list)
    elsewhere: list[TodayPin] = field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        """Whether there is nothing at all to list."""
        return not self.regions and not self.elsewhere

    def to_string(self) -> str:
        """Return the list in one line, for logs and test failures."""
        return f"places: {len(self.regions)} regions, {len(self.elsewhere)} elsewhere"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def _is_pin(favourite: Favourite) -> bool:
    """Whether a favourite is listed as a pin: a dropped pin, or a retired resort.

    A saved resort that was retired (SNOW-1404) has left the map and
    search, so it is listed as a pin — the "No longer listed" row the
    Favourites panel gives it, with Remove as its one control.
    """
    if favourite.location_id is None:
        return False
    return favourite.resort_id is None or favourite.is_retired_resort


def _pin_key(pin: TodayPin) -> tuple[str, str]:
    """Order pins by name, an unnamed pin after the named ones."""
    name = pin.favourite.name
    return ("\uffff" if not name else name.casefold(), pin.uuid)


def _place_resort(favourite: Favourite) -> PlaceResort:
    """Build one saved resort's Places row from its favourite."""
    resort = favourite.resort
    if resort is None:  # build_places passes resorts only
        raise ValueError(f"{favourite.uuid} is not a saved resort")
    slug = resort.slug or ""
    return PlaceResort(
        uuid=str(favourite.uuid),
        name=resort.name,
        slug=slug,
        url=resort.get_absolute_url() if slug else "",
    )


def build_places(favourites: Iterable[Favourite]) -> Places:
    """Build the Places list: the user's regions with the resorts and pins in each.

    Queries nothing: every relation it reads is joined by the caller.

    Args:
        favourites: Every one of a user's favourites, with ``region``,
            ``location``, ``resort`` and ``resort__region`` joined.

    Returns:
        The regions in name order, each with its region pin's uuid when it
        is pinned, its saved resorts by name and its pins by name, then the
        pins in no region, by name: a fixed order, so a place is where it
        was yesterday.

    """
    favourites = list(favourites)
    regions_by_pk: dict[int, MicroRegion] = {}
    region_pins: dict[int, str] = {}
    resorts_by_region: dict[int, list[PlaceResort]] = {}
    pins_by_region: dict[int, list[TodayPin]] = {}
    elsewhere: list[TodayPin] = []
    for favourite in favourites:
        if _is_pin(favourite):
            # A dropped pin, or a retired resort (listed as a pin).
            pin = TodayPin(favourite=favourite, height=favourite.pin_elevation)
            if favourite.region is None:
                elsewhere.append(pin)
            else:
                regions_by_pk[favourite.region.pk] = favourite.region
                pins_by_region.setdefault(favourite.region.pk, []).append(pin)
            continue
        region = _parent(favourite)
        if region is None:
            logger.debug("places: %s has no region to list it under", favourite.uuid)
            continue
        regions_by_pk[region.pk] = region
        if favourite.resort is not None:
            resorts_by_region.setdefault(region.pk, []).append(_place_resort(favourite))
        else:
            region_pins[region.pk] = str(favourite.uuid)

    groups = [
        PlacesRegion(
            region=PlaceRegion(
                region_id=region.region_id,
                name=region.name,
                url=region.get_absolute_url(),
                resorts=sorted(
                    resorts_by_region.get(pk, []), key=lambda r: r.name.casefold()
                ),
            ),
            pin_uuid=region_pins.get(pk, ""),
            pins=sorted(pins_by_region.get(pk, []), key=_pin_key),
        )
        for pk, region in regions_by_pk.items()
    ]
    # Alphabetical, never by urgency (Hugo, 2 Nov 2026).
    groups.sort(key=lambda g: (g.region.name.casefold(), g.region.region_id))
    return Places(regions=groups, elsewhere=sorted(elsewhere, key=_pin_key))
