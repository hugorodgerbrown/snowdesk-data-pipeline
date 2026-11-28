"""make_tours — turn every stored route with times into a tour (SNOW-1562).

Since SNOW-1562 an uploaded GPX with times is a tour, a ``Trip`` that has
happened (``has_happened``, SNOW-1569) listed under Trips, and never a Route. Routes uploaded
before that keep their times on a Route, in Saved › Routes. This command
moves each of them across: one tour per route, carrying the route's track
and recording in the same fields (``apps.routes.services.track_render.
Recording``), then the route is deleted. Hugo's call (25 Nov 2026): the
tour is a copy, not a link back to the route — see
docs/decisions/a-tour-is-a-closed-trip.md and, since SNOW-1569,
docs/decisions/a-trip-is-a-day-a-route-is-a-line.md.

**The copy is the upload's own write.** ``apps.trips.services.trips.
write_tour``, the function ``create_tour`` calls, with the route's terrain
record, its edit's ``original`` and its crossed regions copied rather than
walked again, so the command asks no outside host anything. Its timing
record carries the rides' kinds already named, so a ride the route had
named stays named; a route whose rides were never named has its tour's
queued, as an upload's are.

**One transaction per route.** The tour, its meeting point, its organiser
row and the route's deletion commit together or not at all, so a failure
leaves the route where it was and a later run takes it again.

**The cap is tallied, not enforced.** A converted route is not new data,
and refusing it would leave the owner's recording stranded on a Route. An
owner whose organised trips then exceed ``TRIPS_MAX_PER_USER`` counts once
in ``over_cap_owners``; they cannot add another trip until they delete one.

**Skipped**, and left as it is:

- a route behind a share that can still be claimed (the welcome card's
  example among them, ``set_example_route``): deleting it would end the
  link the owner gave out;
- a route with a start time but no finish: SNOW-1562 closed a tour at
  the recording's finish, so it had nothing to close on, and the skip is
  kept as it was when ``has_happened`` replaced ``closed_at`` (SNOW-1569).

Idempotent: a converted route is gone, so a second run finds only the
skipped ones. Inline, not on the task runner (the rule 7 exemption, also
stated at the loop): it makes no outside call, the estate is a handful of
rows, and each is one transaction of a few inserts, so a run takes seconds.

Usage:
    # Preview — lists each route and what would happen, writing nothing.
    uv run python manage.py make_tours

    # Convert them.
    uv run python manage.py make_tours --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from typing import Any

from django.conf import settings
from django.core.management.base import CommandError
from django.db import transaction

from apps.core.command_iteration import iterate_rows
from apps.core.command_register import RegisteredCommand
from apps.routes.models import Route, RouteShare
from apps.routes.services.track_render import recording_label
from apps.trips.models import Trip
from apps.trips.services.slope import enqueue_trip_slope_sampling
from apps.trips.services.tours import enqueue_tour_lift_kinds
from apps.trips.services.trips import write_tour

logger = logging.getLogger(__name__)

# The route fields a tour carries under the same names (SNOW-1562).
_COPIED_FIELDS = (
    "points",
    "bounds",
    "distance_m",
    "ascent_m",
    "descent_m",
    "point_count",
    "source_point_count",
    "timing",
    "started_at",
    "finished_at",
    "gpx_element",
    "gpx_creator",
    "slope_samples",
    "original",
)


def convert_route(route: Route) -> Trip:
    """Copy one route into a tour and delete the route, in one transaction.

    Args:
        route: The route, with every field ``_COPIED_FIELDS`` names loaded.

    Returns:
        The tour.

    """
    fields = {name: getattr(route, name) for name in _COPIED_FIELDS}
    with transaction.atomic():
        tour = write_tour(
            route.user,
            fields,
            name=recording_label(route),
            crossed_regions=route.crossed_regions,
            lock_cap=False,
        )
        route.delete()
    # After the commit, as create_tour's are; each is a no-op when the
    # route had already been walked and its rides named.
    enqueue_trip_slope_sampling(tour)
    enqueue_tour_lift_kinds(tour)
    return tour


def _skip_reason(route: Route, shared: set[int]) -> str:
    """Say why a route stays a route, or return '' to convert it.

    Args:
        route: The candidate.
        shared: The pks of routes behind a share that can still be claimed.

    Returns:
        A short reason, or ''.

    """
    if route.pk in shared:
        return "behind a live share"
    if route.finished_at is None:
        return "no finish time"
    return ""


class Command(RegisteredCommand):
    """Turn each stored route with a start time into a tour.

    Read-only by default; pass --commit to convert. Exits non-zero if any
    route failed to convert.
    """

    help = (
        "Turn every stored route with times into a tour under Trips, then "
        "delete the route. Read-only unless --commit."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments.

        Args:
            parser: The argument parser to register on.

        """
        parser.add_argument(
            "--commit",
            action="store_true",
            help=(
                "Convert the routes. Without this flag the command lists "
                "them and writes nothing."
            ),
        )

    def _take(
        self,
        route: Route,
        shared: set[int],
        organised: dict[int, int],
        *,
        commit: bool,
        verbosity: int,
    ) -> str:
        """Convert one route, or say why not.

        Args:
            route: The candidate.
            shared: The pks of routes behind a live share.
            organised: Owner pk to trips organised, updated in place.
            commit: Write, or only count.
            verbosity: Django's ``--verbosity``; the skip reason prints at 1+.

        Returns:
            ``"converted"`` (or would be), ``"skipped"`` or ``"failed"``.

        """
        reason = _skip_reason(route, shared)
        if reason:
            if verbosity >= 1:
                self.stdout.write(f"  skipped: {reason}")
            return "skipped"
        if route.user_id not in organised:
            organised[route.user_id] = Trip.objects.filter(
                created_by_id=route.user_id
            ).count()
        if commit:
            try:
                convert_route(route)
            except Exception:  # noqa: BLE001 — one route's failure must not stop the run; it is counted and the run exits non-zero
                logger.exception("make_tours: route pk=%s failed", route.pk)
                return "failed"
        organised[route.user_id] += 1
        return "converted"

    def handle(self, *args: Any, **options: Any) -> None:
        """Convert, or preview converting, every candidate route.

        Args:
            args: Unused positional arguments.
            options: Parsed command-line options.

        Raises:
            CommandError: When any route failed to convert.

        """
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]

        # The user rides along for write_tour, and crossed_regions for the
        # copy, so a row costs no lazy load beyond its own inserts.
        candidates = (
            Route.objects.filter(started_at__isnull=False)
            .select_related("user")
            .only(
                "id",
                "uuid",
                "user",
                "name",
                "source_filename",
                "crossed_regions",
                *_COPIED_FIELDS,
            )
        )
        shared = set(
            RouteShare.objects.active()
            .filter(route__in=candidates.values("pk"))
            .values_list("route_id", flat=True)
        )
        total = candidates.count()
        flag_label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Turning {total} route(s) with times into recorded trips{flag_label}"
            )
        )

        # Owner pk -> trips organised once the run is done. Keys only.
        organised: dict[int, int] = {}
        outcomes = {"converted": 0, "skipped": 0, "failed": 0}
        # Rule 7 exempt (AGENTS.md, management command design): inline, not
        # through enqueue_each. It makes no outside call, the estate is a
        # handful of rows, and each row is one transaction of a few inserts
        # and a delete, so a whole run takes seconds.
        for route in iterate_rows(
            self,
            candidates,
            verbosity=verbosity,
            describe=lambda row: f"{row.user_id} {row.name or row.source_filename}",
        ):
            outcome = self._take(
                route, shared, organised, commit=commit, verbosity=verbosity
            )
            outcomes[outcome] += 1
        converted, skipped, failed = (
            outcomes["converted"],
            outcomes["skipped"],
            outcomes["failed"],
        )

        over_cap = sum(
            1 for count in organised.values() if count > settings.TRIPS_MAX_PER_USER
        )
        self.tally("converted", converted)
        self.tally("skipped", skipped)
        self.tally("over_cap_owners", over_cap)
        self.tally("failed", failed)
        logger.info(
            "make_tours finished: converted=%d skipped=%d over_cap_owners=%d "
            "failed=%d commit=%s",
            converted,
            skipped,
            over_cap,
            failed,
            commit,
        )
        if verbosity >= 1:
            verb = "converted" if commit else "would be converted"
            self.stdout.write(
                self.style.SUCCESS(
                    f"Done. {converted} route(s) {verb}, {skipped} skipped, "
                    f"{over_cap} owner(s) over the trips cap."
                )
            )
        if failed:
            raise CommandError(
                f"make_tours completed with {failed} failure(s). "
                "Check logs for details."
            )
