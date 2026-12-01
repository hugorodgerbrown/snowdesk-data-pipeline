"""
apps/trips/services/example.py — the sample shared trip the homepage opens.

SNOW-1604. The homepage's Trips card promises a shared trip plan, and a
first-time visitor has none to open. So they are shown one: Backside Mont
Fort, meeting at the Médran lift station in Verbier at nine. It mirrors the
example route (SNOW-1230, ``apps.routes.services.example``): the sample is
an ordinary shared ``Trip`` with ``is_example`` set, and what a visitor
sees is the ordinary public share page. What the flag changes:

- **It never expires.** ``TripQuerySet.shared()`` treats it as live
  whatever its ``share_expires_at``.
- **Nobody can join it.** ``trips:join`` answers 404 for its token and the
  share page draws no save card.
- **It is always today's.** ``apps.trips.views._present_example`` shows it
  dated today, so its forecast and danger level are today's. The stored
  date is the day it was set and is never read for display.

It belongs to the example route's owner (``EXAMPLE_OWNER_EMAIL``), an
account nobody signs in to, so it is in nobody's own trips list.
``set_example_trip`` (the command) is the only caller of
``set_example_trip`` (the function).

**The meeting point.** The scope named 46.0966, 7.2296, which swisstopo's
search places on Verbier's Place Centrale, about 460 m from the lift. The
coordinates below are swisstopo's own for the Médran gondola valley
station, "Verbier (télécabine)" (TLM_HALTESTELLE), from
``https://api3.geo.admin.ch/rest/services/api/SearchServer?searchText=Verbier&type=locations&sr=4326``,
checked on 1 December 2026.

**The three words are stored, not fetched.** A cloud session holds no
what3words key, so ``bead.shout.tailwind`` was written as given in the
ticket and has not been checked against what3words.com. Storing it means
the page never asks what3words for it either (``fill_what3words`` returns
a stored address as it is).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import time
from typing import TYPE_CHECKING

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from apps.routes.models import Route
from apps.routes.services.canonical import canonical_documents
from apps.routes.services.example import EXAMPLE_OWNER_EMAIL, example_owner
from apps.routes.services.routes import create_route
from apps.trips.models import Trip
from apps.trips.services.shares import mint_trip_share
from apps.trips.services.trips import create_trip

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)

# The tour, from the canonical corpus (SNOW-989).
EXAMPLE_TRIP_TRACK = "mont-fort-backside.gpx"
EXAMPLE_TRIP_NAME = "Backside Mont Fort"
EXAMPLE_TRIP_DESCRIPTION = (
    "Meet at Medran lift station at 9am. Bring transceiver and skins."
)
EXAMPLE_TRIP_START_TIME = time(9, 0)

# The Médran gondola valley station in Verbier; see the module docstring
# for the source.
EXAMPLE_MEETING_LATITUDE = 46.0939
EXAMPLE_MEETING_LONGITUDE = 7.2341
# Stored as given, never fetched; see the module docstring.
EXAMPLE_MEETING_WHAT3WORDS = "bead.shout.tailwind"


@dataclass(frozen=True)
class ExampleTripChanges:
    """What a run of ``set_example_trip`` changed, or would change.

    Each count is 0 or 1, so a read-only run and a writing one tally the
    same names.
    """

    routes_created: int
    trips_created: int
    example_set: int

    @property
    def any(self) -> bool:
        """Whether anything changed, or would.

        Returns:
            True when at least one count is 1.

        """
        return bool(self.routes_created or self.trips_created or self.example_set)


def example_trip() -> Trip | None:
    """Return the live example trip, or None when none is set.

    Returns:
        The example trip with its meeting point loaded, or None.

    """
    return Trip.objects.example().select_related("meeting_point").first()


def _owner_route(owner: "User") -> Route | None:
    """Return the example owner's copy of the example track, if it holds one.

    Args:
        owner: The example owner.

    Returns:
        The route, or None.

    """
    return (
        Route.objects.for_user(owner).filter(source_filename=EXAMPLE_TRIP_TRACK).first()
    )


def _owner_trip(owner: "User", route: Route) -> Trip | None:
    """Return the example owner's trip on ``route``, if it has made one.

    Args:
        owner: The example owner.
        route: The owner's copy of the example track.

    Returns:
        The trip, with its meeting point loaded, or None.

    """
    return (
        Trip.objects.filter(created_by=owner, route=route)
        .select_related("meeting_point")
        .order_by("-created_at")
        .first()
    )


def _is_set(trip: Trip | None) -> bool:
    """Whether ``trip`` is already the live example.

    Args:
        trip: The owner's trip, or None.

    Returns:
        True when the trip is marked and its link is live.

    """
    return trip is not None and trip.is_example and trip.share_is_live


def pending_example_trip_changes() -> ExampleTripChanges:
    """Say what ``set_example_trip`` would change, writing nothing.

    Reads only: the owner account is looked up, not created, and the
    terrain origin is not asked anything.

    Returns:
        The changes a ``set_example_trip`` run would make now.

    """
    owner = get_user_model().objects.filter(email=EXAMPLE_OWNER_EMAIL).first()
    route = _owner_route(owner) if owner is not None else None
    trip = _owner_trip(owner, route) if owner is not None and route else None
    return ExampleTripChanges(
        routes_created=int(route is None),
        trips_created=int(trip is None),
        example_set=int(not _is_set(trip)),
    )


def _example_route(owner: "User") -> tuple[Route, int]:
    """Return the owner's copy of the example track, importing it if absent.

    The same steps as ``set_example_route``'s own: the canonical file,
    through ``create_route``, the path an upload takes.

    Args:
        owner: The example owner.

    Returns:
        The route, and 1 when it was created here, else 0.

    """
    route = _owner_route(owner)
    if route is not None:
        return route, 0
    document = dict(canonical_documents())[EXAMPLE_TRIP_TRACK]
    return create_route(owner, document, source_filename=EXAMPLE_TRIP_TRACK), 1


def _example_meeting_trip(owner: "User", route: Route) -> tuple[Trip, int]:
    """Return the owner's trip on ``route``, planning it if absent.

    Dated today: the stored date is never shown (the page presents the
    example as today's), but a real day keeps the row an ordinary trip.

    Args:
        owner: The example owner.
        route: The owner's copy of the example track.

    Returns:
        The trip, and 1 when it was created here, else 0.

    """
    trip = _owner_trip(owner, route)
    created = 0
    if trip is None:
        trip = create_trip(
            owner,
            route_uuid=route.uuid,
            date=timezone.localdate(),
            start_time=EXAMPLE_TRIP_START_TIME,
            name=EXAMPLE_TRIP_NAME,
            description=EXAMPLE_TRIP_DESCRIPTION,
            latitude=EXAMPLE_MEETING_LATITUDE,
            longitude=EXAMPLE_MEETING_LONGITUDE,
        )
        created = 1
    meeting_point = trip.meeting_point
    if meeting_point.what3words != EXAMPLE_MEETING_WHAT3WORDS:
        meeting_point.what3words = EXAMPLE_MEETING_WHAT3WORDS
        meeting_point.what3words_fetched_at = timezone.now()
        meeting_point.save(
            update_fields=["what3words", "what3words_fetched_at", "updated_at"]
        )
    return trip, created


def _mark_example(owner: "User", trip: Trip) -> Trip:
    """Share ``trip`` and make it the one example.

    The token is minted through ``mint_trip_share``, the organiser's own
    Share. Any earlier example is unmarked in the same transaction that
    marks this one, so the one-example constraint never sees two; it keeps
    its token and ordinary expiry, so a link already copied from it runs
    out on the usual schedule rather than at once.

    Args:
        owner: The example owner, the trip's organiser.
        trip: The trip to mark.

    Returns:
        The trip, shared and marked.

    """
    if not trip.share_is_live:
        trip = mint_trip_share(owner, trip.uuid)
    with transaction.atomic():
        Trip.objects.filter(is_example=True).exclude(pk=trip.pk).update(
            is_example=False, updated_at=timezone.now()
        )
        trip.is_example = True
        trip.save(update_fields=["is_example", "updated_at"])
    return trip


def set_example_trip() -> tuple[Trip, ExampleTripChanges]:
    """Make the Backside Mont Fort trip the example, doing only what is missing.

    Three steps, each skipped when already in place: the owner's copy of
    the canonical track, the owner's trip on it (with its stored three
    words), and the live, marked share.

    Returns:
        The example trip, and what this run changed.

    """
    owner = example_owner()
    route, routes_created = _example_route(owner)
    trip, trips_created = _example_meeting_trip(owner, route)
    example_set = 0
    if not _is_set(trip):
        trip = _mark_example(owner, trip)
        example_set = 1
    changes = ExampleTripChanges(
        routes_created=routes_created,
        trips_created=trips_created,
        example_set=example_set,
    )
    if changes.any:
        logger.info(
            "Example trip set: trip=%s token=%s changes=%s",
            trip.uuid,
            trip.share_token,
            changes,
        )
    return trip, changes
