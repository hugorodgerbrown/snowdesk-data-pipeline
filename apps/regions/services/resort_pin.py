"""apps/regions/services/resort_pin.py — the one writer of a resort's map pin.

A resort's pin is a ``Location`` (SNOW-1144,
``docs/decisions/location-is-the-primitive.md``): ``Resort.location`` is the
row its weather hangs off, so a resort pinned in the map editor has weather
from the next ``fetch_weather`` run without an operator linking anything.
Before this, the pin was two floats and the ``Location`` was a separate
manual step (``link_resort_locations``) that production was routinely
behind on.

Every path that places, moves or clears a pin comes through
``set_resort_pin`` — the edit-resorts endpoints, ``import_resorts``, the
admin, and the one-time ``link_resort_locations`` backfill — so the rules
below are stated once:

* **Reuse, never duplicate — anonymous rows only.** The resort's own
  ``location`` first; failing that, the ``Location`` its primary
  ``ResortLocation`` already points at (the anonymous row the pre-SNOW-1144
  ``link_resort_locations`` minted); failing that, ``anchor_location``,
  which reuses an anonymous row already at the coordinate. A named, curated
  row — typically the village a resort is geocoded at — is never adopted
  as the pin, even at exactly the same coordinate.
* **A move is a correction of the same row.** When the pin moves and the row
  belongs to this resort alone, it is updated in place, so its ``Weather``
  history stays attached — the rule ``edit_location_save`` follows for a
  curated point. The coordinate-derived columns die with the old
  coordinate: ``what3words`` is cleared, and ``elevation_m`` becomes the
  resort's recorded ``base_elevation_m`` (the height ``anchor_location`` is
  given), or null for a later resolution pass.
* **A shared row is never moved.** A named place, or one another resort, a
  region centroid, a favourite, an observation or a trip also reaches, is
  someone else's too; the pin is re-anchored instead and the shared row is
  left exactly where it was.
* **A listed place is adopted by identity, never by coordinate** (SNOW-1608).
  The one exception to "anonymous rows only": ``place=`` names a listed
  place (``Location.objects.places()``) and that exact row becomes the pin,
  so its page, its savers and its search entry become the resort's. Without
  ``place=`` a place at the same coordinate is never adopted, and a place
  nearby is never taken. Once adopted it is the resort's current pin like
  any other: a later write at the same coordinate (every admin and editor
  save) keeps it. A move re-anchors, as for any named row — the place row
  is left where it is and, pinned by nothing, is listed as a place again.
* **Clearing a pin clears the FK only.** The ``Location`` and its weather
  stay; ``prune_orphan_locations`` collects the row if nothing else wants it.

During the transition the service also mirrors the coordinate onto
``Resort.latitude``/``longitude``, which ``dump_resorts_sheet``,
``audit_resort_regions`` and the edit panel's payload still read.
"""

from __future__ import annotations

import logging

from django.db import transaction
from django.db.models import QuerySet

from apps.locations.models import Location
from apps.locations.services.anchor import anchor_location
from apps.regions.models import Resort

logger = logging.getLogger(__name__)

# The resort columns this service owns. A caller that saves the resort itself
# with ``update_fields`` must leave these out — the service has written them.
PIN_FIELDS = ("latitude", "longitude", "location")


def locked_resort(pk: int) -> QuerySet[Resort]:
    """
    Return the queryset that row-locks one resort, and only the resort row.

    ``of=("self",)`` keeps the lock on ``regions_resort`` alone. Without it,
    any join a caller adds (``select_related("location")`` is a LEFT OUTER
    JOIN, because the pin is nullable) is locked too, and PostgreSQL refuses
    it: "FOR UPDATE cannot be applied to the nullable side of an outer join"
    (SNOW-1154). SQLite ignores ``FOR UPDATE`` altogether, so only this
    helper's compiled-SQL test sees the difference.

    Args:
        pk: The resort's primary key.

    Returns:
        A ``select_for_update(of=("self",))`` queryset filtered to that resort.

    """
    return Resort.all_objects.select_for_update(of=("self",)).filter(pk=pk)


