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

SAVED PLACES (SNOW-1608). A favourite whose Location is a listed place is
listed with the Village tile, opening the place's sheet. ``place_states``
says which of a user's favourites those are — and which a resort has since
been created at, which are listed as that resort — in one query, so the
favourites feed and this list read the same answer.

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
from apps.locations.models import Location
from apps.regions.models import MicroRegion, Resort

logger = logging.getLogger(__name__)


def place_states(favourites: Iterable[Favourite]) -> dict[int, Resort | None]:
    """Return, for each favourite saving a listed place, what that place is now.

    SNOW-1608. A favourite saves a place when its ``location`` is a listed
    row (``Location.listed``) — the place itself, never a minted copy. Once
    a resort is created at the place, the reader sees the resort.

    One query, and none at all when no favourite reaches a listed row.

    Args:
        favourites: A user's favourites, with ``location`` joined.

    Returns:
        ``{favourite pk: resort}`` — the live resort pinned at the place, or
        None while it is still a place. A favourite absent from it is not a
        saved place (a dropped pin, a saved resort, a removed place).

    """
    listed = {
        favourite.pk: favourite.location_id
        for favourite in favourites
        if favourite.resort_id is None
        and favourite.location is not None
        and favourite.location.listed
    }
    if not listed:
        return {}
    resorts = {
        resort.location_id: resort
        for resort in Resort.objects.filter(
            location_id__in=set(listed.values())
        ).select_related("region", "location")
    }
    places = set(
        Location.objects.places()
        .filter(pk__in=set(listed.values()))
        .values_list("pk", flat=True)
    )
    return {
        pk: resorts.get(location_pk)
        for pk, location_pk in listed.items()
        if location_pk in places or location_pk in resorts
    }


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
class SavedPlace:
    """One saved listed place in the Places list (SNOW-1608).

    Attributes:
        uuid: The favourite's uuid, for a stable DOM id and its menu.
        name: The place's name.
        short_id: The place's ``Location.short_id``, its sheet's id.
        url: The place's forecast page.

    """

    uuid: str
    name: str
    short_id: str
    url: str

    def to_string(self) -> str:
        """Return the row in one line, for logs and test failures."""
        return f"place {self.name}"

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
        places: The user's saved listed places in this region, by name
            (SNOW-1608).

    """

    region: PlaceRegion
    pin_uuid: str = ""
    pins: list[TodayPin] = field(default_factory=list)
    places: list[SavedPlace] = field(default_factory=list)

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


def _saved_place_row(
    favourite: Favourite, resort: Resort | None
) -> tuple[MicroRegion, PlaceResort | SavedPlace]:
    """Return the region and Places row of a saved place (SNOW-1608).

    A place a resort has since been created at is listed as that resort,
    under the resort's region; a place still listed, with the Village tile,
    under its own.

    Args:
        favourite: A favourite ``place_states`` names, its region set.
        resort: What ``place_states`` says the place is now.

    Returns:
        ``(region, row)``.

    """
    if resort is not None:
        slug = resort.slug or ""
        return resort.region, PlaceResort(
            uuid=str(favourite.uuid),
            name=resort.name,
            slug=slug,
            url=resort.get_absolute_url() if slug else "",
        )
    location = favourite.location
    if favourite.region is None or location is None:  # build_places checks
        raise ValueError(f"{favourite.uuid} is not a saved place")
    return favourite.region, SavedPlace(
        uuid=str(favourite.uuid),
        name=location.name or favourite.name,
        short_id=location.short_id,
        url=location.get_absolute_url(),
    )


def build_places(
    favourites: Iterable[Favourite],
    states: dict[int, Resort | None] | None = None,
) -> Places:
    """Build the Places list: the user's regions with the resorts and pins in each.

    Queries nothing: every relation it reads is joined by the caller.

    Args:
        favourites: Every one of a user's favourites, with ``region``,
            ``location``, ``resort`` and ``resort__region`` joined.
        states: ``place_states`` for them (SNOW-1608); None lists every
            favourite as before, a saved place as a pin.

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
    places_by_region: dict[int, list[SavedPlace]] = {}
    elsewhere: list[TodayPin] = []
    states = states or {}
    for favourite in favourites:
        if favourite.pk in states and favourite.region is not None:
            # SNOW-1608: a saved place, or the resort made of it since.
            home, row = _saved_place_row(favourite, states[favourite.pk])
            regions_by_pk.setdefault(home.pk, home)
            if isinstance(row, PlaceResort):
                resorts_by_region.setdefault(home.pk, []).append(row)
            else:
                places_by_region.setdefault(home.pk, []).append(row)
            continue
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
            places=sorted(
                places_by_region.get(pk, []), key=lambda p: p.name.casefold()
            ),
        )
        for pk, region in regions_by_pk.items()
    ]
    # Alphabetical, never by urgency (Hugo, 2 Nov 2026).
    groups.sort(key=lambda g: (g.region.name.casefold(), g.region.region_id))
    return Places(regions=groups, elsewhere=sorted(elsewhere, key=_pin_key))
