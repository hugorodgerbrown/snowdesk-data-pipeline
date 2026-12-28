"""
apps/routes/services/routes.py — Business logic for creating and deleting Routes.

Provides ``create_route`` (and ``upload_route``, which also says which
track of a multi-track file it took — SNOW-996), ``save_parsed_route``
(the write half of an upload, shared with a route carried over from the
GPX Explorer — SNOW-1542), ``create_drawn_route``
(SNOW-1255), ``save_recording_part`` (SNOW-1743: Edit recording's Save as
line) and ``delete_route`` — the mutating entry points used by
``apps/routes/views.py`` and ``apps/trips/views.py``. Parsing itself lives next door in
``gpx.py``; this module owns the per-user cap and the database write.

The uploaded bytes reach ``create_route``, are handed to ``parse_gpx``, and
go out of scope. Nothing is written to disk at any point — see
``docs/decisions/gpx-uploads-are-parsed-not-stored.md``.

Terrain sampling (SNOW-910) is enqueued here rather than done here, and
the LINE IT SITS ON MATTERS: after the transaction, never inside it. See
``apps.routes.services.slope_segments.enqueue_route_slope_sampling``.

The cap itself is two functions — ``_assert_under_cap`` and
``lock_owner`` — rather than the pair of inline blocks
``create_route`` carried until SNOW-764. There is now a SECOND way a Route
row is written (claiming a share, in ``shares.py``), and a cap enforced by
copy-pasted arithmetic is a cap that eventually differs between the two
paths. Both are private to this package and imported by ``shares.py``: the
lock and the re-check are the whole reason concurrent creators cannot
exceed the cap, and a second writer that skipped them would reopen the
race for both.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from django.conf import settings
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils.formats import date_format
from django.utils.translation import gettext, ngettext

from apps.regions.services.track_regions import resolve_track_regions
from apps.routes.models import Route
from apps.routes.services.drawn import clean_name, draft_route
from apps.routes.services.edits import (
    RouteEditError,
    clean_stretches,
    snapshot,
)
from apps.routes.services.gpx import ParsedRoute, parse_gpx
from apps.routes.services.lift_kinds import enqueue_lift_kinds
from apps.routes.services.slope_segments import enqueue_route_slope_sampling
from apps.routes.services.track_render import (
    Recording,
    lift_ranges_of,
    stamp_render,
)
from track.render import build_track_render
from track.stretches import clean_breaks
from track.terrain_heights import climb_totals
from track.timing import strip_time
from track.trim import TrimError, cut_windows, line_length_m

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from apps.routes.models import RouteQuerySet

logger = logging.getLogger(__name__)

# Must match Route.name / Route.source_filename max_lengths. A GPX may name
# itself anything at all, so both are truncated here rather than left to
# raise a DB DataError on a file we could otherwise import fine.
_NAME_MAX_LENGTH = 100
_FILENAME_MAX_LENGTH = 255


class RouteLimitReached(Exception):
    """Raised when a user has reached ``settings.ROUTES_MAX_PER_USER``."""


def _assert_under_cap(user: "User") -> None:
    """Raise ``RouteLimitReached`` when the user is already at the cap.

    The cheap, unlocked check: it takes no lock and is therefore racy on
    its own, which is fine because it is not the enforcement — it is the
    early exit that keeps expensive work (parsing a multi-megabyte GPX,
    copying a shared route's geometry) from happening for a row that
    cannot be stored. Asking again under ``lock_owner`` is what actually
    enforces the cap.

    Args:
        user: The user about to gain a route.

    Raises:
        RouteLimitReached: When the user already holds
            ``settings.ROUTES_MAX_PER_USER`` routes.

    """
    if Route.objects.for_user(user).count() >= settings.ROUTES_MAX_PER_USER:
        raise RouteLimitReached(
            f"User {user.pk} has reached the "
            f"{settings.ROUTES_MAX_PER_USER}-route limit."
        )


def lock_owner(user: "User") -> None:
    """Lock the user row, so one route at a time is added to it.

    The caller then asks ``_assert_under_cap`` again. Locking first is what
    makes the cap hold under concurrency (SNOW-465's ``create_favourite`` is
    the precedent). A bare ``count()`` takes no lock, so under PostgreSQL
    READ COMMITTED two requests could both read below the cap and both
    insert. ``select_for_update()`` makes the second transaction block until
    the first commits, so its count reflects the first insert. On SQLite
    (tests) ``FOR UPDATE`` is a silent no-op, which is why this is argued
    rather than demonstrated here.

    The lock is taken on the USER row rather than on the routes: the thing
    being serialised is "how many routes does this user have", and there is
    no row to lock for a route that does not exist yet.

    Args:
        user: The user about to gain a route. Call inside ``atomic()``.

    """
    get_user_model().objects.select_for_update().get(pk=user.pk)


def _first_of(routes: "RouteQuerySet | None") -> Route | None:
    """Return the first of ``routes``, read afresh, or None."""
    return routes.first() if routes is not None else None


@dataclass(frozen=True)
class TrackImport:
    """Which track of an uploaded file became the route (SNOW-996).

    Per-upload only — never stored — so the upload's own response can say
    so and a later re-render of the same row cannot.

    Attributes:
        count: How many elements of the chosen type the file held, every
            one counted, usable or not.
        position: The chosen one's 1-based position among them.

    """

    count: int
    position: int

    @property
    def notice(self) -> str:
        """Which track was imported, in words; "" for a file of one.

        ``count`` covers every track in the file, usable or not (Hugo,
        2 Nov 2026), so an empty first track reads "track 2 of 2".
        """
        if self.count <= 1:
            return ""
        # Plural-selected even though N > 1 here: other locales have more forms.
        if self.position == 1:
            return ngettext(
                "Imported the first of %(count)s track",
                "Imported the first of %(count)s tracks",
                self.count,
            ) % {"count": self.count}
        return ngettext(
            "Imported track %(position)s of %(count)s",
            "Imported track %(position)s of %(count)s",
            self.count,
        ) % {"position": self.position, "count": self.count}


def create_route(user: "User", raw: bytes, source_filename: str = "") -> Route:
    """Parse GPX bytes and store the result as a Route for the given user.

    The seeding commands' entry point; the upload view calls
    ``upload_route`` instead, for the ``TrackImport`` it also returns.

    Args:
        user: The authenticated user uploading the route.
        raw: The raw bytes of the uploaded ``.gpx`` file.
        source_filename: The uploaded file's name, kept as a label.
            Defaults to "".

    Returns:
        The newly created Route.

    Raises:
        RouteLimitReached: When the user already holds
            ``settings.ROUTES_MAX_PER_USER`` routes.
        apps.routes.services.gpx.GPXParseError: When the bytes are not a
            GPX file we can import.

    """
    route, _ = upload_route(user, raw, source_filename=source_filename)
    return route


def upload_route(
    user: "User", raw: bytes, source_filename: str = ""
) -> tuple[Route, TrackImport]:
    """Parse GPX bytes, store a Route, and say which track it took.

    The per-user cap is checked once up front — so a file that cannot be
    stored is never parsed — and again inside the transaction after locking
    the user row, which serialises concurrent creators so the cap can't be
    exceeded under a race. This mirrors ``create_favourite`` (SNOW-465); see
    the comment at the re-check for the full rationale.

    Terrain sampling is enqueued once the transaction has committed, so
    the returned route's ``slope_samples`` may still be null when the
    caller reads it — under the DatabaseBackend it certainly is. Callers
    must treat that as "not yet", which is the same null the field's
    help_text describes.

    Args:
        user: The authenticated user uploading the route.
        raw: The raw bytes of the uploaded ``.gpx`` file.
        source_filename: The uploaded file's name, kept as a label.
            Defaults to "".

    Returns:
        The newly created Route, and the ``TrackImport`` naming which of
        the file's tracks it was built from.

    Raises:
        RouteLimitReached: When the user already holds
            ``settings.ROUTES_MAX_PER_USER`` routes.
        apps.routes.services.gpx.GPXParseError: When the bytes are not a
            GPX file we can import.

    """
    _assert_under_cap(user)

    # CPU-bound and potentially slow on a large track — kept outside the
    # transaction so parsing never holds a row lock.
    parsed = parse_gpx(raw)
    route = save_parsed_route(user, parsed, source_filename=source_filename)
    return route, TrackImport(count=parsed.track_count, position=parsed.track_position)


def save_parsed_route(
    user: "User",
    parsed: ParsedRoute,
    source_filename: str = "",
    *,
    source: str = Route.Source.GPX,
    crossed_regions: list[str] | None = None,
    unless: "RouteQuerySet | None" = None,
) -> Route:
    """Store an already-parsed GPX track as a Route for the given user.

    The write half of ``upload_route``, extracted by SNOW-1542 with no
    behaviour change: a route carried over from the GPX Explorer arrives
    parsed (``apps.routes.services.pending_uploads``), and two copies of
    this sequence would be two places for a later change to reach one and
    not the other. Both callers run the cheap unlocked ``_assert_under_cap``
    first, before their expensive step; this function holds the
    enforcement — the locked re-check inside the transaction — and
    everything after it.

    Terrain sampling is enqueued once the transaction has committed, so
    the returned route's ``slope_samples`` may still be null when the
    caller reads it — under the DatabaseBackend it certainly is. Callers
    must treat that as "not yet", which is the same null the field's
    help_text describes.

    Args:
        user: The authenticated user the route belongs to.
        parsed: The parsed file (``parse_gpx``).
        source_filename: The uploaded file's name, kept as a label.
            Defaults to "".
        source: How the route arrived (SNOW-1743): ``GPX`` for a file or a
            copy, ``RECORDING_PART`` for Save as line.
        crossed_regions: The regions the track crosses, when the caller
            has resolved them already (Save as line names the line from
            them); resolved here when None.
        unless: Routes any one of which stands for this one (SNOW-1762), as
            ``write_route_copy`` takes it.

    Returns:
        The newly created Route, or the first of ``unless``.

    Raises:
        RouteLimitReached: When the user already holds
            ``settings.ROUTES_MAX_PER_USER`` routes.

    """
    if existing := _first_of(unless):
        return existing

    # SNOW-945: the regions the track crosses, resolved outside the
    # transaction for the same reason the parse is.
    # SNOW-1732: a copy of a kept line is resolved stretch by stretch.
    crossed = (
        crossed_regions
        if crossed_regions is not None
        else resolve_track_regions(strip_time(parsed.points), parsed.breaks)
    )

    with transaction.atomic():
        lock_owner(user)
        if existing := _first_of(unless):
            return existing
        _assert_under_cap(user)
        route = Route.objects.create(
            user=user,
            source=source,
            name=parsed.name[:_NAME_MAX_LENGTH],
            source_filename=source_filename[:_FILENAME_MAX_LENGTH],
            points=parsed.points,
            # SNOW-1732: a copy of a kept line keeps its gaps.
            breaks=list(parsed.breaks),
            crossed_regions=crossed,
            distance_m=parsed.distance_m,
            ascent_m=parsed.ascent_m,
            descent_m=parsed.descent_m,
            started_at=parsed.started_at,
            finished_at=parsed.finished_at,
            # SNOW-751: the pauses and gaps of a file that is not kept.
            timing=parsed.timing,
            # SNOW-1537: the file's provenance, for the panel's label. The
            # parser names the GPX tag; the model stores it UPPER CASE (SNOW-582).
            gpx_element=parsed.element.upper(),
            gpx_creator=parsed.creator,
            point_count=parsed.point_count,
            source_point_count=parsed.source_point_count,
            bounds=parsed.bounds,
            # SNOW-1309: drawn flat until its terrain is sampled.
            track_render=build_track_render(
                strip_time(parsed.points),
                None,
                ascent_m=parsed.ascent_m,
                descent_m=parsed.descent_m,
                # SNOW-994: the rides, placed on the timed points.
                lifts=lift_ranges_of(parsed.points, parsed.timing, parsed.breaks),
                breaks=parsed.breaks,
            ),
        )

    logger.info(
        "Route created: user=%s uuid=%s points=%d/%d track=%d/%d",
        user.pk,
        route.uuid,
        parsed.point_count,
        parsed.source_point_count,
        parsed.track_position,
        parsed.track_count,
    )

    # SNOW-910: terrain sampling, AFTER the transaction has committed and
    # deliberately not inside it. Under the ImmediateBackend — dev, test
    # AND staging — ``.enqueue()`` runs the worker inline, so enqueuing a
    # line earlier would make one tile-origin round trip per terrain tile
    # the track crosses while still holding the ``select_for_update`` lock
    # on the user row. Every backend looks identical on a green test run;
    # only production would pay for it.
    #
    # The upload's own response does not wait for it either way, which is
    # the other half of the decision: a route is drawn flat until the
    # sampling lands, and a first paint is worth more than a coloured one
    # twenty seconds later.
    enqueue_route_slope_sampling(route)
    # SNOW-994: a route that rode a lift has the map name each ride's kind,
    # after the walk so the render it rebuilds already has its terrain.
    enqueue_lift_kinds(route)
    return route


# The day a recorded Route's part is named for: its start in Swiss
# wall-clock, as a tour's day is (apps.routes.services.edits._TOUR_ZONE).
_PART_ZONE = ZoneInfo("Europe/Zurich")

# What a shortened place ends with.
_ELLIPSIS = "…"


def _part_day(recording: Recording, original: dict[str, Any]) -> datetime.date | None:
    """Return the day a saved part is named for, or None (SNOW-1743).

    A Trip's own ``date``; a Route's original start, read in Swiss
    wall-clock. An untimed upload has no day, also when it was uploaded
    into a planned trip: that trip's date is a plan, not a recorded day.

    Args:
        recording: The Route or Trip the part is cut from.
        original: Its original (or the snapshot standing for it).

    Returns:
        The day, or None.

    """
    started = original.get("started_at")
    if not started:
        return None
    if not isinstance(recording, Route):
        day: datetime.date | None = getattr(recording, "date", None)
        return day
    return datetime.datetime.fromisoformat(started).astimezone(_PART_ZONE).date()


def part_name(label: str, place: str, day: datetime.date | None) -> str:
    """Return a saved part's name, held to the column (SNOW-1743).

    "Descent 6 · Verbier · Wed 18 Feb", or "Descent 6 · Verbier" with no
    day. Too long, the PLACE is shortened, never the legs or the day.

    Args:
        label: The legs, "Descent 6" or "Climb 4 – Descent 6", cleaned.
        place: The place, as ``apps.trips.services.trip_naming.place_name``
            names a recorded trip's.
        day: The recorded day, or None.

    Returns:
        The name, at most ``_NAME_MAX_LENGTH`` characters.

    """

    def joined(at: str) -> str:
        if day is None:
            return gettext("%(legs)s · %(place)s") % {"legs": label, "place": at}
        return gettext("%(legs)s · %(place)s · %(date)s") % {
            "legs": label,
            "place": at,
            "date": date_format(day, "D j M"),
        }

    name = joined(place)
    if len(name) <= _NAME_MAX_LENGTH:
        return name
    room = _NAME_MAX_LENGTH - len(joined("")) - len(_ELLIPSIS)
    if room > 0:
        return joined(place[:room].rstrip() + _ELLIPSIS)
    return name[:_NAME_MAX_LENGTH]


def save_recording_part(
    user: "User",
    recording: Recording,
    stretches: Any,
    label: Any,
    *,
    place_of: Callable[[Sequence[float], Sequence[str]], str],
) -> Route:
    """Save part of a recording as a line of its own (SNOW-1743).

    Edit recording's Save as line: the stretches of the ORIGINAL the
    selected legs cover, in metres along it (``clean_stretches``), cut
    with their ends interpolated (``track.trim.cut_windows``) into one
    untimed Route, a gap (``breaks``) wherever a lift or a hidden leg lay
    between two stretches and wherever the original had one, so no line
    is drawn across ground it never covered
    (docs/decisions/a-kept-line-can-have-gaps.md). An edited recording is
    cut from its original, so the panel's own legs are what is cut.

    Times are stripped and ``ele`` kept; ``started_at``, ``finished_at``
    and ``timing`` stay empty. The figures skip the gaps:
    ``distance_m`` is the cut's length along its stored points, the climb
    summed over them. The recording itself is not written to.

    The row is written by ``save_parsed_route``, the path an upload and
    Save a copy take: the locked cap check, the regions, the render
    stamped before the write, the terrain walk queued after the commit.

    Args:
        user: The recording's owner (or the trip's organiser), whose
            routes gain the line.
        recording: The Route or Trip the legs are cut from; the caller has
            authorised it and checked it ``is_recording``.
        stretches: The request's ``[[from_m, to_m], …]``.
        label: The legs the line covers, "Descent 6" or "Climb 4 –
            Descent 6", as the panel names them.
        place_of: ``apps.trips.services.trip_naming.place_name``, passed in
            because ``apps.routes.services`` may not import ``apps.trips``
            (docs/decisions/a-tour-is-a-closed-trip.md).

    Returns:
        The new Route, ``source`` ``RECORDING_PART``.

    Raises:
        RouteEditError: For stretches that are not a cut of the original,
            or a label that is not text.
        RouteLimitReached: When the user already holds
            ``settings.ROUTES_MAX_PER_USER`` routes.

    """
    _assert_under_cap(user)
    if not isinstance(label, str):
        raise RouteEditError("label is not text")
    legs = clean_name(label) or gettext("Part of a recording")
    original = recording.original or snapshot(recording)
    windows = clean_stretches(stretches, float(original["length_m"]))
    original_points = original["points"]
    try:
        cut = cut_windows(
            original_points,
            windows,
            clean_breaks(original.get("breaks"), len(original_points)),
        )
    except TrimError as exc:
        raise RouteEditError(str(exc)) from exc
    points = strip_time(cut.points)
    breaks = list(cut.breaks)
    ascent_m, descent_m = climb_totals(points, breaks=breaks)
    crossed = resolve_track_regions(points, breaks)
    bounds = [
        min(float(point[0]) for point in points),
        min(float(point[1]) for point in points),
        max(float(point[0]) for point in points),
        max(float(point[1]) for point in points),
    ]
    name = part_name(legs, place_of(bounds, crossed), _part_day(recording, original))
    parsed = ParsedRoute(
        name=name,
        points=points,
        distance_m=line_length_m(points, breaks),
        ascent_m=ascent_m,
        descent_m=descent_m,
        started_at=None,
        finished_at=None,
        point_count=len(points),
        bounds=bounds,
        track_count=1,
        source_point_count=len(points),
        element="",
        breaks=breaks,
    )
    route = save_parsed_route(
        user, parsed, source=Route.Source.RECORDING_PART, crossed_regions=crossed
    )
    logger.info(
        "Recording part saved: user=%s from=%s part=%s stretches=%d",
        user.pk,
        recording.uuid,
        route.uuid,
        len(windows),
    )
    return route


def create_drawn_route(
    user: "User",
    points: list[list[float | None]],
    name: str = "",
    unless: "RouteQuerySet | None" = None,
) -> Route:
    """Store waypoints drawn on the map as a Route for the given user.

    The drawn twin of ``create_route`` (SNOW-1255): the same unlocked early
    exit, the same locked re-check inside the transaction, and the same
    terrain sampling enqueued after the commit — so a drawn route is
    sampled, coloured and leg-split by exactly the path an upload takes.

    Args:
        user: The authenticated user saving the route.
        points: Waypoints already through ``drawn.clean_waypoints``.
        name: The route's name, already through ``drawn.clean_name``;
            "Drawn route" when empty.
        unless: Routes any one of which stands for this one (SNOW-1761), as
            ``write_route_copy`` takes it.

    Returns:
        The newly created Route, or the first of ``unless``.

    Raises:
        RouteLimitReached: When the user already holds
            ``settings.ROUTES_MAX_PER_USER`` routes.

    """
    if existing := _first_of(unless):
        return existing
    _assert_under_cap(user)

    # A drawn route has no file to borrow a name from, and a row with no
    # name reads as a broken one, so an unnamed draft gets a plain label
    # its owner can rename.
    draft = draft_route(points, name=name or gettext("Drawn route"), user=user)
    # SNOW-945: resolved outside the transaction, as create_route does.
    draft.crossed_regions = resolve_track_regions(draft.points)
    with transaction.atomic():
        lock_owner(user)
        if existing := _first_of(unless):
            return existing
        _assert_under_cap(user)
        stamp_render(draft)
        draft.save()

    logger.info(
        "Drawn route created: user=%s uuid=%s points=%d",
        user.pk,
        draft.uuid,
        draft.point_count,
    )

    # After the commit, never inside it — see create_route's own note.
    enqueue_route_slope_sampling(draft)
    return draft


def delete_route(user: "User", uuid: UUID) -> None:
    """Delete the given user's route by uuid.

    Owner-checked: only deletes a row belonging to ``user``.

    Args:
        user: The authenticated user requesting the deletion.
        uuid: The Route's uuid.

    Raises:
        Route.DoesNotExist: When no matching route is owned by this user.

    """
    route = Route.objects.for_user(user).get(uuid=uuid)
    route.delete()
    logger.info("Route deleted: user=%s uuid=%s", user.pk, uuid)
