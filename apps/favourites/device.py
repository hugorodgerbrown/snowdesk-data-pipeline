"""
apps/favourites/device.py — A guest's saved places, read from their device.

A guest's saves live on their device and nowhere else (SNOW-1760,
docs/decisions/a-guests-saves-live-on-the-device.md). The server still draws
them: the page posts the saves it holds (static/js/device_saves.js) and gets
back the list, the map feed or the panel an account would get. NOTHING IS
STORED, and nothing about a save is logged.

``device_favourites`` turns the posted rows into **unsaved** ``Favourite``
instances, relations and all, so every builder that reads a user's favourites
reads these unchanged. Never call ``save()`` on one.

``import_save`` is the one write: a signed-in reader's device handing over
what it saved as a guest, one save at a time.
"""

from __future__ import annotations

import datetime
import json
import logging
import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.utils import timezone
from django_ratelimit.decorators import ratelimit

from apps.core.coordinates import parse_coordinates
from apps.core.http import client_ip
from apps.favourites.models import Favourite
from apps.favourites.services import (
    create_favourite,
    create_region_favourite,
    create_resort_favourite,
    save_place,
)
from apps.locations.models import Location
from apps.regions.models import MicroRegion, Resort
from apps.regions.services.point_match import regions_for_points
from track.terrain import sample_height
from track.terrain_grid import load_grid

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)

PIN = "pin"
RESORT = "resort"
PLACE = "place"
REGION = "region"
KINDS = frozenset({PIN, RESORT, PLACE, REGION})

# A device holds as many saves as an account; each is well under this.
MAX_PAYLOAD_CHARS = 30_000

# Two pins this close (0.1 m) are one pin saved twice.
SAME_POINT_DEG = 1e-6

NAME_MAX_LENGTH = 100
REF_MAX_LENGTH = 255


class BadDeviceSaves(ValueError):
    """Raised when posted saves are not a list this module can read."""


class UnknownSave(Exception):
    """Raised when a save names a resort, place or region that is not there."""


@dataclass(frozen=True)
class DeviceSave:
    """One save as a device posts it.

    Attributes:
        id: The device's own uuid for it.
        kind: ``pin``, ``resort``, ``place`` or ``region``.
        ref: The resort's slug, the place's ``short_id``, the region's id;
            "" for a pin.
        name: The reader's name for a pin.
        point: ``(latitude, longitude)`` of a pin, else None.
        saved_at: When it was saved.
        region_id: The region a pin or a place was found in before.
        height_m: A pin's height, once known.
        resolved: Whether the region and height were asked for already, so
            a pin in no region is not looked up on every read.

    """

    id: uuid.UUID
    kind: str
    ref: str = ""
    name: str = ""
    point: tuple[float, float] | None = None
    saved_at: datetime.datetime = field(default_factory=timezone.now)
    region_id: str = ""
    height_m: float | None = None
    resolved: bool = False

    def to_string(self) -> str:
        """Return the save's kind and id; where it is stays out of logs."""
        return f"{self.kind} {self.id}"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


def _text(row: dict[str, Any], key: str, limit: int) -> str:
    """Return a row's string value, or raise when it is not one that fits."""
    value = row.get(key)
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > limit:
        raise BadDeviceSaves(f"{key} is not a string of at most {limit} characters")
    return value


def _saved_at(row: dict[str, Any]) -> datetime.datetime:
    """Return when a row was saved; now for a time that cannot be read."""
    value = row.get("saved_at")
    now = timezone.now()
    if isinstance(value, bool) or not isinstance(value, int | float):
        return now
    try:
        return min(datetime.datetime.fromtimestamp(value / 1000, tz=datetime.UTC), now)
    except OverflowError, OSError, ValueError:
        return now


def _height(value: object) -> float | None:
    """Return a height in metres, or None for one nobody could stand at."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if -500 <= value <= 9000 else None


def _point(row: dict[str, Any]) -> tuple[float, float]:
    """Return a pin's point, or raise when it has none."""
    point = parse_coordinates(str(row.get("lat")), str(row.get("lon")))
    if point is None:
        raise BadDeviceSaves("a pin has no point")
    return point


def parse_save(row: object) -> DeviceSave:
    """Read one posted save.

    Args:
        row: The decoded JSON object.

    Returns:
        The save.

    Raises:
        BadDeviceSaves: It is not a save.

    """
    if not isinstance(row, dict):
        raise BadDeviceSaves("a save is not an object")
    kind = row.get("kind")
    if kind not in KINDS:
        raise BadDeviceSaves("unknown kind")
    try:
        save_id = uuid.UUID(str(row.get("id")))
    except ValueError as exc:
        raise BadDeviceSaves("id is not a uuid") from exc
    ref = _text(row, "ref", REF_MAX_LENGTH)
    if kind != PIN and not ref:
        raise BadDeviceSaves("a save names nothing")
    return DeviceSave(
        id=save_id,
        kind=kind,
        ref=ref,
        name=_text(row, "name", NAME_MAX_LENGTH).strip(),
        point=_point(row) if kind == PIN else None,
        saved_at=_saved_at(row),
        region_id=_text(row, "region_id", REF_MAX_LENGTH),
        height_m=_height(row.get("height_m")),
        resolved=row.get("resolved") is True,
    )


