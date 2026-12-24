"""
apps/trips/services/track_shares.py — a trip's track on the Explorer (SNOW-1572).

Share track hands out ``/t/<token>/`` on the GPX Explorer: the trip's
recorded line and its times, with its name, date and "Shared by", and none
of the trip's notes, description, observations, people or meeting point.
The link is a ``TrackShare`` row of its own, apart from the trip's own link
(``Trip.share_token``, ``shares.py``), and a row with ``revoked_at`` set
says it is no longer shared. See
``docs/decisions/a-track-share-is-its-own-revocable-row.md``. SNOW-1584
removed Stop sharing the track, and with it ``revoke_track_share``;
SNOW-1596 brings both back, the control now in the trip page's Shared
trip band (``_trip_share_band.html``).

Entry points:

* ``mint_track_share`` and ``revoke_track_share`` — the organiser's Share
  track and the band's Stop sharing. Organiser-scoped by the lookup, so a
  uuid that is not theirs raises ``Trip.DoesNotExist`` (a 404, never a
  403), and both refuse a trip with no recorded track.
* ``live_share_for`` — the trip's live share, or None, for the band's
  Shared track row.
* ``shared_by_name`` — the page's "Shared by": the display name, or "".
* ``untimed_track`` — the line as Save to Snowdesk hands it over: a parsed
  track with its times stripped, named after the trip.

**A recorded track** is a trip with ``started_at`` set: SNOW-1568's test
for a recorded line. ``closed_at`` is not read; SNOW-1569 replaced it.

Token minting follows ``apps.trips.services.shares.mint_trip_share``:
``secrets.token_urlsafe(8)`` behind the same collision-retry loop and the
same ceiling.
"""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING
from uuid import UUID

from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.routes.services.gpx import ParsedRoute
from apps.routes.services.track_render import copied_timing
from apps.trips.models import TrackShare, Trip
from apps.trips.services.shares import TripShareTokenCollision
from track.timing import strip_time

if TYPE_CHECKING:
    from django.contrib.auth.models import User

logger = logging.getLogger(__name__)

# How many times a token collision is retried before giving up. Mirrors
# ``apps.trips.services.shares._TOKEN_MAX_RETRIES``: with ~66 bits of
# entropy a collision is already implausible, so this is a runaway guard.
_TOKEN_MAX_RETRIES = 5


class TrackShareRefused(Exception):
    """Raised when a trip has no recorded track to share."""


def _recorded_trip(user: "User", uuid: UUID) -> Trip:
    """Return one of the organiser's own trips, refusing one never recorded.

    Args:
        user: The authenticated organiser.
        uuid: The trip's uuid.

    Returns:
        The trip.

    Raises:
        Trip.DoesNotExist: When no trip with that uuid was organised by
            ``user``.
        TrackShareRefused: When the trip has no recorded track.

    """
    trip = Trip.objects.get(uuid=uuid, created_by=user)
    if trip.started_at is None:
        raise TrackShareRefused(f"Trip {trip.uuid} has no recorded track.")
    return trip


def live_share_for(trip: Trip) -> TrackShare | None:
    """Return the trip's live track share, or None.

    Args:
        trip: The trip.

    Returns:
        The one unrevoked share, or None.

    """
    return TrackShare.objects.live().filter(trip=trip).first()


def mint_track_share(user: "User", uuid: UUID) -> TrackShare:
    """Share one of the organiser's recorded trips' track, once.

    Idempotent while a share is live: the live row is answered, so pressing
    Share track again hands out the same link. After a revoke
    (``revoke_track_share``) a new row with a new token is written, so the
    revoked link stays dead.

    Two overlapping mints both find no live row and both insert; the
    partial unique constraint refuses the second, which then answers the
    first's row. A token collision is the other IntegrityError the insert
    can raise, and is retried.

    Args:
        user: The authenticated organiser.
        uuid: The trip's uuid.

    Returns:
        The live share.

    Raises:
        Trip.DoesNotExist: When no trip with that uuid was organised by
            ``user``.
        TrackShareRefused: When the trip has no recorded track.
        TripShareTokenCollision: When every unique-token attempt collided.

    """
    trip = _recorded_trip(user, uuid)
    for attempt in range(_TOKEN_MAX_RETRIES):
        existing = live_share_for(trip)
        if existing is not None:
            return existing
        try:
            # A savepoint, so the refused insert leaves a caller's own
            # transaction usable.
            with transaction.atomic():
                share = TrackShare.objects.create(
                    trip=trip, created_by=user, token=secrets.token_urlsafe(8)
                )
        except IntegrityError:
            logger.warning("track_share: insert refused, retrying")
            if attempt == _TOKEN_MAX_RETRIES - 1:
                logger.error(
                    "track_share: insert refused after %d retries",
                    _TOKEN_MAX_RETRIES,
                )
            continue
        logger.info(
            "Track share minted: user=%s trip=%s token=%s",
            user.pk,
            trip.uuid,
            share.token,
        )
        return share

    raise TripShareTokenCollision(
        f"Could not mint a unique track-share token in {_TOKEN_MAX_RETRIES} attempts."
    )


