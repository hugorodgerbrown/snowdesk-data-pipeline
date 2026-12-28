"""
apps/routes/device.py — a guest's saved routes, taken into an account (SNOW-1761).

A guest keeps an SAC tour, a line they drew or a GPX file on their own device
(docs/decisions/a-guests-saves-live-on-the-device.md). The device holds the
whole route, so there is nothing here to list or draw: the one thing the
server does is take each route into the account that signs in.

A route arrives as what it was made from, a tour's uuid or the waypoints of a
line, and is saved by the service that saves it for an account. So it is
checked, capped and sampled as any other, and nothing the device worked out
for itself is believed. A file (SNOW-1762) arrives as the track this server
read from it and signed (``services/device_tracks.py``). One with times is a
trip, as an account's upload is, and trips' own writer is passed in: this
package does not reach into ``apps.trips``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from uuid import UUID

from apps.routes.models import Route, SkiTour
from apps.routes.services.device_tracks import BadTrack, decode_track
from apps.routes.services.drawn import DrawnRouteError, clean_name, clean_waypoints
from apps.routes.services.gpx import ParsedRoute
from apps.routes.services.routes import create_drawn_route, save_parsed_route
from apps.routes.services.ski_tours import save_ski_tour

if TYPE_CHECKING:
    from django.contrib.auth.models import User

TOUR = "tour"
LINE = "line"
FILE = "file"


class BadDeviceRoute(ValueError):
    """A device's route cannot be read."""


class UnknownTour(LookupError):
    """The SAC tour a route was saved from is gone."""


@dataclass(frozen=True)
class DeviceRoute:
    """
    One route a device holds, as posted.

    Attributes:
        name: What the guest called it, "" for its own name.
        tour: The tour's swisstopo uuid; None for the other two.
        points: The line's stored points; empty for the other two.
        track: The file's parsed track; None for the other two.

    """

    name: str
    tour: UUID | None
    points: list[list[float | None]]
    track: ParsedRoute | None = None


def parse_route(body: Any) -> DeviceRoute:
    """
    Read one posted route.

    Args:
        body: The decoded JSON: ``{"kind": "tour", "ref", "name"}``,
            ``{"kind": "line", "points", "name"}`` or
            ``{"kind": "file", "track", "name"}``.

    Returns:
        The route.

    Raises:
        BadDeviceRoute: It is not one of those.

    """
    if not isinstance(body, dict):
        raise BadDeviceRoute("not an object")
    name = clean_name(body.get("name"))
    if body.get("kind") == TOUR:
        try:
            return DeviceRoute(name, UUID(str(body.get("ref"))), [])
        except ValueError as exc:
            raise BadDeviceRoute("no tour") from exc
    if body.get("kind") == FILE:
        try:
            return DeviceRoute(name, None, [], decode_track(body.get("track")))
        except BadTrack as exc:
            raise BadDeviceRoute(str(exc)) from exc
    if body.get("kind") != LINE:
        raise BadDeviceRoute("no kind")
    try:
        return DeviceRoute(name, None, clean_waypoints(body.get("points")))
    except DrawnRouteError as exc:
        raise BadDeviceRoute(str(exc)) from exc


def import_route(
    user: User, route: DeviceRoute, save_trip: Callable[[User, ParsedRoute], Any]
) -> Any:
    """
    Move one of a device's routes into an account.

    Asking twice gives the same route: the account's own copy of the tour, or
    its route on the same points, stands for the one posted. The check is
    made again under the lock the limit is counted under.

    Args:
        user: The reader who signed in.
        route: The route.
        save_trip: Keeps a track with times as the trip it is
            (``apps.trips.services.trips.keep_recording``). Trips have no
            limit, and are named by place and day, so the guest's name for
            it goes no further.

    Returns:
        The account's route, or its trip, new or not.

    Raises:
        UnknownTour: The tour is gone.
        apps.routes.services.routes.RouteLimitReached: The account is full.

    """
    held = Route.objects.for_user(user)
    if route.track is not None:
        if route.track.started_at is not None:
            return save_trip(user, route.track)
        return save_parsed_route(
            user,
            replace(route.track, name=route.name or route.track.name),
            unless=held.filter(source=Route.Source.GPX, points=route.track.points),
        )
    if route.tour is None:
        return create_drawn_route(
            user,
            route.points,
            name=route.name,
            unless=held.filter(source=Route.Source.DRAWN, points=route.points),
        )
    tour = SkiTour.objects.filter(source_uuid=route.tour).first()
    if tour is None:
        raise UnknownTour(route.tour)
    return save_ski_tour(
        user, tour, name=route.name, unless=held.filter(ski_tour_uuid=route.tour)
    )