def parse_saves(raw: str | None) -> list[DeviceSave]:
    """Read the ``saves`` field a device posts.

    Args:
        raw: A JSON list of saves.

    Returns:
        The saves, in the order posted.

    Raises:
        BadDeviceSaves: It is not such a list, or is longer than a reader
            may save.

    """
    if raw is None or len(raw) > MAX_PAYLOAD_CHARS:
        raise BadDeviceSaves("no saves, or too many characters")
    try:
        rows = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise BadDeviceSaves("not JSON") from exc
    if not isinstance(rows, list) or len(rows) > settings.FAVOURITES_MAX_PER_USER:
        raise BadDeviceSaves("not a list a reader could have saved")
    return [parse_save(row) for row in rows]


@dataclass
class _Known:
    """The rows some saves name, read in a fixed number of queries.

    Attributes:
        resorts: Resorts by slug.
        places: Listed places by ``short_id``.
        regions: Regions by id, their country joined.
        region_of: The region id of each pin and place that has one.

    """

    resorts: dict[str, Resort]
    places: dict[str, Location]
    regions: dict[str, MicroRegion]
    region_of: dict[uuid.UUID, str]

    def region(self, save: DeviceSave) -> MicroRegion | None:
        """Return the region a pin or a place sits in."""
        return self.regions.get(self.region_of.get(save.id, ""))


def _refs(saves: list[DeviceSave], kind: str) -> set[str]:
    """Return what the saves of one kind name."""
    return {save.ref for save in saves if save.kind == kind}


def _region_ids(
    saves: list[DeviceSave], places: dict[str, Location]
) -> dict[uuid.UUID, str]:
    """Return the region id of each pin and place, looking up the new ones."""
    points = {save.id: save.point for save in saves if save.point is not None}
    points.update(
        (save.id, (places[save.ref].latitude, places[save.ref].longitude))
        for save in saves
        if save.kind == PLACE and save.ref in places
    )
    region_of = {
        save.id: save.region_id
        for save in saves
        if save.id in points and save.region_id
    }
    unknown = [
        save.id
        for save in saves
        if save.id in points and not save.region_id and not save.resolved
    ]
    if unknown:
        found = regions_for_points([points[save_id] for save_id in unknown])
        region_of.update(
            (save_id, region.region_id)
            for save_id, region in zip(unknown, found, strict=True)
            if region is not None
        )
    return region_of


def _read(saves: list[DeviceSave]) -> _Known:
    """Read every row the saves name."""
    resorts = Resort.objects.filter(slug__in=_refs(saves, RESORT)).select_related(
        "location", "region__subregion__major"
    )
    listed = Location.objects.filter(listed=True, short_id__in=_refs(saves, PLACE))
    places = {place.short_id: place for place in listed}
    region_of = _region_ids(saves, places)
    regions = MicroRegion.objects.filter(
        region_id__in=_refs(saves, REGION) | set(region_of.values())
    ).select_related("subregion__major")
    return _Known(
        resorts={resort.slug or "": resort for resort in resorts},
        places=places,
        regions={region.region_id: region for region in regions},
        region_of=region_of,
    )


def _pin_height(save: DeviceSave) -> float | None:
    """Return a pin's height: the device's, else the terrain model's."""
    if save.height_m is not None or save.resolved or save.point is None:
        return save.height_m
    # Never raises: a tile that cannot be read is a height not known.
    height = sample_height(load_grid(settings.TERRAIN_TILE_BASE_URL), *save.point)
    return float(round(height.height_m)) if height.height_m is not None else None


def _subject(save: DeviceSave, known: _Known) -> dict[str, Any] | None:
    """Return the fields that make a favourite of a save, or None if it is gone."""
    if save.kind == RESORT:
        resort = known.resorts.get(save.ref)
        pin = resort.pin_coordinates if resort is not None else None
        if resort is None or pin is None:
            return None
        return {
            "resort": resort,
            "region": resort.region,
            "name": resort.name,
            "location": Location(short_id="", latitude=pin[0], longitude=pin[1]),
        }
    if save.kind == PLACE:
        place = known.places.get(save.ref)
        if place is None:
            return None
        return {"location": place, "region": known.region(save), "name": place.name}
    if save.kind == REGION:
        region = known.regions.get(save.ref)
        return {"region": region, "name": region.name} if region else None
    if save.point is None:  # parse_save checks
        return None
    return {
        "name": save.name,
        "region": known.region(save),
        "location": Location(
            # No page of its own: the default would mint an address.
            short_id="",
            latitude=save.point[0],
            longitude=save.point[1],
            elevation_m=_pin_height(save),
        ),
    }