def revoke_track_share(user: "User", uuid: UUID) -> Trip:
    """Turn off the trip's track link, leaving the trip's own link alone.

    The Shared track row's Stop sharing (SNOW-1596). Stamps ``revoked_at``
    and keeps the row, so the old link answers "no longer shared" (a 410)
    rather than not found. Idempotent: a trip with no live track share is
    not an error.

    Args:
        user: The authenticated organiser.
        uuid: The trip's uuid.

    Returns:
        The trip.

    Raises:
        Trip.DoesNotExist: When no trip with that uuid was organised by
            ``user``.
        TrackShareRefused: When the trip has no recorded track.

    """
    trip = _recorded_trip(user, uuid)
    now = timezone.now()
    revoked = (
        TrackShare.objects.live()
        .filter(trip=trip)
        .update(revoked_at=now, updated_at=now)
    )
    logger.info(
        "Track share revoked: user=%s trip=%s rows=%d", user.pk, trip.uuid, revoked
    )
    return trip


def shared_by_name(user: "User") -> str:
    """Return the "Shared by" name on a track's page, or "".

    The account's ``display_name`` when it is set, and nothing otherwise
    (Hugo, 28 Nov 2026). Never ``display_label_for``'s fallback, which is
    the part of the email before the @: the page is public, and a stranger
    holding the link should not learn how the sharer signs in.

    Args:
        user: The organiser who shared the track.

    Returns:
        The display name, stripped, or "" when there is none or the user
        has no ``Account``.

    """
    # Imported here rather than at module scope: ``apps.accounts`` reaches
    # into ``apps.trips`` for account erasure, as
    # ``apps.trips.services.participants.display_label_for`` explains.
    from apps.accounts.models import Account  # noqa: PLC0415

    try:
        account = user.account
    except Account.DoesNotExist:
        return ""
    return (account.display_name or "").strip()


def untimed_track(trip: Trip) -> ParsedRoute:
    """Return the trip's line as Save to Snowdesk hands it over.

    The shape ``parse_gpx`` returns, so the Explorer's hand-off
    (``apps.routes.services.pending_uploads.stash_pending_upload``) carries
    it to Snowdesk's map like a dropped file. The times are stripped, and
    ``started_at``, ``finished_at`` and ``timing`` left empty, so the Save
    there writes an ordinary route ("Route · Uploaded"), not a trip, with
    no times and no link back to the trip or its sharer. It is named after
    the trip. SNOW-1736: ``timing`` holds the day's lift rides alone, in
    metres along the line (``copied_timing``), so the saved route leaves
    them out of its climb, even once its terrain heights are stored.
    SNOW-1732: a kept line's ``breaks`` travel with it, so the saved route
    has the same gaps.

    Args:
        trip: The shared trip.

    Returns:
        The untimed parsed track.

    """
    return ParsedRoute(
        name=trip.display_name,
        points=strip_time(trip.points),
        distance_m=trip.distance_m,
        ascent_m=trip.ascent_m,
        descent_m=trip.descent_m,
        started_at=None,
        finished_at=None,
        point_count=trip.point_count,
        bounds=list(trip.bounds),
        track_count=1,
        source_point_count=trip.source_point_count or trip.point_count,
        timing=copied_timing(trip.points, trip.timing, trip.breaks),
        # SNOW-1732: a kept line's gaps travel with it.
        breaks=list(trip.breaks or []),
    )
