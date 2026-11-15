"""
apps/favourites/today.py — Saved → Places: the user's saved places.

PLACES (SNOW-1479; SNOW-1508). Saved's Places list: every region the user
pinned, or holds a saved resort or a dropped pin in, with the resorts and
the pins (with their height, ``Favourite.pin_elevation``) under it, and the
pins outside every region last, under "Elsewhere". A region is listed
because it is pinned, or holds a saved resort or a pin; only a pinned one
carries the region pin's uuid, which is what gives its row a menu.
``build_places`` carries no danger and no weather and queries nothing:
Places is "for managing saved places, not viewing today" (Hugo, 15 Nov
2026), and Today shows the day.

The module was the Today panel's (SNOW-1366, grown from SNOW-1359's "Saved
today"): ``build_today`` with its ``TodayRegion`` and ``TodayResort`` rows,
each pinned region's danger today and each pinned resort's weather. SNOW-1507
retired them: the map's Today card is the Today page's own cards
(``apps.public.today_body``). ``TodayPin`` keeps its name: Places lists its
pins with it.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field

from apps.favourites.models import Favourite
from apps.regions.models import MicroRegion

logger = logging.getLogger(__name__)


def _parent(favourite: Favourite) -> MicroRegion | None:
    """Return the region a subject is listed under: the resort's, or its own."""
    if favourite.resort is not None:
        return favourite.resort.region
    return favourite.region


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