def device_favourites(saves: list[DeviceSave]) -> list[Favourite]:
    """Build the favourites an account holding these saves would have.

    Args:
        saves: ``parse_saves``'s answer.

    Returns:
        **Unsaved** instances, newest first as an account's are, each with
        ``region``, ``location`` and ``resort`` set. Their pks are negative:
        ``place_states`` keys on them, and a pin's own location has one too,
        so ``location_id`` says it is placed. A save naming something that
        is gone is left out. The query count does not grow with the list.

    """
    known = _read(saves)
    favourites: list[Favourite] = []
    for index, save in enumerate(saves, start=1):
        subject = _subject(save, known)
        if subject is None:
            continue
        location = subject.get("location")
        if location is not None and location.pk is None:
            location.pk = -index
        favourite = Favourite(pk=-index, uuid=save.id, alerts=False, **subject)
        favourite.created_at = save.saved_at
        favourites.append(favourite)
    return sorted(favourites, key=lambda f: f.created_at, reverse=True)


def facts(favourites: list[Favourite]) -> dict[str, dict[str, Any]]:
    """Return what the device keeps about its saves, to ask once.

    Args:
        favourites: ``device_favourites``'s answer.

    Returns:
        ``{device id: {"name", "region_id", "region_name", "height_m"}}``: the
        name so a list drawn with no signal has one, the rest so a pin is
        looked up once.

    """
    return {
        str(favourite.uuid): {
            "name": favourite.name,
            "region_id": favourite.region.region_id if favourite.region else "",
            "region_name": favourite.region.name if favourite.region else "",
            "height_m": favourite.pin_elevation,
        }
        for favourite in favourites
    }


def _import_resort(user: User, resort: Resort | None) -> Favourite:
    """Save a resort for the account, or raise when there is none to save."""
    if resort is None or resort.is_retired or resort.pin_coordinates is None:
        raise UnknownSave(RESORT)
    return create_resort_favourite(user, resort)


def _import_place(user: User, short_id: str) -> Favourite:
    """Save a listed place for the account, or the resort it has become."""
    place = Location.objects.filter(listed=True, short_id=short_id).first()
    if place is None:
        raise UnknownSave(PLACE)
    if not Location.objects.places().filter(pk=place.pk).exists():
        return _import_resort(user, Resort.objects.standing_at(place).first())
    return save_place(user, place)


def _import_pin(user: User, save: DeviceSave) -> Favourite:
    """Save a pin for the account, unless it has one at the point."""
    if save.point is None:  # parse_save checks
        raise UnknownSave(PIN)
    latitude, longitude = save.point
    with transaction.atomic():
        # One import at a time per reader, so two tabs cannot both miss the row.
        get_user_model().objects.select_for_update().get(pk=user.pk)
        existing = (
            Favourite.objects.for_user(user)
            .dropped_pins()
            .filter(
                location__latitude__range=(
                    latitude - SAME_POINT_DEG,
                    latitude + SAME_POINT_DEG,
                ),
                location__longitude__range=(
                    longitude - SAME_POINT_DEG,
                    longitude + SAME_POINT_DEG,
                ),
            )
            .first()
        )
        if existing is not None:
            return existing
        return create_favourite(user, latitude, longitude, name=save.name)


def import_save(user: User, save: DeviceSave) -> Favourite:
    """Move one of a device's saves into an account.

    Asking twice gives the same row: a resort, a place and a region are saved
    once each by the services, and a pin already at the point is the pin.

    Args:
        user: The reader who signed in.
        save: The save.

    Returns:
        The account's row for it, new or not.

    Raises:
        UnknownSave: What it names is gone.
        FavouriteLimitReached: The account is full.

    """
    if save.kind == RESORT:
        return _import_resort(user, Resort.objects.filter(slug=save.ref).first())
    if save.kind == PLACE:
        return _import_place(user, save.ref)
    if save.kind == PIN:
        return _import_pin(user, save)
    region = MicroRegion.objects.filter(region_id=save.ref).first()
    if region is None:
        raise UnknownSave(REGION)
    return create_region_favourite(user, region)


def _rate_limit_key(group: str, request: HttpRequest) -> str:
    """Return the rate-limit bucket for a guest: the client IP."""
    return client_ip(request)


# Every read of a guest's saves shares one limit, which leaves room to move
# the date row with a panel open. POST only: the panels answer a GET as well.
device_ratelimit = ratelimit(
    group="favourites.device",
    key=_rate_limit_key,
    rate="120/m",
    method="POST",
    block=False,
)


def posted_favourites(request: HttpRequest) -> list[Favourite] | HttpResponse:
    """Return the favourites a guest's device posted, or the error to answer.

    Args:
        request: A POST request under ``device_ratelimit``.

    Returns:
        ``device_favourites``'s answer; a 429 past the limit, a 400 for
        saves that cannot be read.

    """
    if getattr(request, "limited", False):
        return HttpResponse("Too many requests.", status=429)
    try:
        saves = parse_saves(request.POST.get("saves"))
    except BadDeviceSaves:
        return HttpResponse("Those saves cannot be read.", status=400)
    return device_favourites(saves)