def _current_location(resort: Resort) -> Location | None:
    """Return the Location this resort's pin already uses, if any.

    The FK when set; otherwise the Location behind the resort's primary
    ``ResortLocation`` — the row the pre-SNOW-1144 ``link_resort_locations``
    minted at the pin, which carries the resort's weather history and must
    be adopted rather than duplicated.

    **Anonymous rows only.** A primary link usually points at the curated,
    named village, and resorts are often geocoded at exactly that village —
    adopting it would make a curated row the pin: ``import_locations``
    could then no longer delete it (``PROTECT``), and moving the village in
    the locations editor would silently move the pin while the mirrored
    columns went stale. A named candidate is ignored, so the caller anchors
    a separate anonymous pin beside it (``anchor_location`` refuses named
    rows too).

    **And the listed place this resort was curated from** (SNOW-1608): a
    pin ``set_resort_pin(place=…)`` adopted is named, but it is the
    resort's pin by identity, so it stays current. Ignoring it would let the
    next ordinary write — any admin or editor save — re-anchor away from it
    and hand the place back to search.

    Args:
        resort: The resort whose pin is being written.

    Returns:
        The existing anonymous (or adopted listed) Location, or ``None`` when
        there is none.

    """
    if resort.location_id is not None:
        current = resort.location
        if current is None:
            return None
        return current if not current.name or current.listed else None
    link = (
        resort.resort_locations.primary()
        .filter(location__name="")
        .select_related("location")
        .order_by("id")
        .first()
    )
    return link.location if link is not None else None


def _belongs_to_resort_alone(location: Location, resort: Resort) -> bool:
    """Return whether moving this Location would move nothing but this pin.

    Anonymous, and reached by no other resort's pin or link, no region
    centroid, no favourite, no field observation and no trip. Asked only
    when a pin actually moves, so the handful of ``exists()`` queries is
    paid on an editor save, never on a read.

    Args:
        location: The candidate row.
        resort: The resort whose pin it is.

    Returns:
        True when the row can be corrected in place.

    """
    if location.name:
        return False
    return not (
        location.pinned_resorts.exclude(pk=resort.pk).exists()
        or location.resort_locations.exclude(resort_id=resort.pk).exists()
        or location.micro_regions.exists()
        or location.favourites.exists()
        or location.field_observations.exists()
        or location.trips.exists()
    )


def _move_in_place(
    location: Location, latitude: float, longitude: float, resort: Resort
) -> None:
    """Re-place a resort's own pin Location, keeping the row and its weather.

    Args:
        location: The row to correct.
        latitude: The new latitude.
        longitude: The new longitude.
        resort: The resort whose pin it is — its ``base_elevation_m`` is
            the new height, as ``anchor_location`` is given at mint time.

    """
    # SNOW-845: Location.move_to clears the values the old coordinate
    # derived (the address, SNOW-840, and the height), then the resort's
    # recorded height is set, as anchor_location does at mint time.
    fields = location.move_to(latitude, longitude, moved=True)
    location.elevation_m = (
        float(resort.base_elevation_m) if resort.base_elevation_m is not None else None
    )
    location.save(update_fields=[*fields, "updated_at"])


def _anchor(resort: Resort, latitude: float, longitude: float) -> Location:
    """Return the anonymous Location to pin a resort at, via ``anchor_location``.

    Args:
        resort: The resort being pinned — its ``base_elevation_m`` is the
            height, as ``link_resort_locations`` always gave it.
        latitude: The pin's latitude.
        longitude: The pin's longitude.

    Returns:
        The reused or newly created Location.

    """
    elevation = (
        float(resort.base_elevation_m) if resort.base_elevation_m is not None else None
    )
    return anchor_location(latitude, longitude, elevation)


def _place_point(
    place: Location, latitude: float | None, longitude: float | None
) -> tuple[float, float]:
    """Return the coordinate a listed place is curated at, checking it is one.

    Args:
        place: The place ``set_resort_pin`` was given.
        latitude: The caller's latitude, or None for the place's own.
        longitude: The caller's longitude, or None for the place's own.

    Returns:
        The place's own ``(latitude, longitude)``.

    Raises:
        ValueError: The caller named another coordinate.

    """
    point = (place.latitude, place.longitude)
    if (latitude, longitude) not in ((None, None), point):
        raise ValueError("A place is pinned at its own coordinate.")
    return point


