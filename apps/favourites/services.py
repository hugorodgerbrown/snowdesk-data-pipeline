"""
apps/favourites/services.py — Business logic for creating and deleting Favourites.

Provides ``create_favourite``, ``create_resort_favourite``, ``save_place``
(SNOW-1608: a listed place, saved as itself) and ``delete_favourite`` —
the mutating entry points used by ``apps/favourites/views.py`` — plus
``delete_favourites_for_user``, the whole-roster variant account erasure
calls, and
``delete_favourite_instance``, the one-row delete all of them and
``FavouriteAdmin`` share.

SNOW-1498: ``set_region_alerts`` is the write behind a region bulletin's
"Alerts for this region" switch, and ``region_alert_switch`` the state it
renders from; both address a region through ``region_alert_places``.

Coordinate-argument convention: every function in this module takes
latitude/longitude in that order — ``(latitude, longitude)`` — matching
``apps.ingest.sources.open_meteo.fetch_elevation`` and
``apps.regions.services.point_match.region_for_point`` (both lat-first since
SNOW-426).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any
from uuid import UUID

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from apps.favourites.models import Favourite, FavouriteQuerySet
from apps.ingest.public import convert_to_3wa, fetch_elevation
from apps.locations.models import Location
from apps.locations.services.orphans import delete_location_if_orphaned
from apps.regions.services.point_match import region_for_point

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from apps.regions.models import MicroRegion, Resort

logger = logging.getLogger(__name__)


class FavouriteLimitReached(Exception):
    """Raised when a user has reached ``settings.FAVOURITES_MAX_PER_USER``."""


class ResortNotGeocoded(Exception):
    """Raised when a Resort has no latitude/longitude to favourite from."""


class NotAPlace(Exception):
    """Raised when ``save_place`` is given a Location that is not a listed place."""


def save_place(user: "User", location: Location) -> Favourite:
    """Save a listed place for a user, or return the row already saving it.

    SNOW-1608. Unlike every other create here, nothing is minted: the
    favourite's ``location`` IS the listed place, so the place's page,
    sheet and search row are the reader's saved place, and a resort later
    created at it is what they then see. ``name`` snapshots the place's, so
    the row still reads right if staff remove the place, when it becomes an
    ordinary pin. No elevation or address call: the place carries its own.

    Idempotent on an existing ``(user, location)`` favourite, with the
    partial-unique constraint as the race backstop (as
    ``create_resort_favourite``).

    Args:
        user: The authenticated user saving the place.
        location: A listed place (``Location.objects.places()``).

    Returns:
        The newly created (or pre-existing) Favourite.

    Raises:
        NotAPlace: ``location`` is not an uncurated listed place.
        FavouriteLimitReached: When the user already holds
            ``settings.FAVOURITES_MAX_PER_USER`` favourites.

    """
    existing = Favourite.objects.filter(user=user, location=location).first()
    if existing is not None:
        return existing
    if not Location.objects.places().filter(pk=location.pk).exists():
        raise NotAPlace(f"Location {location.pk} is not a listed place.")
    region = region_for_point(location.latitude, location.longitude)
    try:
        with transaction.atomic():
            # Lock the user row before the cap check — see create_favourite.
            get_user_model().objects.select_for_update().get(pk=user.pk)
            if (
                Favourite.objects.for_user(user).count()
                >= settings.FAVOURITES_MAX_PER_USER
            ):
                raise FavouriteLimitReached(
                    f"User {user.pk} has reached the "
                    f"{settings.FAVOURITES_MAX_PER_USER}-favourite limit."
                )
            favourite = Favourite.objects.create(
                user=user, name=location.name, location=location, region=region
            )
    except IntegrityError:
        existing = Favourite.objects.filter(user=user, location=location).first()
        if existing is None:
            raise
        return existing
    logger.info(
        "Place saved: user=%s location=%s region=%s",
        user.pk,
        location.pk,
        region.region_id if region else None,
    )
    return favourite


def create_favourite(
    user: "User",
    latitude: float,
    longitude: float,
    name: str = "",
) -> Favourite:
    """Create a Favourite for the given user at the given location.

    Resolves the pin's elevation (an Open-Meteo HTTP call, kept outside
    any transaction) and a best-effort ``MicroRegion`` before writing the
    row. The per-user cap is checked once up front — to avoid
    an unnecessary Open-Meteo call when already over the limit — and again
    inside the transaction after locking the user row, which serialises
    concurrent creators so the cap can't be exceeded under a race (SNOW-465).

    Args:
        user: The authenticated user creating the favourite.
        latitude: WGS-84 latitude of the pin.
        longitude: WGS-84 longitude of the pin.
        name: Optional user-supplied label. Defaults to "".

    Returns:
        The newly created Favourite.

    Raises:
        FavouriteLimitReached: When the user already holds
            ``settings.FAVOURITES_MAX_PER_USER`` favourites.

    """
    if Favourite.objects.for_user(user).count() >= settings.FAVOURITES_MAX_PER_USER:
        raise FavouriteLimitReached(
            f"User {user.pk} has reached the "
            f"{settings.FAVOURITES_MAX_PER_USER}-favourite limit."
        )

    # External HTTP calls (Open-Meteo elevation, what3words address) — kept
    # outside any transaction so a slow or failing request never holds a DB
    # lock. Neither raises: a pin saves with a null elevation or a null
    # address rather than not saving.
    #
    # The address is resolved HERE rather than left to the fill_what3words
    # command because this path already pays a round trip, so a second one
    # is the same shape of cost — and because a pin the user just dropped
    # reads better with its address already on it than with a coordinate
    # pair that changes on the next sweep.
    elevation = fetch_elevation(latitude, longitude)
    what3words = convert_to_3wa(latitude, longitude)

    # Best-effort — may be None when the pin falls outside every known
    # boundary. region_for_point is lat-first (matching this module's
    # convention) since SNOW-426.
    region = region_for_point(latitude, longitude)

    with transaction.atomic():
        # Lock the user row before the cap re-check so concurrent creators
        # serialise here. A bare count() takes no lock, so under PostgreSQL
        # READ COMMITTED two requests could both read below the cap and both
        # insert, exceeding it. select_for_update() makes the second
        # transaction block until the first commits, so its count reflects the
        # first insert. On SQLite (tests) FOR UPDATE is a silent no-op.
        get_user_model().objects.select_for_update().get(pk=user.pk)
        if Favourite.objects.for_user(user).count() >= settings.FAVOURITES_MAX_PER_USER:
            raise FavouriteLimitReached(
                f"User {user.pk} has reached the "
                f"{settings.FAVOURITES_MAX_PER_USER}-favourite limit."
            )
        # The Location is minted inside the transaction with the favourite,
        # so a failed cap re-check cannot leave an orphan behind. It carries
        # no name and no kind: naming is a curation act, and this pin's
        # label is the user's own text, which stays on the favourite
        # (SNOW-704).
        location = Location.objects.create(
            latitude=latitude,
            longitude=longitude,
            elevation_m=elevation,
            what3words=what3words,
            what3words_fetched_at=timezone.now() if what3words else None,
        )
        favourite = Favourite.objects.create(
            user=user,
            name=name,
            location=location,
            region=region,
        )

    logger.info(
        "Favourite created: user=%s location=%s region=%s",
        user.pk,
        location.pk,
        region.region_id if region else None,
    )
    return favourite


def create_resort_favourite(user: "User", resort: "Resort") -> Favourite:
    """Create (or return the existing) Favourite for a user's resort pin.

    Unlike ``create_favourite``, ``region`` is taken authoritatively from
    ``resort.region`` — a resort's parent region is a maintained fixture
    fact, not a best-effort point match — and ``name`` snapshots
    ``resort.name`` so a favourite created this way never renders blank in
    the favourites list even after ``resort`` degrades to null (SET_NULL).

    Idempotent on an existing ``(user, resort)`` favourite: a pre-check
    returns the existing row without a second Open-Meteo call, and the
    ``IntegrityError`` from the partial-unique constraint is caught as the
    race backstop (mirrors the cap re-check pattern in ``create_favourite``).

    Args:
        user: The authenticated user favouriting the resort.
        resort: The Resort being favourited. Must be geocoded.

    Returns:
        The newly created (or pre-existing) Favourite.

    Raises:
        ResortNotGeocoded: When ``resort`` has no pin ``Location``.
        FavouriteLimitReached: When the user already holds
            ``settings.FAVOURITES_MAX_PER_USER`` favourites.

    """
    # SNOW-1144: the resort's pin, through the one accessor (its Location,
    # or transitionally the mirrored columns until SNOW-1147). The favourite
    # still mints its own row at that point — the user's copy, deleted with
    # the favourite — so only the coordinate is read from the pin.
    pin = resort.pin_coordinates
    if pin is None:
        raise ResortNotGeocoded(f"Resort {resort.pk} ({resort.name}) is not geocoded.")
    latitude, longitude = pin

    existing = Favourite.objects.filter(user=user, resort=resort).first()
    if existing is not None:
        return existing

    if Favourite.objects.for_user(user).count() >= settings.FAVOURITES_MAX_PER_USER:
        raise FavouriteLimitReached(
            f"User {user.pk} has reached the "
            f"{settings.FAVOURITES_MAX_PER_USER}-favourite limit."
        )

    # External HTTP calls — see create_favourite for why both sit outside
    # the transaction and why the address is resolved here rather than left
    # to the fill_what3words command.
    elevation = fetch_elevation(latitude, longitude)
    what3words = convert_to_3wa(latitude, longitude)

    try:
        with transaction.atomic():
            # Lock the user row before the cap re-check — see create_favourite
            # for the full race-condition rationale.
            get_user_model().objects.select_for_update().get(pk=user.pk)
            if (
                Favourite.objects.for_user(user).count()
                >= settings.FAVOURITES_MAX_PER_USER
            ):
                raise FavouriteLimitReached(
                    f"User {user.pk} has reached the "
                    f"{settings.FAVOURITES_MAX_PER_USER}-favourite limit."
                )
            # See create_favourite: minted inside the transaction, unnamed.
            location = Location.objects.create(
                latitude=latitude,
                longitude=longitude,
                elevation_m=elevation,
                what3words=what3words,
                what3words_fetched_at=timezone.now() if what3words else None,
            )
            favourite = Favourite.objects.create(
                user=user,
                name=resort.name,
                location=location,
                region=resort.region,
                resort=resort,
            )
    except IntegrityError:
        # Race backstop: another request created the same (user, resort)
        # favourite between the pre-check above and this write. The partial-
        # unique constraint rejects our insert; return the row that won.
        existing = Favourite.objects.filter(user=user, resort=resort).first()
        if existing is None:
            raise
        return existing

    logger.info(
        "Resort favourite created: user=%s resort=%s region=%s",
        user.pk,
        resort.pk,
        resort.region.region_id,
    )
    return favourite


def create_region_favourite(
    user: "User", region: "MicroRegion", *, enforce_cap: bool = True
) -> Favourite:
    """Create (or return the existing) region pin for ``user`` on ``region``.

    A region pin (SNOW-802) is a ``Favourite`` whose subject is the region
    itself: no ``Location`` is minted, no elevation is fetched, and the row
    carries no coordinate — it is a bookmark on the region's bulletin, the
    thing a ``Subscription`` row always was. ``name`` snapshots the region's
    name so the row reads sensibly wherever it is listed.

    Idempotent on an existing ``(user, region)`` region pin: a pre-check
    returns the existing row, and the ``IntegrityError`` from the partial
    unique constraint is caught as the race backstop.

    Args:
        user: The authenticated user pinning the region.
        region: The region being pinned.
        enforce_cap: Whether ``settings.FAVOURITES_MAX_PER_USER`` applies.
            ``False`` for a bulk writer that must not drop a user's regions
            on the floor because they also hold many placed pins — the
            SNOW-802 backfill wanted it, and ``seed_test_data`` still does.

    Returns:
        The newly created (or pre-existing) region pin.

    Raises:
        FavouriteLimitReached: When ``enforce_cap`` is set and the user
            already holds ``settings.FAVOURITES_MAX_PER_USER`` favourites.

    """
    existing = Favourite.objects.for_user(user).region_pins().filter(region=region)
    if (found := existing.first()) is not None:
        return found

    def _over_cap() -> bool:
        return (
            enforce_cap
            and Favourite.objects.for_user(user).count()
            >= settings.FAVOURITES_MAX_PER_USER
        )

    if _over_cap():
        raise FavouriteLimitReached(
            f"User {user.pk} has reached the "
            f"{settings.FAVOURITES_MAX_PER_USER}-favourite limit."
        )

    try:
        with transaction.atomic():
            # Lock the user row before the cap re-check — see create_favourite
            # for the full race-condition rationale.
            get_user_model().objects.select_for_update().get(pk=user.pk)
            if _over_cap():
                raise FavouriteLimitReached(
                    f"User {user.pk} has reached the "
                    f"{settings.FAVOURITES_MAX_PER_USER}-favourite limit."
                )
            favourite = Favourite.objects.create(
                user=user,
                name=region.name,
                region=region,
            )
    except IntegrityError:
        # The partial-unique constraint fired: a concurrent request pinned
        # the same region first. Return that row.
        logger.info(
            "Region pin race: user=%s region=%s already pinned; returning existing",
            user.pk,
            region.region_id,
        )
        return Favourite.objects.for_user(user).region_pins().get(region=region)

    logger.info("Region pin created: user=%s region=%s", user.pk, region.region_id)
    return favourite


def delete_region_favourite(user: "User", region: "MicroRegion") -> bool:
    """Delete ``user``'s region pin on ``region``, if there is one.

    Owner-checked by construction — only ``user``'s own row is addressed.
    No ``Location`` to sweep: a region pin never minted one.

    Args:
        user: The user whose pin is being removed.
        region: The pinned region.

    Returns:
        ``True`` when a pin was deleted, ``False`` when there was none.

    """
    deleted, _ = (
        Favourite.objects.for_user(user).region_pins().filter(region=region).delete()
    )
    if deleted:
        logger.info("Region pin deleted: user=%s region=%s", user.pk, region.region_id)
    return bool(deleted)


def region_alert_places(user: "User", region: "MicroRegion") -> FavouriteQuerySet:
    """Return ``user``'s places that earn alerts for ``region`` (SNOW-1498).

    A region pin on the region, or a saved resort in it — the places
    ``apps.bulletins.services.alerts.account_places`` counts for a region —
    narrowed by ``alertable()``, so a dropped pin or a retired resort is
    never one. Whatever their switch says: the caller filters on it.

    Args:
        user: The user whose places are read.
        region: The region they would alert for.

    Returns:
        The covering favourites.

    """
    return (
        Favourite.objects.for_user(user)
        .alertable()
        .filter(Q(region=region, location__isnull=True) | Q(resort__region=region))
    )


def set_region_alerts(user: "User", region: "MicroRegion", on: bool) -> bool:
    """Switch alerts for a region on or off for ``user`` (SNOW-1498).

    The write behind a region bulletin's "Alerts for this region" switch.
    On, every place the user follows in the region gets its alerts on; with
    none, a region pin is made, with its alerts on, so the region becomes a
    place they follow. Off, every such place gets its alerts off — a place
    is never deleted, so turning the switch off keeps the star. Account
    settings (``Account.notify_when``) are never touched.

    Args:
        user: The signed-in user.
        region: The region whose alerts are switched.
        on: The switch's new state.

    Returns:
        ``True`` when a region pin was created, so the caller can tell the
        map its star should fill.

    Raises:
        FavouriteLimitReached: When creating the pin would exceed
            ``settings.FAVOURITES_MAX_PER_USER``.

    """
    updated = region_alert_places(user, region).update(alerts=on)
    if not on or updated:
        logger.info(
            "Region alerts set: user=%s region=%s on=%s places=%s",
            user.pk,
            region.region_id,
            on,
            updated,
        )
        return False
    # A new pin's alerts default to on (``Favourite.alerts``).
    create_region_favourite(user, region)
    logger.info(
        "Region alerts set: user=%s region=%s on=True pin created",
        user.pk,
        region.region_id,
    )
    return True


def region_alert_switch(user: "User", region: "MicroRegion") -> dict[str, Any] | None:
    """Return the state a region's "Alerts for this region" switch renders.

    ``None`` for a user with no ``Account`` (an operator made with
    ``createsuperuser``), who has no alert settings to speak of. The caller
    checks sign-in and the ``bulletin_alerts`` flag first.

    Args:
        user: The signed-in user.
        region: The region on the page.

    Returns:
        ``on`` (a place in the region has its alerts on), ``account_off``
        (the account's alerts are off, so the switch alone sends nothing)
        and ``url`` (where the switch posts), or None.

    """
    account = getattr(user, "account", None)
    if account is None:
        return None
    return {
        "on": region_alert_places(user, region).filter(alerts=True).exists(),
        "account_off": account.notify_when == account.NotifyWhen.OFF,
        "url": reverse(
            "favourites:region_alerts", kwargs={"region_id": region.region_id}
        ),
    }


def delete_favourite_instance(favourite: Favourite) -> None:
    """Delete one favourite and sweep the location it minted.

    The one-row delete every path shares: the owner's ``delete_favourite``,
    account erasure's ``delete_favourites_for_user`` and the admin's
    ``FavouriteAdmin``. The row and the sweep share one atomic block, so a
    failed sweep leaves the favourite in place rather than deleting it and
    stranding its coordinate. A region pin has no location and deletes
    cleanly.

    Args:
        favourite: The favourite to delete.

    """
    with transaction.atomic():
        location = favourite.location
        favourite.delete()
        if location is not None:
            delete_location_if_orphaned(location)


def delete_favourite(user: "User", uuid: UUID) -> None:
    """Delete the given user's favourite by uuid.

    Owner-checked: only deletes a row belonging to ``user``.

    The favourite's **anonymous** ``Location`` is deleted with it, once
    nothing else references it — leaving it behind would accumulate
    orphan rows nothing can reach. A **named** location is curated data
    and is never deleted here, whatever referenced it.

    Args:
        user: The authenticated user requesting the deletion.
        uuid: The Favourite's uuid.

    Raises:
        Favourite.DoesNotExist: When no matching favourite is owned by
            this user.

    """
    favourite = Favourite.objects.for_user(user).get(uuid=uuid)
    delete_favourite_instance(favourite)
    logger.info("Favourite deleted: user=%s uuid=%s", user.pk, uuid)


def delete_favourites_for_user(user: "User") -> int:
    """Delete every favourite owned by ``user``, minted Locations included.

    The whole-roster counterpart to ``delete_favourite``, for account
    erasure. ``Favourite.user`` is ``CASCADE``, so deleting the user removes
    the favourite rows in bulk — but a bulk cascade runs no Python, so the
    anonymous ``Location`` each favourite minted would survive with its real
    coordinates and elevation, referenced by nothing. Deleting the rows one
    at a time here, before the user goes, is what puts the orphan sweep back
    on the erasure path.

    Deleting the favourite first and asking about its location second means
    two favourites sharing one location still resolve correctly: the first
    pass leaves the location alone (still referenced), the last pass takes
    it.

    Args:
        user: The user whose favourites are being removed.

    Returns:
        The number of favourites deleted.

    """
    deleted = 0
    with transaction.atomic():
        for favourite in Favourite.objects.for_user(user).select_related("location"):
            delete_favourite_instance(favourite)
            deleted += 1
    if deleted:
        logger.info("Favourites deleted for user=%s: %s row(s)", user.pk, deleted)
    return deleted
