"""
apps/trips/services/trips.py — creating, editing and deleting a Trip.

The mutating entry points ``apps/trips/views.py`` calls: ``create_trip``,
``create_tour`` (SNOW-1562), ``update_trip``, ``delete_trip``, and the
account-erasure counterpart ``delete_trips_for_user``, both built on
``delete_trip_instance``, the one-row delete ``TripAdmin`` shares.

**The snapshot is copied here and nowhere else.** ``create_trip`` reads the
source ``Route``'s geometry and derived figures once, writes them onto the
``Trip``, and never looks at the route again. Everything downstream — the
trip page, the map, the elevation profile, the saved copy SNOW-824 writes —
reads the snapshot, so the organiser renaming or deleting their route
cannot change what the group was shown. See ``Trip``'s own docstring.

**The meeting point mints its own Location**, following
``apps.favourites.services.create_favourite`` exactly: ``Location.objects
.create(...)`` with no ``name`` and no ``kind``, inside the transaction that
writes the trip. Never ``anchor_location()`` — that helper deliberately
REUSES an existing anonymous row for a coordinate it has seen before, which
is right for fixture-derived points and wrong here: two trips meeting at the
same lift station are two rows, and a shared row would mean deleting one
trip could not sweep the location the other still uses (it could, via
PROTECT — but the two trips would also be editing each other's meeting
point, which is the real defect).

The per-user cap is ``settings.TRIPS_MAX_PER_USER``, enforced by the pair
below.

**A recorded trip** (SNOW-1562). ``create_tour`` makes one from an
uploaded GPX with times: no Route is written, the trips cap is the one
that counts, and the recording — every point's ``t``, the timing record,
the two ends and the file's provenance — lands on the trip itself. The day
and the meeting time are the recording's start in Europe/Zurich
wall-clock, and it has happened (``has_happened``). ``write_tour`` is the
write both it and ``make_tours`` use, so a converted route and an upload
become the same row. A tour is the one trip whose line may change after
it is made — its organiser may edit it — which is why a plan made from one
copies the line, time-free, as a plan made from a route does.

**A plan and a trip are one object** (SNOW-1569). It counts as a trip,
``has_happened``, while it holds trip notes, an observation or a GPX with
times, and ``apps.trips.services.happened.recompute_has_happened`` is
called inline after every write here that changes one of them. On any
day, before or after the plan's own, its organiser may write how the day
went: ``save_trip_notes`` saves them like any other field, and clearing
them makes the plan a plan again unless something else holds it.
``replace_trip_line`` is Upload GPX: the file becomes the trip's line. A
file with times is a recording, so the plan becomes a trip; an untimed
file clears the times, and the trip is a plan again unless notes or an
observation hold it. Both are the organiser's alone, and there is no date
gate (Hugo, 2026-11-26).

**A plan keeps an estimate** (SNOW-1570). ``_snapshot_of`` reads the
source's recording once for its total and moving time and stores them as
``planned_duration`` and ``planned_moving``, before the times are
stripped. ``replace_trip_line`` never writes them, so Upload GPX cannot
erase the estimate the plan was made with.

**A Suunto workout is a tour too** (SNOW-1652).
``apps.suunto.workout_import`` calls ``create_tour`` with an
``after_create`` callback that claims the workout's ledger row inside the
tour's own transaction. ``attach_recording`` moves that row to the plan
the tour is added to, and ``with_from_suunto`` marks the rows it links.
``add_to_offers`` lists, for a page of trips, the plans each recorded trip
may be added to from its "…" menu.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from datetime import timedelta
from typing import TYPE_CHECKING, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Exists, F, OuterRef, Q
from django.utils import timezone

from apps.locations.models import Location
from apps.locations.services.orphans import delete_location_if_orphaned
from apps.observations.models import FieldObservation
from apps.regions.services.track_regions import resolve_track_regions
from apps.routes.models import Route
from apps.routes.services.pending_uploads import (
    NoPendingUpload,
    claim_pending_upload_with,
    pending_upload,
)
from apps.routes.services.track_render import stamped_fields
from apps.suunto.models import SuuntoImportedWorkout
from apps.trips.models import TrackShare, Trip, TripParticipant
from apps.trips.services.happened import recompute_has_happened
from apps.trips.services.pace import refresh_trip_pace
from apps.trips.services.shares import share_expiry_for
from apps.trips.services.slope import enqueue_trip_slope_sampling
from apps.trips.services.tours import enqueue_tour_lift_kinds
from apps.trips.services.trip_naming import plan_again_name, trip_name
from track.timing import strip_time
from track.timing_summary import timing_summary

if TYPE_CHECKING:
    import datetime

    from django.contrib.auth.models import User
    from django.contrib.sessions.backends.base import SessionBase

    from apps.routes.services.gpx import ParsedRoute
    from apps.routes.services.track_render import Tracked
    from apps.trips.models import TripQuerySet

logger = logging.getLogger(__name__)

# Must match Trip.name / Trip.route_name max_lengths. A route may be named
# anything the uploaded GPX said, so the snapshot is truncated here rather
# than left to raise a DB DataError on a trip we could otherwise store.
_NAME_MAX_LENGTH = 100

# The Route fields a trip's snapshot inherits. Listed rather than derived
# from ``Route._meta`` so adding a field to Route is a deliberate decision
# about whether a trip should carry it, not an automatic yes. ``name`` is
# absent because it lands on ``Trip.route_name`` rather than ``Trip.name``;
# ``source_filename`` and the ``started_at``/``finished_at`` pair are absent
# because a trip is a PLAN and never a recording — see SNOW-824's copy for
# the other end of the same refusal. On the same refusal ``points`` is
# copied without a timed route's ``t`` (SNOW-751, ``_snapshot_of``), and
# ``timing`` is not carried at all.
_SNAPSHOT_FIELDS = (
    "points",
    "bounds",
    "distance_m",
    "ascent_m",
    "descent_m",
    "point_count",
    # SNOW-962. The ground under the track is as static as the track, so
    # it belongs in the snapshot beside it rather than being re-read from
    # a route that may since have been renamed, deleted, or resampled
    # against a rebuilt grid. Null when the source has never been sampled,
    # which ``create_trip`` answers by sampling the trip itself.
    "slope_samples",
    # SNOW-995. The ONE thing taken from the route's timing, and the
    # reason the ``started_at``/``finished_at`` refusal above still holds:
    # those are timestamps from some other day, this is a LENGTH, and a
    # six-hour track describes a six-hour day whenever it is skied.
    #
    # A PROPERTY on Route and a field on Trip — ``getattr`` below does not
    # care which, and ``Route.duration`` is derived from the two
    # timestamps rather than stored. Null when the source route was
    # untimed, which is the common case.
    "duration",
)


def _snapshot_of(route: "Tracked") -> dict[str, Any]:
    """Return the ``_SNAPSHOT_FIELDS`` values a trip copies from ``route``.

    ``points`` is time-free (SNOW-751): a trip is a plan, so a timed
    route's recorded ``t`` stays on the route, as its start and finish do.
    The source may be a tour (SNOW-1562): a plan made from one copies its
    line the same way, and none of the recorded fields beside it
    (``timing``, ``started_at``, ``finished_at``, the file's provenance,
    ``original``) are in ``_SNAPSHOT_FIELDS``, so a plan carries none.
    SNOW-1570: the estimate is read off the recording first
    (``_planned_estimate``).

    Args:
        route: The trip's source: a Route, or a tour.

    Returns:
        One value per ``_SNAPSHOT_FIELDS`` name, plus ``planned_duration``
        and ``planned_moving``.

    """
    fields = {field: getattr(route, field) for field in _SNAPSHOT_FIELDS}
    fields.update(_planned_estimate(route))
    fields["points"] = strip_time(route.points)
    return fields


def _planned_estimate(route: "Tracked") -> dict[str, timedelta | None]:
    """Return the estimate a plan copies from its source (SNOW-1570).

    Read from the source's recording (``track.timing_summary``) BEFORE
    ``strip_time`` takes the times away: its total time and its moving
    time. A source with no timing record falls back to what it already
    carries: a plan planned again keeps that plan's estimate, and a route
    with timestamps but no timing record gives its elapsed time alone.

    Args:
        route: The trip's source: a Route, a tour or a plan.

    Returns:
        ``planned_duration`` and ``planned_moving``, either possibly None.

    """
    summary = timing_summary(route.points, getattr(route, "timing", None))
    if summary is not None:
        total = timedelta(seconds=summary["total_s"])
        moving = timedelta(seconds=summary["moving_s"])
        return {
            "planned_duration": total if total > timedelta(0) else None,
            "planned_moving": moving if moving > timedelta(0) else None,
        }
    planned = getattr(route, "planned_duration", None)
    if planned is not None:
        return {
            "planned_duration": planned,
            "planned_moving": getattr(route, "planned_moving", None),
        }
    return {
        "planned_duration": getattr(route, "duration", None),
        "planned_moving": None,
    }


class TripLimitReached(Exception):
    """Raised when a user has reached ``settings.TRIPS_MAX_PER_USER``."""


# ---------------------------------------------------------------------------
# The cap
# ---------------------------------------------------------------------------
#
# A deliberate SIBLING of ``apps.routes.services.routes._assert_under_cap`` /
# ``_locked_cap_recheck`` rather than a call into them. Those two are
# hard-coded to ``Route.objects.for_user`` and
# ``settings.ROUTES_MAX_PER_USER``, so they cannot enforce a trips cap; what
# is shared is the IDIOM (SNOW-465's ``create_favourite`` is the original),
# and the idiom is four lines. Generalising it would mean a helper taking a
# queryset, a setting name and an exception class — three parameters to
# avoid eight lines, in ``apps/core/`` where neither caller lives. If a
# fourth caller appears, that is the moment; three is not yet it.
#
# The routes pair IS reused verbatim by ``apps/trips/services/routes.py``,
# where the cap genuinely is the routes cap.


def _assert_under_cap(user: "User") -> None:
    """Raise ``TripLimitReached`` when the user is already at the cap.

    The cheap, unlocked check: racy on its own, and not the enforcement —
    it is the early exit that keeps the snapshot copy and the Location
    mint from happening for a row that cannot be stored.

    Counted over trips the user ORGANISED, not trips they are on: joining
    a friend's trip is not a thing this account should be rationed for,
    and a cap that counted joins would let one prolific organiser exhaust
    everybody else's.

    Args:
        user: The user about to gain a trip.

    Raises:
        TripLimitReached: When the user already organises
            ``settings.TRIPS_MAX_PER_USER`` trips.

    """
    if Trip.objects.filter(created_by=user).count() >= settings.TRIPS_MAX_PER_USER:
        raise TripLimitReached(
            f"User {user.pk} has reached the {settings.TRIPS_MAX_PER_USER}-trip limit."
        )


def _locked_cap_recheck(user: "User") -> None:
    """Lock the user row, then re-check the cap. Call inside ``atomic()``.

    Locking first is what makes the cap hold under concurrency. A bare
    ``count()`` takes no lock, so under PostgreSQL READ COMMITTED two
    requests could both read below the cap and both insert.
    ``select_for_update()`` makes the second transaction block until the
    first commits, so its count reflects the first insert. On SQLite
    (tests) ``FOR UPDATE`` is a silent no-op, which is why this is argued
    rather than demonstrated.

    The lock is on the USER row: the thing being serialised is "how many
    trips does this user organise", and there is no row to lock for a trip
    that does not exist yet.

    Args:
        user: The user about to gain a trip.

    Raises:
        TripLimitReached: When the user already organises
            ``settings.TRIPS_MAX_PER_USER`` trips.

    """
    get_user_model().objects.select_for_update().get(pk=user.pk)
    _assert_under_cap(user)


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------


def _meeting_coordinates(
    route: "Tracked",
    latitude: float | None,
    longitude: float | None,
) -> tuple[float, float]:
    """Return the (latitude, longitude) the meeting point sits at.

    An explicit pair wins; otherwise the route's FIRST coordinate is the
    default, because the start of the track is where a group meets far
    more often than not. Coordinate arguments are latitude-first, per the
    repo convention, while ``Route.points`` stores ``[lon, lat, ele]`` in
    GeoJSON axis order — the swap happens here, once, rather than at every
    call site.

    Args:
        route: The source route, read for its first stored coordinate.
        latitude: Explicit latitude, or None to take the route's.
        longitude: Explicit longitude, or None to take the route's.

    Returns:
        The (latitude, longitude) pair to mint the Location at.

    Raises:
        ValueError: When no explicit pair was given and the route stores
            no coordinates to default from.

    """
    if latitude is not None and longitude is not None:
        return latitude, longitude

    if not route.points:
        raise ValueError(
            f"{type(route).__name__} {route.pk} has no coordinates to place a "
            "meeting point at."
        )
    first = route.points[0]
    return float(first[1]), float(first[0])


def create_trip(
    user: "User",
    *,
    route_uuid: UUID | None = None,
    tour_uuid: UUID | None = None,
    date: "datetime.date",
    start_time: "datetime.time",
    name: str = "",
    description: str = "",
    latitude: float | None = None,
    longitude: float | None = None,
) -> Trip:
    """Create a trip from one of the user's own routes, or from a trip they are on.

    SNOW-1562: ``tour_uuid`` plans the day again from a trip the user is
    on, organised or joined; the plan copies its line time-free, and has no
    source route. Exactly one of ``route_uuid`` and ``tour_uuid`` is given.
    SNOW-1570: the source may be a plan as well as a trip that happened,
    since Plan again is on every trip's page.

    Owner-scoped by the lookup and not by a check afterwards: a uuid that
    is not this user's raises ``Route.DoesNotExist``, which the view turns
    into a 404 rather than a 403, so a probing request cannot tell "not
    yours" from "doesn't exist".

    The cap is checked twice — an unlocked early exit, then a locked
    re-check inside the transaction. The snapshot copy, the meeting
    point's ``Location`` and the organiser's own participant row are all
    written inside that one transaction, so a failed re-check cannot leave
    an orphaned Location behind.

    Args:
        user: The authenticated organiser.
        route_uuid: The source Route's uuid. Must belong to ``user``.
        tour_uuid: The source trip's uuid, instead: a plan or a trip that
            happened, which ``user`` is on.
        date: The day of the trip — wall-clock at the meeting point.
        start_time: The meeting time — likewise wall-clock.
        name: The organiser's label for the trip. Defaults to "".
        description: The organiser's note to the group. Defaults to "".
        latitude: Explicit meeting-point latitude, or None to default to
            the route's first coordinate.
        longitude: Explicit meeting-point longitude, on the same terms.

    Returns:
        The newly created Trip.

    Raises:
        Route.DoesNotExist: When no route with that uuid belongs to
            ``user``.
        Trip.DoesNotExist: When no trip with that uuid is one ``user`` is
            on.
        TripLimitReached: When the user already organises
            ``settings.TRIPS_MAX_PER_USER`` trips.
        ValueError: When the meeting point can be neither given nor
            derived — see ``_meeting_coordinates``.

    """
    _assert_under_cap(user)

    source: Route | Trip
    if tour_uuid is not None:
        source = Trip.objects.for_user(user).get(uuid=tour_uuid)
        source_route: Route | None = None
        # SNOW-1584: not the old day's generated "Verbier · Fri 13 Mar".
        source_name = plan_again_name(source)
    elif route_uuid is not None:
        source_route = Route.objects.for_user(user).get(uuid=route_uuid)
        source = source_route
        source_name = source_route.name
    else:
        raise ValueError("A trip is planned from a route or a tour.")
    route = source
    meeting_latitude, meeting_longitude = _meeting_coordinates(
        route, latitude, longitude
    )
    # SNOW-945: the regions the route crosses — the route's own list, or
    # resolved from its points when it predates the backfill. Stored on the
    # trip because the route can be deleted. Passed beside the snapshot
    # rather than through _SNAPSHOT_FIELDS (see
    # docs/decisions/a-trip-is-one-object-with-a-roster.md). Outside the
    # transaction, so no geometry walk holds a lock.
    crossed = (
        route.crossed_regions
        if route.crossed_regions is not None
        else resolve_track_regions(route.points)
    )

    with transaction.atomic():
        _locked_cap_recheck(user)
        # No name and no kind: naming a place is a curation act, and this
        # point is one trip's meeting spot rather than a place on the map.
        # ``elevation_m`` is left null — it is resolved out of band, and a
        # meeting point's height is not a figure any trip surface reads.
        meeting_point = Location.objects.create(
            latitude=meeting_latitude,
            longitude=meeting_longitude,
        )
        trip = Trip.objects.create(
            created_by=user,
            route=source_route,
            meeting_point=meeting_point,
            date=date,
            start_time=start_time,
            name=name[:_NAME_MAX_LENGTH],
            description=description,
            route_name=source_name[:_NAME_MAX_LENGTH],
            crossed_regions=crossed,
            # SNOW-1309: with the snapshot's render, built from the
            # snapshot itself.
            **stamped_fields(_snapshot_of(route)),
        )
        # The organiser is ON the trip, from the first moment it exists.
        # See TripParticipant's docstring for why this is a row rather than
        # a special case in every roster query.
        TripParticipant.objects.create(trip=trip, user=user)

    # AFTER the block closes, which is the placement
    # ``enqueue_trip_slope_sampling`` demands and the one every other
    # enqueue in this codebase observes. A no-op unless the snapshot came
    # from a route nothing had sampled yet.
    enqueue_trip_slope_sampling(trip)

    logger.info(
        "Trip created: user=%s uuid=%s from %s %s",
        user.pk,
        trip.uuid,
        type(source).__name__,
        source.uuid,
    )
    return trip


# The day a tour was skied is read in the Alps' own wall-clock, as every
# trip's date and meeting time are: the recording's instant, converted once.
_TOUR_ZONE = ZoneInfo("Europe/Zurich")


def recording_day(started_at: "datetime.datetime") -> "datetime.date":
    """Return the day a recording was made, in Europe/Zurich (SNOW-1568).

    The date ``write_tour`` gives the trip, for a caller that has no trip:
    the at-cap upload looking for same-day trips to add itself to.

    Args:
        started_at: The recording's start, aware.

    Returns:
        Its date on the Alps' wall-clock.

    """
    return started_at.astimezone(_TOUR_ZONE).date()


def write_tour(
    user: "User",
    fields: dict[str, Any],
    *,
    name: str,
    crossed_regions: list[str] | None,
    lock_cap: bool = True,
    inside_transaction: Callable[[], None] | None = None,
    after_create: Callable[[Trip], None] | None = None,
) -> Trip:
    """Write one tour, its meeting point and its organiser's row (SNOW-1562).

    The one write ``create_tour`` and ``make_tours`` share. One transaction
    holds the cap's re-check, the meeting point's ``Location``, the trip
    and the participant row, so a failure in any leaves none of them.

    Args:
        user: The organiser.
        fields: The tour's track and recording: ``points`` (timed),
            ``bounds``, ``distance_m``, ``ascent_m``, ``descent_m``,
            ``point_count``, ``source_point_count``, ``timing``,
            ``started_at``, ``finished_at``, ``gpx_element``,
            ``gpx_creator``, and optionally ``slope_samples`` and
            ``original``.
        name: The tour's label.
        crossed_regions: The regions the track crosses, resolved by the
            caller outside the transaction.
        lock_cap: Re-check the trips cap under the user row's lock. A
            conversion of an existing route passes False: it is not new
            data, and is tallied instead.
        inside_transaction: Called inside the transaction, after the cap's
            re-check and before any row is written, so what it does commits
            or rolls back with the tour. A pending upload's Save takes its
            session entry here; raising stops the write.
        after_create: Called inside the transaction with the saved tour,
            after its organiser's row (SNOW-1652). A Suunto import claims
            its ledger row here, so the claim and the tour commit or roll
            back together; raising undoes the tour.

    Returns:
        The tour.

    Raises:
        TripLimitReached: When ``lock_cap`` and the user is at the cap.

    """
    started_at = fields["started_at"]
    finished_at = fields["finished_at"]
    local_start = started_at.astimezone(_TOUR_ZONE)
    meeting_latitude, meeting_longitude = (
        float(fields["points"][0][1]),
        float(fields["points"][0][0]),
    )
    with transaction.atomic():
        if lock_cap:
            _locked_cap_recheck(user)
        if inside_transaction is not None:
            inside_transaction()
        meeting_point = Location.objects.create(
            latitude=meeting_latitude,
            longitude=meeting_longitude,
        )
        trip = Trip.objects.create(
            created_by=user,
            route=None,
            meeting_point=meeting_point,
            date=local_start.date(),
            start_time=local_start.time().replace(microsecond=0, tzinfo=None),
            name=name[:_NAME_MAX_LENGTH],
            route_name=name[:_NAME_MAX_LENGTH],
            crossed_regions=crossed_regions,
            has_happened=True,
            duration=finished_at - started_at if finished_at else None,
            # The render is built from the recording, its rides placed on
            # the timed points (SNOW-994), as an upload's is.
            **stamped_fields({"slope_samples": None, **fields}),
        )
        TripParticipant.objects.create(trip=trip, user=user)
        if after_create is not None:
            after_create(trip)
    return trip


def create_tour(
    user: "User",
    parsed: "ParsedRoute",
    source_filename: str = "",
    *,
    inside_transaction: Callable[[], None] | None = None,
    after_create: Callable[[Trip], None] | None = None,
) -> Trip:
    """Make a tour from an uploaded GPX with times (SNOW-1562).

    No Route is written: the trips cap is checked, never the routes cap,
    and the recording lands on the trip. The terrain walk and the lift
    naming are queued after the commit, as an upload's are.

    Args:
        user: The uploader, who becomes the organiser.
        parsed: The parsed file; ``started_at`` must be set.
        source_filename: The file's name, logged only. Since SNOW-1568 a
            trip is named by place and date (``trip_naming.trip_name``),
            never after the file or the name inside it.
        inside_transaction: Passed to ``write_tour``: run inside its
            transaction, before the tour is written. The GPX Explorer's
            pending upload takes its session entry here, so a Save refused
            at the cap leaves the entry in place.
        after_create: Passed to ``write_tour``: run inside its transaction
            with the saved tour (SNOW-1652). A Suunto import links its
            ledger row to the tour here.

    Returns:
        The tour.

    Raises:
        TripLimitReached: When the user already organises
            ``settings.TRIPS_MAX_PER_USER`` trips.
        ValueError: When the file carries no times.

    """
    if parsed.started_at is None or not parsed.points:
        raise ValueError("A tour needs a recording with times.")
    _assert_under_cap(user)
    # Outside the transaction, as an upload's is: no geometry walk holds a lock.
    crossed = resolve_track_regions(strip_time(parsed.points))
    # SNOW-1568: "Verbier · Fri 13 Mar", on the day write_tour gives it.
    name = trip_name(recording_day(parsed.started_at), parsed.bounds, crossed)
    trip = write_tour(
        user,
        {
            "points": parsed.points,
            "bounds": parsed.bounds,
            "distance_m": parsed.distance_m,
            "ascent_m": parsed.ascent_m,
            "descent_m": parsed.descent_m,
            "point_count": parsed.point_count,
            "source_point_count": parsed.source_point_count,
            "timing": parsed.timing,
            "started_at": parsed.started_at,
            "finished_at": parsed.finished_at,
            # The parser names the GPX tag; the field stores it upper case.
            "gpx_element": parsed.element.upper(),
            "gpx_creator": parsed.creator,
        },
        name=name,
        crossed_regions=crossed,
        inside_transaction=inside_transaction,
        after_create=after_create,
    )
    logger.info(
        "Tour created: user=%s uuid=%s file=%r points=%d/%d",
        user.pk,
        trip.uuid,
        source_filename,
        parsed.point_count,
        parsed.source_point_count,
    )
    # SNOW-1650: the day's pace record, from the device's heights until
    # the terrain walk lands and refreshes it.
    refresh_trip_pace(trip)
    # After the commit, never inside it — see enqueue_trip_slope_sampling.
    enqueue_trip_slope_sampling(trip)
    enqueue_tour_lift_kinds(trip)
    return trip


# ---------------------------------------------------------------------------
# Trip notes and Upload GPX (SNOW-1563)
# ---------------------------------------------------------------------------

# Trip notes are a write-up, not a document: long enough for a day's account.
NOTES_MAX_LENGTH = 5000


def organised_trip(user: "User", uuid: UUID) -> Trip:
    """Return one of the organiser's trips, plan or tour, on any day.

    What Save and Upload GPX both write to (SNOW-1563). There is no date
    gate: trip notes and a GPX are taken whenever the organiser offers
    them (Hugo, 2026-11-26).

    Args:
        user: The organiser.
        uuid: The trip's uuid.

    Returns:
        The trip.

    Raises:
        Trip.DoesNotExist: When ``user`` organised no trip with that uuid.

    """
    return Trip.objects.get(uuid=uuid, created_by=user)


def save_trip_notes(user: "User", uuid: UUID, notes: str) -> Trip:
    """Save a trip's notes, then recompute whether it happened (SNOW-1569).

    Save on the Trip notes sheet, like any other field: nothing closes.
    Notes that are not blank make a plan a trip; blank notes, or notes
    cleared, leave it a plan unless an observation or a GPX with times
    holds it (``recompute_has_happened``).

    Args:
        user: The organiser.
        uuid: The trip's uuid.
        notes: The notes, trimmed and cut to ``NOTES_MAX_LENGTH``.

    Returns:
        The trip, re-read.

    Raises:
        Trip.DoesNotExist: When ``user`` organised no trip with that uuid.

    """
    with transaction.atomic():
        trip = organised_trip(user, uuid)
        trip.notes = notes.strip()[:NOTES_MAX_LENGTH]
        trip.save(update_fields=["notes", "updated_at"])
        happened = recompute_has_happened(trip.pk)
    trip.has_happened = happened
    logger.info(
        "Trip notes saved: user=%s uuid=%s happened=%s", user.pk, uuid, happened
    )
    return trip


def replace_trip_line(trip: Trip, parsed: "ParsedRoute") -> Trip:
    """Make an uploaded GPX the trip's line (SNOW-1563, Upload GPX).

    The snapshot is rewritten from the file. A file with times keeps them:
    every point's ``t``, the timing record, the two ends, the length and
    the file's provenance, so the tour shows its Time line as any tour
    does. A file without them clears all of those. Either way the edit's
    ``original`` goes, since it described the old line, and the terrain
    record with it: the render is re-stamped from the new line at once,
    and the walk and, for a timed file, the lift naming are queued after
    the commit. The meeting point stays as it was.

    **A timed file makes a plan a trip** (Hugo, 2026-11-26; SNOW-1569). A
    recording has happened, so a plan given one is the same object, now
    counted as a trip. A plan that had not happened is stamped as
    ``write_tour`` stamps a trip made from an upload: the day and the
    meeting time are the recording's start in Europe/Zurich wall-clock. A
    trip that had already happened keeps its day and time. An untimed file
    clears ``started_at``, so ``recompute_has_happened`` makes the trip a
    plan again unless notes or an observation hold it.

    Args:
        trip: The trip, already authorised.
        parsed: The parsed file.

    Returns:
        The trip, re-read.

    """
    started, finished = parsed.started_at, parsed.finished_at
    timed = started is not None
    # Outside the transaction, as an upload's is: no geometry walk holds a lock.
    crossed = resolve_track_regions(strip_time(parsed.points))
    fields: dict[str, Any] = {
        "points": parsed.points if timed else strip_time(parsed.points),
        "bounds": parsed.bounds,
        "distance_m": parsed.distance_m,
        "ascent_m": parsed.ascent_m,
        "descent_m": parsed.descent_m,
        "point_count": parsed.point_count,
        "source_point_count": parsed.source_point_count if timed else None,
        "timing": parsed.timing if timed else None,
        "started_at": started,
        "finished_at": finished if timed else None,
        "duration": (
            finished - started if started is not None and finished is not None else None
        ),
        "gpx_element": parsed.element.upper() if timed else "",
        "gpx_creator": parsed.creator if timed else "",
        "crossed_regions": crossed,
        "original": None,
        "slope_samples": None,
    }
    stamps_day = started is not None and not trip.has_happened
    if started is not None and stamps_day:
        local_start = started.astimezone(_TOUR_ZONE)
        fields["date"] = local_start.date()
        fields["start_time"] = local_start.time().replace(microsecond=0, tzinfo=None)
    if "date" in fields and fields["date"] != trip.date and trip.share_token:
        # The link's life follows the trip's day (SNOW-1584). The instance
        # is re-read below, so its date is set here only to price the link.
        trip.date = fields["date"]
        fields["share_expires_at"] = share_expiry_for(trip, timezone.now())
    stamped = stamped_fields(fields)
    with transaction.atomic():
        Trip.objects.filter(pk=trip.pk).update(**stamped, updated_at=timezone.now())
        # A route saved from the old line is no longer this trip's line,
        # so it stops answering "Route saved" for it.
        Route.objects.filter(skied_on_trip=trip).update(skied_on_trip=None)
        recompute_has_happened(trip.pk)
    trip.refresh_from_db()
    logger.info(
        "Trip line replaced: uuid=%s timed=%s restamped=%s happened=%s points=%d",
        trip.uuid,
        timed,
        stamps_day,
        trip.has_happened,
        parsed.point_count,
    )
    # SNOW-1650: the new line's pace record, or none for an untimed file.
    refresh_trip_pace(trip)
    # After the commit, never inside it — see enqueue_trip_slope_sampling.
    enqueue_trip_slope_sampling(trip)
    if timed:
        enqueue_tour_lift_kinds(trip)
    return trip


# ---------------------------------------------------------------------------
# Add to: a recording joins a same-day trip (SNOW-1568)
# ---------------------------------------------------------------------------


class RecordingTargetRefused(Exception):
    """Raised when a trip may not take a recording through Add to."""


def recording_target_filter() -> Q:
    """Return what a trip must be to take a recording through Add to.

    THE ONE PLACE the rule lives, so it can be flipped (SNOW-1568, an open
    question for Hugo). Today: a trip with no recorded line. A trip that
    already has one is neither offered nor accepted, so Add to never
    replaces a recording; Upload GPX on the trip itself still can.

    Returns:
        The filter, for ``Trip.objects``.

    """
    return Q(started_at__isnull=True)


def add_to_candidates(
    user: "User", day: "datetime.date", *, exclude_pk: int | None = None
) -> "TripQuerySet":
    """Return the trips a recording on ``day`` may be added to.

    The other trips ``user`` organises on the same date that pass
    ``recording_target_filter``, earliest first.

    Args:
        user: The organiser.
        day: The recording's date.
        exclude_pk: The recording's own trip, left out.

    Returns:
        The candidates.

    """
    candidates = Trip.objects.filter(created_by=user, date=day).filter(
        recording_target_filter()
    )
    if exclude_pk is not None:
        candidates = candidates.exclude(pk=exclude_pk)
    return candidates.order_by("start_time", "created_at")


def recorded_trip_offers(trip: Trip) -> dict[str, Any]:
    """Return what the result card offers for a recorded trip (SNOW-1568).

    The context ``trips/partials/_tour_uploaded.html`` renders: the trip,
    whether its line is already saved as a route, and the same-day trips
    its recording may be added to.

    Args:
        trip: A recorded trip, as its organiser sees it.

    Returns:
        ``{"trip", "route_saved", "add_to"}``.

    """
    return {
        "trip": trip,
        "route_saved": Route.objects.filter(skied_on_trip=trip).exists(),
        "add_to": list(
            add_to_candidates(trip.created_by, trip.date, exclude_pk=trip.pk)
        ),
    }


def _assert_target(user: "User", target: Trip, day: "datetime.date") -> None:
    """Refuse a target ``user`` does not organise, on another day, or recorded.

    The same checks ``add_to_candidates`` lists by, so a hand-made POST can
    reach no trip the card would not have offered. The recorded check is
    made again, conditionally, by the write itself (``_write_recording``).

    Args:
        user: The organiser.
        target: The trip the recording is to join.
        day: The recording's day, in Europe/Zurich (``recording_day``).

    Raises:
        Trip.DoesNotExist: When ``user`` does not organise ``target``.
        RecordingTargetRefused: When ``target`` is on another day, or fails
            ``recording_target_filter``.

    """
    if target.created_by_id != user.pk:
        raise Trip.DoesNotExist(f"User {user.pk} does not organise {target.uuid}.")
    if target.date != day:
        raise RecordingTargetRefused(
            f"Trip {target.uuid} is on {target.date}, not the recording's {day}."
        )
    if not Trip.objects.filter(pk=target.pk).filter(recording_target_filter()).exists():
        raise RecordingTargetRefused(f"Trip {target.uuid} already has a recording.")


def _write_recording(target: Trip, fields: dict[str, Any]) -> None:
    """Write a recording onto ``target``, as ``replace_trip_line`` does.

    The target keeps its name, its date, its notes and its meeting point.
    A plan's meeting time becomes the recording's start; a trip that had
    already happened keeps its time. The render is re-stamped from the new
    line, and the target's ``has_happened`` is recomputed (SNOW-1569).
    Call inside the caller's transaction.

    The update is conditional on ``recording_target_filter``, so a target
    that gained a recording since ``_assert_target`` looked is refused
    rather than overwritten, and the caller's transaction rolls back.

    Args:
        target: The trip taking the recording.
        fields: The recording's track, figures, timing and provenance.

    Raises:
        RecordingTargetRefused: When the row no longer passes
            ``recording_target_filter``.

    """
    fields = {**fields, "original": None}
    started = fields["started_at"]
    if not target.has_happened:
        local_start = started.astimezone(_TOUR_ZONE)
        fields["start_time"] = local_start.time().replace(microsecond=0, tzinfo=None)
    stamped = stamped_fields(fields)
    written = (
        Trip.objects.filter(pk=target.pk)
        .filter(recording_target_filter())
        .update(**stamped, updated_at=timezone.now())
    )
    if written == 0:
        raise RecordingTargetRefused(f"Trip {target.uuid} already has a recording.")
    recompute_has_happened(target.pk)


def _queue_recording_work(trip: Trip) -> None:
    """Refresh the pace record, then queue the walk and lift naming.

    Called after the commit.

    The pace record is not copied with the recording: it is rebuilt here
    from the target's own line (SNOW-1650), since a copied terrain record
    means no walk will land to refresh it later.

    Args:
        trip: The trip that has just taken a recording, re-read.

    """
    refresh_trip_pace(trip)
    if trip.slope_samples is None:
        enqueue_trip_slope_sampling(trip)
    enqueue_tour_lift_kinds(trip)


# The recording a trip hands over to the trip it is added to.
_RECORDING_FIELDS = (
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
    "duration",
    "gpx_element",
    "gpx_creator",
    "crossed_regions",
    "slope_samples",
)


def _pks_holding_more(trips: Sequence[Trip]) -> set[int]:
    """Return the pks of ``trips`` that hold more than their recording.

    THE ONE PLACE the rule lives: what Add to would lose by deleting the
    source. ``attach_recording`` asks it of one locked trip; a list asks it
    of every row at once (``add_to_offers``, SNOW-1652), in three queries
    however many rows there are.

    Args:
        trips: The source trips, with ``notes`` and ``share_token`` loaded.

    Returns:
        The pks of those with notes, a share link, a live track share,
        observations or a participant other than their organiser.

    """
    holding = {trip.pk for trip in trips if trip.notes.strip() or trip.share_token}
    rest = [trip.pk for trip in trips if trip.pk not in holding]
    if not rest:
        return holding
    holding.update(
        TrackShare.objects.live()
        .filter(trip_id__in=rest)
        .values_list("trip_id", flat=True)
    )
    holding.update(
        FieldObservation.objects.filter(trip_id__in=rest).values_list(
            "trip_id", flat=True
        )
    )
    holding.update(
        TripParticipant.objects.filter(trip_id__in=rest)
        .exclude(user_id=F("trip__created_by_id"))
        .values_list("trip_id", flat=True)
    )
    return holding


def _holds_more_than_its_recording(trip: Trip) -> bool:
    """Return whether ``trip`` holds anything Add to would lose by deleting it.

    Args:
        trip: The source trip, locked.

    Returns:
        True when it has notes, a share link, a live track share, observations
        or a participant other than its organiser.

    """
    return trip.pk in _pks_holding_more([trip])


def add_to_offers(user: "User", trips: Sequence[Trip]) -> dict[int, list[Trip]]:
    """Return the plans each of ``user``'s recorded trips may be added to.

    The "…" menu's "Add to <plan>" items (SNOW-1652): one per same-day trip
    of the organiser's with no recording (``recording_target_filter``),
    for each recorded trip they organise that ``attach_recording`` would
    take, so the menu never offers what the write would refuse. A list of
    any length costs one query for the plans and, only when a recorded trip
    has a same-day plan, three for ``_pks_holding_more``.

    Args:
        user: The viewer; only their own recorded trips are offered.
        trips: The trips on the page, with ``created_by_id``, ``date``,
            ``started_at``, ``notes`` and ``share_token`` loaded.

    Returns:
        ``{trip pk: [plan, …]}``, earliest plan first, for each trip that
        has any; trips with none are absent.

    """
    sources = [
        trip
        for trip in trips
        if trip.created_by_id == user.pk and trip.started_at is not None
    ]
    if not sources:
        return {}
    plans_by_day: dict[datetime.date, list[Trip]] = {}
    plans = (
        Trip.objects.filter(created_by=user, date__in={trip.date for trip in sources})
        .filter(recording_target_filter())
        .only("uuid", "name", "route_name", "date")
        .order_by("start_time", "created_at")
    )
    for plan in plans:
        plans_by_day.setdefault(plan.date, []).append(plan)
    offered = [trip for trip in sources if plans_by_day.get(trip.date)]
    if not offered:
        return {}
    refused = _pks_holding_more(offered)
    return {
        trip.pk: plans_by_day[trip.date] for trip in offered if trip.pk not in refused
    }


def with_from_suunto(trips: "TripQuerySet") -> "TripQuerySet":
    """Annotate each trip with ``from_suunto`` (SNOW-1652).

    Whether a Suunto workout became it, by the ledger
    (``SuuntoImportedWorkout``): the past row's watch mark. An ``Exists``,
    so the list stays one query.

    Args:
        trips: A Trip queryset.

    Returns:
        The queryset, annotated.

    """
    return trips.annotate(
        from_suunto=Exists(SuuntoImportedWorkout.objects.filter(trip_id=OuterRef("pk")))
    )


def attach_recording(user: "User", source: Trip, target: Trip) -> Trip:
    """Add a recorded trip's line to a same-day trip, then delete it (SNOW-1568).

    Add to on the upload's result card. In one transaction: the recording
    is copied onto ``target``; a route saved from ``source`` is re-linked
    to ``target``, BEFORE the delete so ``SET_NULL`` never runs on it, as
    is a Suunto ledger row (SNOW-1652); then ``source`` goes, through
    ``delete_trip_instance``. The terrain walk and
    the lift naming are queued after the commit.

    Args:
        user: The organiser of both.
        source: The recorded trip the upload made.
        target: The trip it joins.

    Returns:
        ``target``, re-read.

    Raises:
        Trip.DoesNotExist: When ``user`` does not organise both.
        RecordingTargetRefused: When ``source`` has no recording, is
            ``target``, was taken by an overlapping Add to, or ``target``
            is on another day or already has one.

    """
    if source.created_by_id != user.pk:
        raise Trip.DoesNotExist(f"User {user.pk} does not organise {source.uuid}.")
    if source.pk == target.pk or source.started_at is None:
        raise RecordingTargetRefused(f"Trip {source.uuid} has no recording to add.")
    _assert_target(user, target, recording_day(source.started_at))
    with transaction.atomic():
        # Locked and re-read: two Add to taps on the same upload, aimed at
        # two trips, must not both copy it. The second finds it gone.
        locked = (
            Trip.objects.select_for_update()
            .filter(pk=source.pk, created_by=user, started_at__isnull=False)
            .first()
        )
        if locked is None:
            raise RecordingTargetRefused(
                f"Trip {source.uuid} was added elsewhere or has no recording."
            )
        if _holds_more_than_its_recording(locked):
            # Add to takes a fresh upload's trip, which holds nothing else.
            # Deleting one with notes, a group, a link or observations would
            # lose them, so it is refused.
            raise RecordingTargetRefused(
                f"Trip {source.uuid} holds more than a recording."
            )
        fields = {field: getattr(locked, field) for field in _RECORDING_FIELDS}
        _write_recording(target, fields)
        if not Route.objects.filter(skied_on_trip=target).exists():
            Route.objects.filter(skied_on_trip=locked).update(skied_on_trip=target)
        # SNOW-1652: the Suunto ledger row follows the recording, before
        # the delete so SET_NULL never runs on it; the target is then the
        # workout's trip, and the "Suunto" mark moves with the track.
        SuuntoImportedWorkout.objects.filter(trip=locked).update(trip=target)
        delete_trip_instance(locked)
    target.refresh_from_db()
    logger.info(
        "Recording added: user=%s source=%s target=%s",
        user.pk,
        source.uuid,
        target.uuid,
    )
    _queue_recording_work(target)
    return target


def attach_pending_recording(
    user: "User", session: "SessionBase", target: Trip
) -> Trip:
    """Write the session's stashed upload onto a same-day trip (SNOW-1568).

    Add to on the trips-limit card: at the cap the upload made no trip, so
    the parsed file waits in the session (``stash_pending_upload``). It is
    written onto ``target`` with the same copy ``attach_recording`` makes,
    and the stash is cleared in the same transaction. The trips count never
    grows.

    Args:
        user: The organiser of ``target``.
        session: The request's session.
        target: The trip the recording joins.

    Returns:
        ``target``, re-read.

    Raises:
        Trip.DoesNotExist: When ``user`` does not organise ``target``.
        RecordingTargetRefused: When ``target`` is on another day or
            already has a recording.
        apps.routes.services.pending_uploads.NoPendingUpload: When the
            session holds no live upload with times.

    """
    upload = pending_upload(session)
    started = upload.parsed.started_at if upload is not None else None
    if upload is None or started is None:
        raise NoPendingUpload("No pending upload with times in this session.")
    parsed = upload.parsed
    finished = parsed.finished_at
    _assert_target(user, target, recording_day(started))
    # Outside the transaction, as an upload's is: no geometry walk holds a lock.
    crossed = resolve_track_regions(strip_time(parsed.points))
    fields: dict[str, Any] = {
        "points": parsed.points,
        "bounds": parsed.bounds,
        "distance_m": parsed.distance_m,
        "ascent_m": parsed.ascent_m,
        "descent_m": parsed.descent_m,
        "point_count": parsed.point_count,
        "source_point_count": parsed.source_point_count,
        "timing": parsed.timing,
        "started_at": started,
        "finished_at": finished,
        "duration": (
            finished - started if started is not None and finished is not None else None
        ),
        "gpx_element": parsed.element.upper(),
        "gpx_creator": parsed.creator,
        "crossed_regions": crossed,
        "slope_samples": None,
    }
    claim_pending_upload_with(session, upload, lambda: _write_recording(target, fields))
    target.refresh_from_db()
    logger.info("Pending recording added: user=%s target=%s", user.pk, target.uuid)
    _queue_recording_work(target)
    return target


# ---------------------------------------------------------------------------
# Update
# ---------------------------------------------------------------------------


def update_trip(
    user: "User",
    uuid: UUID,
    *,
    date: "datetime.date",
    start_time: "datetime.time",
    name: str = "",
    description: str = "",
    latitude: float | None = None,
    longitude: float | None = None,
) -> Trip:
    """Update the plan half of one of the organiser's own trips.

    Only the plan is editable: the day, the time, the label, the note and
    where the group meets. The SNAPSHOT is not, and there is no argument
    that could change it — a trip whose route could be swapped underneath
    the people who joined it is a different trip wearing the same link.

    The meeting point is moved by writing the new coordinates onto the
    trip's OWN ``Location`` rather than by minting a second one. The row
    exists for this trip alone, so there is nothing else to disturb, and
    minting per edit would leave an orphan behind on every correction.

    Args:
        user: The authenticated organiser.
        uuid: The Trip's uuid.
        date: The new date.
        start_time: The new start time.
        name: The new label. Defaults to "".
        description: The new note. Defaults to "".
        latitude: New meeting-point latitude, or None to leave it where
            it is.
        longitude: New meeting-point longitude, on the same terms.

    Returns:
        The updated Trip.

    Raises:
        Trip.DoesNotExist: When no trip with that uuid was organised by
            ``user``.

    """
    trip = Trip.objects.select_related("meeting_point").get(uuid=uuid, created_by=user)
    moved = False

    with transaction.atomic():
        if latitude is not None and longitude is not None:
            location = trip.meeting_point
            # SNOW-845: Location.move_to owns the rule that a value derived
            # from the coordinate (the three word address, SNOW-840, and the
            # height) dies with it. A stale address is worse than none: the
            # trip page renders it as the meeting point while the
            # coordinates in the same element's ``title`` say somewhere
            # else. An unmoved pin touches nothing, so an organiser
            # correcting a start time never spends a billed conversion.
            moved_fields = location.move_to(latitude, longitude)
            moved = bool(moved_fields)
            if moved:
                # ``updated_at`` is auto_now, applied in Python on save()
                # and skipped for any field absent from update_fields.
                location.save(update_fields=[*moved_fields, "updated_at"])

        redated = trip.date != date
        trip.date = date
        trip.start_time = start_time
        trip.name = name[:_NAME_MAX_LENGTH]
        trip.description = description
        update_fields = ["date", "start_time", "name", "description", "updated_at"]
        if redated and trip.share_token:
            # The link's life follows the trip's day (SNOW-1584), so a
            # re-dated trip's link is re-timed with it.
            trip.share_expires_at = share_expiry_for(trip, timezone.now())
            update_fields.append("share_expires_at")
        trip.save(update_fields=update_fields)

    logger.info("Trip updated: user=%s uuid=%s", user.pk, uuid)
    return trip


def rename_trip(user: "User", uuid: UUID, name: str) -> Trip:
    """Rename one of the organiser's own trips (SNOW-1479).

    The Saved tab's Trips list renames a trip in place on its row, as the
    routes and favourites rows do, so the label is the one field written:
    the plan form (``update_trip``) would have to be re-sent whole to
    change it. Blank is allowed and means "use the route's name", which is
    what ``Trip.display_name`` falls back to.

    Args:
        user: The authenticated organiser.
        uuid: The Trip's uuid.
        name: The new label, trimmed and cut to the column's length.

    Returns:
        The renamed Trip.

    Raises:
        Trip.DoesNotExist: When no trip with that uuid was organised by
            ``user``.

    """
    trip = Trip.objects.get(uuid=uuid, created_by=user)
    trip.name = name.strip()[:_NAME_MAX_LENGTH]
    trip.save(update_fields=["name", "updated_at"])
    logger.info("Trip renamed: user=%s uuid=%s", user.pk, uuid)
    return trip


# ---------------------------------------------------------------------------
# Delete
# ---------------------------------------------------------------------------


def delete_trip_instance(trip: Trip) -> None:
    """Delete one trip and sweep the meeting point it minted.

    The one-row delete every path shares: the organiser's ``delete_trip``,
    account erasure's ``delete_trips_for_user`` and the admin's
    ``TripAdmin``. Its ``TripParticipant`` rows cascade with it. The row and
    the sweep share one atomic block, so a failed sweep leaves the trip in
    place rather than deleting it and stranding its coordinate.

    Args:
        trip: The trip to delete.

    """
    with transaction.atomic():
        location = trip.meeting_point
        trip.delete()
        delete_location_if_orphaned(location)


def delete_trip(user: "User", uuid: UUID) -> None:
    """Delete one of the organiser's own trips, meeting point included.

    Organiser-checked: only deletes a row this user created. Deleting a
    trip removes it for EVERYONE — the participant rows cascade — which is
    what the delete confirmation says out loud, naming how many other
    people it affects.

    Args:
        user: The authenticated organiser.
        uuid: The Trip's uuid.

    Raises:
        Trip.DoesNotExist: When no trip with that uuid was organised by
            this user.

    """
    trip = Trip.objects.select_related("meeting_point").get(uuid=uuid, created_by=user)
    delete_trip_instance(trip)
    logger.info("Trip deleted: user=%s uuid=%s", user.pk, uuid)


def delete_trips_for_user(user: "User") -> int:
    """Delete every trip ``user`` organised, minted Locations included.

    The whole-roster counterpart to ``delete_trip``, for account erasure,
    and the exact twin of ``delete_favourites_for_user``.
    ``Trip.created_by`` is ``CASCADE``, so deleting the user removes the
    trip rows in bulk — but a bulk cascade runs no Python, so each trip's
    minted meeting-point ``Location`` would survive account erasure with
    its real coordinates, referenced by nothing. Deleting the rows one at
    a time here, before the user goes, is what puts the orphan sweep back
    on the erasure path.

    Deleting the trip first and asking about its location second is what
    makes the ``ProtectedError`` probe answer honestly.

    Args:
        user: The user whose organised trips are being removed.

    Returns:
        The number of trips deleted.

    """
    deleted = 0
    with transaction.atomic():
        for trip in Trip.objects.filter(created_by=user).select_related(
            "meeting_point"
        ):
            delete_trip_instance(trip)
            deleted += 1
    if deleted:
        logger.info("Trips deleted for user=%s: %s row(s)", user.pk, deleted)
    return deleted