def _lock_place(place: Location) -> Location:
    """Lock a listed place's row and check, under the lock, it is still one.

    Two ``create_resort(place=X)`` for different resorts hold different
    resort locks, so the place row is what serialises them: the second
    waits here, then finds the first resort pinning it, and is refused.

    Raises:
        ValueError: The row is not (or no longer) an uncurated listed place.

    """
    locked = Location.objects.select_for_update().filter(pk=place.pk).first()
    if locked is None or not Location.objects.places().filter(pk=place.pk).exists():
        raise ValueError(f"Location id={place.pk} is not a listed place.")
    return locked


def _pin_at(resort: Resort, latitude: float, longitude: float) -> Location:
    """Return the anonymous Location a resort's pin at a coordinate uses.

    Its current row when it is already there; that row moved in place when
    it belongs to this resort alone; otherwise an anchored one.

    Args:
        resort: The resort being pinned, its current pin read under lock.
        latitude: The pin's latitude.
        longitude: The pin's longitude.

    Returns:
        The pin's Location.

    """
    current = _current_location(resort)
    if current is not None and (current.latitude, current.longitude) == (
        latitude,
        longitude,
    ):
        return current
    if current is not None and _belongs_to_resort_alone(current, resort):
        _move_in_place(current, latitude, longitude, resort)
        logger.info(
            "set_resort_pin: moved location id=%s for resort id=%s",
            current.pk,
            resort.pk,
        )
        return current
    return _anchor(resort, latitude, longitude)


@transaction.atomic
def set_resort_pin(
    resort: Resort,
    latitude: float | None,
    longitude: float | None,
    *,
    place: Location | None = None,
) -> Location | None:
    """Place, move or clear a resort's map pin, and persist it.

    Writes ``resort.location`` and the mirrored ``latitude``/``longitude``
    and saves just those columns (plus ``updated_at``) — and only when one
    of them changed, so re-running it over an unchanged estate writes
    nothing. See the module docstring for the reuse and move rules.

    Args:
        resort: A saved resort.
        latitude: The pin's latitude, or ``None`` with ``longitude`` to
            clear the pin.
        longitude: The pin's longitude, or ``None`` with ``latitude``.
        place: A listed place to curate into this resort (SNOW-1608). That
            row becomes the pin, at its own coordinate; ``latitude`` and
            ``longitude`` must be ``None`` or the place's own.

    Returns:
        The pin's Location, or ``None`` when the pin was cleared.

    Raises:
        ValueError: The resort is unsaved, only one of the pair is given,
            or ``place`` is not an uncurated listed place at that point.

    """
    if resort.pk is None:
        raise ValueError("set_resort_pin needs a saved resort.")
    if place is not None:
        latitude, longitude = _place_point(place, latitude, longitude)
    if (latitude is None) != (longitude is None):
        raise ValueError("A resort pin needs both latitude and longitude, or neither.")

    # Serialise concurrent pin writes for one resort (an editor save racing
    # the backfill, say): one indexed query, held to the end of this
    # transaction. A no-op on SQLite, which locks the whole database anyway.
    # The lock reads the row's current pin onto the caller's instance, so a
    # writer that waited on another works from what that one committed, not
    # from the stale ``location_id`` it loaded before the lock.
    locked = locked_resort(resort.pk).only("location", "latitude", "longitude").get()
    resort.location_id = locked.location_id
    resort.latitude = locked.latitude
    resort.longitude = locked.longitude

    location: Location | None
    if place is not None:
        location = _lock_place(place)
        logger.info(
            "set_resort_pin: curated place location id=%s into resort id=%s",
            place.pk,
            resort.pk,
        )
    elif latitude is None or longitude is None:
        location = None
    else:
        location = _pin_at(resort, latitude, longitude)

    changed = (
        resort.latitude != latitude
        or resort.longitude != longitude
        or resort.location_id != (location.pk if location is not None else None)
    )
    resort.latitude = latitude
    resort.longitude = longitude
    resort.location = location
    if changed:
        resort.save(update_fields=[*PIN_FIELDS, "updated_at"])
    return location
