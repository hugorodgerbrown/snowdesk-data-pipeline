"""
apps/suunto/workout_import.py — Suunto workouts arrive as trips (SNOW-1652).

A reader with Suunto connected and "Bring in my tours" on finds each snow
day their watch records arrive as a trip a minute or so after it syncs.
Two ways in, one task:

* **The webhook.** Suunto POSTs a ``WORKOUT_CREATED`` notification
  (``apps.suunto.views.suunto_webhook``). ``valid_signature`` checks its
  ``X-HMAC-SHA256-Signature``: lower-case hex HMAC-SHA256 of the raw body,
  keyed by ``SUUNTO_NOTIFICATION_SECRET``, compared in constant time.
  ``handle_notification`` finds the connection by the Suunto ``username``
  (one connection per username: ``SuuntoConnection``'s constraint), drops
  the workout when the switch is off, its ``activityId`` is not one of
  ``SUUNTO_WORKOUT_ACTIVITY_IDS``, it started before ``import_since``, or
  the ledger already has it, and enqueues the task. Nothing waits on
  Suunto, so the endpoint answers well inside Suunto's 2 s budget.
* **The daily catch-up** (``import_suunto_workouts``) lists each enabled
  connection's recent workouts (``snow_workouts_to_import``) and enqueues
  the same task for each one the ledger lacks, so a missed webhook costs
  a day at most.

``import_suunto_workout(connection_pk, workout_key)`` re-checks its row
(the switch on, the ``suunto_workout_import`` flag on for the reader, the
workout not yet in the ledger), waits its turn at Suunto
(``wait_for_slot``), downloads the FIT under the shared token rules
(``apps.suunto.services.with_fresh_token``), parses it
(``apps.routes.services.fit.parse_fit``) and calls ``create_tour``: the
path a timed GPX upload takes, so naming, regions, pace, the terrain walk
and the lift naming come with it. The ledger row is claimed in
``create_tour``'s ``after_create``, inside the tour's own transaction, so
the claim and the trip commit or roll back together: a concurrent
duplicate fails on the ledger's unique constraint and leaves no trip, and
a crash leaves no claim, so the catch-up tries again. A tour always
arrives as its own trip; a plan for that day is left as it is.

A FIT with no positioned records (an indoor workout mis-filed as a snow
sport) is claimed with no trip, so it is not fetched again. An outage or a
429 opens the breaker (``back_off``); a refused sign-in deletes the
connection, as a refused send does.

See docs/decisions/suunto-workouts-arrive-by-webhook-with-a-daily-catch-up.md.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import waffle
from django.conf import settings
from django.db import IntegrityError, close_old_connections
from django.utils import timezone
from django_tasks import task, task_backends
from django_tasks.backends.immediate import ImmediateBackend

from apps.core.command_tasks import (
    BULK_TASK_PRIORITY,
    back_off,
    backing_off,
    calls_outside,
    wait_for_slot,
)
from apps.routes.services.fit import FITNoTrackError, FITParseError, parse_fit
from apps.suunto.client import SuuntoAuthExpired, SuuntoClient, SuuntoError
from apps.suunto.models import SuuntoConnection, SuuntoImportedWorkout
from apps.suunto.services import with_fresh_token
from apps.trips.services.trips import TripLimitReached, create_tour

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from apps.routes.services.gpx import ParsedRoute
    from apps.trips.models import Trip

logger = logging.getLogger(__name__)

# The waffle flag that gates the switch and the task.
WORKOUT_IMPORT_FLAG = "suunto_workout_import"

# The header Suunto signs a webhook in.
SIGNATURE_HEADER = "X-HMAC-SHA256-Signature"

# The notification that a new workout is in the reader's Suunto account.
WORKOUT_CREATED = "WORKOUT_CREATED"

# The outside service's name for pacing and the breaker.
SUUNTO = "suunto"

# Seconds between two FIT downloads, across every worker. A day's FIT is
# one request, and a reader syncs a handful of workouts at a time.
SUUNTO_PACE_S = 1.0

# How long an outage or a 429 stops every import.
SUUNTO_BACK_OFF_S = 300.0

# How far back the daily catch-up looks: a missed webhook is found within
# a week, and nothing before ``import_since`` ever is.
CATCH_UP_WINDOW = timedelta(days=7)

# One page of the workout list.
CATCH_UP_PAGE_SIZE = 50

# A workout key, as Suunto issues them; anything else is refused before it
# reaches a URL.
_WORKOUT_KEY = re.compile(r"^[A-Za-z0-9_-]{1,100}$")


@dataclass(frozen=True)
class Workout:
    """The three facts about a Suunto workout the import reads.

    Attributes:
        key: Suunto's ``workoutKey``.
        activity_id: Suunto's ``activityId``, or None when absent.
        started_at: ``startTime`` (epoch milliseconds) as an aware UTC
            datetime, or None when absent.

    """

    key: str
    activity_id: int | None
    started_at: datetime | None


def valid_signature(body: bytes, signature: str) -> bool:
    """Return whether ``signature`` is Suunto's for ``body``.

    Args:
        body: The webhook's raw body.
        signature: The ``X-HMAC-SHA256-Signature`` header, lower-case hex.

    Returns:
        True when it matches; always False while no secret is set.

    """
    secret = settings.SUUNTO_NOTIFICATION_SECRET
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    # Compared as bytes: ``compare_digest`` raises TypeError on a str with
    # non-ASCII characters, and the header is whatever the sender put.
    return hmac.compare_digest(expected.encode(), signature.strip().lower().encode())


def workout_from(payload: Any) -> Workout | None:
    """Read a workout from a notification's or a listing's JSON object.

    Args:
        payload: The ``workout`` object, or one item of the list.

    Returns:
        The workout, or None when it has no usable key.

    """
    if not isinstance(payload, dict):
        return None
    key = payload.get("workoutKey")
    if not isinstance(key, str) or not _WORKOUT_KEY.match(key):
        return None
    activity = payload.get("activityId")
    activity_id = (
        activity
        if isinstance(activity, int) and not isinstance(activity, bool)
        else None
    )
    start = payload.get("startTime")
    started_at = (
        datetime.fromtimestamp(start / 1000, tz=UTC)
        if isinstance(start, int | float) and not isinstance(start, bool)
        else None
    )
    return Workout(key=key, activity_id=activity_id, started_at=started_at)


def is_snow_sport(activity_id: int | None) -> bool:
    """Return whether a workout's sport arrives as a trip.

    Args:
        activity_id: Suunto's ``activityId``.

    Returns:
        True when it is one of ``SUUNTO_WORKOUT_ACTIVITY_IDS``.

    """
    return activity_id is not None and activity_id in set(
        settings.SUUNTO_WORKOUT_ACTIVITY_IDS
    )


def is_wanted(connection: SuuntoConnection, workout: Workout) -> bool:
    """Return whether ``connection`` should bring ``workout`` in.

    The switch is on, the sport is a snow sport, and the workout started
    at or after ``import_since``.

    Args:
        connection: The reader's connection.
        workout: The workout.

    Returns:
        Whether to import it.

    """
    return bool(
        connection.import_enabled
        and connection.import_since is not None
        and is_snow_sport(workout.activity_id)
        and workout.started_at is not None
        and workout.started_at >= connection.import_since
    )


def already_imported(user_id: int, workout_key: str) -> bool:
    """Return whether the ledger already holds ``workout_key`` for the user.

    Args:
        user_id: The reader's pk.
        workout_key: Suunto's key.

    Returns:
        True when the workout has been brought in before.

    """
    return SuuntoImportedWorkout.objects.filter(
        user_id=user_id, workout_key=workout_key
    ).exists()


def handle_notification(payload: Any) -> bool:
    """Enqueue the import a ``WORKOUT_CREATED`` webhook asks for, if wanted.

    Args:
        payload: The webhook's decoded body.

    Returns:
        Whether a task was enqueued.

    """
    if not isinstance(payload, dict) or payload.get("type") != WORKOUT_CREATED:
        return False
    username = payload.get("username")
    workout = workout_from(payload.get("workout"))
    if not isinstance(username, str) or not username or workout is None:
        return False
    connection = SuuntoConnection.objects.filter(username=username).first()
    if connection is None or not is_wanted(connection, workout):
        return False
    if already_imported(connection.user_id, workout.key):
        return False
    queue_import(connection.pk, workout.key)
    logger.info(
        "suunto: workout %s queued for user %s", workout.key, connection.user_id
    )
    return True


def _runs_inline() -> bool:
    """Return whether the default task backend runs a task in the caller.

    Staging (and development) use ``ImmediateBackend``: an ``.enqueue()``
    there is the whole import, run before the webhook can answer.
    """
    return isinstance(task_backends["default"], ImmediateBackend)


def _enqueue_then_close(connection_pk: int, workout_key: str) -> None:
    """Run the import off the request thread, then release its DB connection.

    Args:
        connection_pk: The ``SuuntoConnection`` to import for.
        workout_key: Suunto's key for the workout.

    """
    try:
        import_suunto_workout.enqueue(connection_pk, workout_key)
    except Exception:  # A thread has no caller to raise to; log it.
        logger.exception("suunto: inline import of %s failed", workout_key)
    finally:
        close_old_connections()


def queue_import(connection_pk: int, workout_key: str) -> None:
    """Queue one workout's import without holding up Suunto's webhook.

    With a worker (production) this is a plain ``.enqueue()``. Where the
    task backend runs inline (staging has no worker), the import goes on a
    daemon thread, so the webhook still answers inside Suunto's 2 s
    budget. ``SUUNTO_WEBHOOK_DEFERS_INLINE_TASKS`` turns the thread off,
    which the test suite does so a test sees the enqueue at once.

    Args:
        connection_pk: The ``SuuntoConnection`` to import for.
        workout_key: Suunto's key for the workout.

    """
    if _runs_inline() and settings.SUUNTO_WEBHOOK_DEFERS_INLINE_TASKS:
        threading.Thread(
            target=_enqueue_then_close,
            args=(connection_pk, workout_key),
            name=f"suunto-import-{workout_key}",
            daemon=True,
        ).start()
        return
    import_suunto_workout.enqueue(connection_pk, workout_key)


def flag_on_for(user: "User") -> bool:
    """Return whether ``suunto_workout_import`` covers ``user``.

    The task has no request, so the flag is asked about the reader.

    Args:
        user: The connection's user.

    Returns:
        True when the flag is on for them.

    """
    flag = waffle.get_waffle_flag_model().get(WORKOUT_IMPORT_FLAG)
    if flag.pk is None:
        return False
    return bool(flag.is_active_for_user(user))


def _claim(user: "User", workout_key: str) -> Callable[["Trip"], None]:
    """Return the ``after_create`` that claims the ledger row for a tour.

    Args:
        user: The reader.
        workout_key: Suunto's key.

    Returns:
        A callable taking the saved tour.

    """

    def claim(trip: "Trip") -> None:
        """Write the ledger row linking the workout to ``trip``."""
        SuuntoImportedWorkout.objects.create(
            user=user, workout_key=workout_key, trip=trip
        )

    return claim


def _download(connection: SuuntoConnection, workout_key: str) -> bytes | None:
    """Download the workout's FIT, or answer None when the reader is gone.

    Args:
        connection: The reader's connection.
        workout_key: Suunto's key.

    Returns:
        The FIT bytes, or None when Suunto refused the reader's sign-in
        (the connection has been deleted).

    Raises:
        SuuntoError: Suunto failed; the breaker is open for an outage or a
            429.

    """
    client = SuuntoClient()
    try:
        return with_fresh_token(
            connection,
            lambda access: client.export_fit(access, workout_key),
            client=client,
            what="workout export",
        )
    except SuuntoAuthExpired:
        logger.info(
            "suunto: user %s sign-in refused; workout %s not imported",
            connection.user_id,
            workout_key,
        )
        return None
    except SuuntoError as exc:
        if exc.status_code is None or exc.status_code == 429 or exc.status_code >= 500:
            back_off(SUUNTO, SUUNTO_BACK_OFF_S)
        raise


def _connection_to_import(
    connection_pk: int, workout_key: str
) -> SuuntoConnection | None:
    """Re-check the task's row: return the connection, or None to stop.

    None when the breaker is open, the connection is gone or switched off,
    the flag does not cover its reader, or the workout is already in.

    Args:
        connection_pk: The ``SuuntoConnection``'s pk.
        workout_key: Suunto's key.

    Returns:
        The connection, with its user, or None.

    """
    if backing_off(SUUNTO):
        logger.info("suunto: backing off; workout %s left for later", workout_key)
        return None
    connection = (
        SuuntoConnection.objects.select_related("user")
        .filter(pk=connection_pk, import_enabled=True)
        .first()
    )
    if connection is None or not flag_on_for(connection.user):
        return None
    if already_imported(connection.user_id, workout_key):
        return None
    return connection


def _write_tour(
    connection: SuuntoConnection, workout_key: str, parsed: ParsedRoute
) -> Trip | None:
    """Make the tour and claim the ledger row in one transaction.

    Args:
        connection: The reader's connection.
        workout_key: Suunto's key.
        parsed: The workout's track.

    Returns:
        The tour, or None at the trips cap or when another task claimed
        the workout first (its tour rolled back).

    Raises:
        IntegrityError: A constraint other than the ledger's failed.

    """
    user = connection.user
    try:
        trip = create_tour(
            user,
            parsed,
            f"suunto-{workout_key}.fit",
            after_create=_claim(user, workout_key),
        )
    except TripLimitReached:
        logger.info(
            "suunto: user %s at the trips cap; workout %s not imported",
            user.pk,
            workout_key,
        )
        return None
    except IntegrityError:
        # Only the ledger's unique key means "another task claimed it";
        # any other constraint failing is a defect and must surface. The
        # ledger is queried directly, not through ``already_imported``, so
        # a test standing in for the gate's read does not hide the claim.
        if not SuuntoImportedWorkout.objects.filter(
            user_id=user.pk, workout_key=workout_key
        ).exists():
            raise
        logger.info("suunto: workout %s already claimed", workout_key)
        return None
    connection.last_imported_at = timezone.now()
    connection.save(update_fields=["last_imported_at", "updated_at"])
    return trip


@task(priority=BULK_TASK_PRIORITY)
def import_suunto_workout(
    connection_pk: int, workout_key: str, delay_s: float | None = None
) -> str | None:
    """Background worker: bring one Suunto workout in as a trip.

    Args:
        connection_pk: The ``SuuntoConnection``'s pk.
        workout_key: Suunto's key for the workout.
        delay_s: Seconds between two downloads; ``SUUNTO_PACE_S`` by
            default.

    Returns:
        The new trip's uuid, kept on the task result, or None when nothing
        was imported: the connection gone or switched off, the flag off,
        the workout already in, too old, not a track, or the trips cap.

    Raises:
        SuuntoError: Suunto failed; the workout stays a candidate.

    """
    connection = _connection_to_import(connection_pk, workout_key)
    if connection is None:
        return None
    wait_for_slot(SUUNTO, SUUNTO_PACE_S if delay_s is None else delay_s)
    raw = _download(connection, workout_key)
    if raw is None:
        return None
    try:
        parsed = parse_fit(raw)
    except FITNoTrackError as exc:
        # Not a track (an indoor session, no GPS): claimed with no trip so
        # neither the webhook nor the catch-up fetches it again.
        logger.warning("suunto: workout %s is not a track: %s", workout_key, exc)
        SuuntoImportedWorkout.objects.get_or_create(
            user=connection.user, workout_key=workout_key
        )
        return None
    except FITParseError as exc:
        # Unreadable (truncated, bad CRC): left unclaimed, so the daily
        # catch-up fetches it again while it is in its window.
        logger.warning("suunto: workout %s FIT unreadable: %s", workout_key, exc)
        return None
    since = connection.import_since
    if (
        since is not None
        and parsed.started_at is not None
        and parsed.started_at < since
    ):
        return None
    trip = _write_tour(connection, workout_key, parsed)
    if trip is None:
        return None
    logger.info("suunto: workout %s became trip %s", workout_key, trip.uuid)
    return str(trip.uuid)


# The task downloads from Suunto, so enqueue_each refuses it unpaced.
calls_outside(import_suunto_workout)


def catch_up_since(connection: SuuntoConnection, now: datetime) -> datetime:
    """Return where the catch-up's window starts for ``connection``.

    The later of ``import_since`` and a week ago.

    Args:
        connection: The reader's connection.
        now: The run's clock.

    Returns:
        The window's start.

    """
    week_ago = now - CATCH_UP_WINDOW
    since = connection.import_since
    return max(since, week_ago) if since is not None else week_ago


def snow_workouts_to_import(
    connection: SuuntoConnection,
    access_token: str,
    client: SuuntoClient,
    now: datetime,
) -> Iterator[Workout]:
    """Yield the connection's recent snow workouts the ledger lacks.

    Pages through ``list_workouts`` by ``offset`` until a page comes back
    shorter than the page size.

    Args:
        connection: The reader's connection.
        access_token: A working access token.
        client: The Suunto client.
        now: The run's clock; the window ends here.

    Yields:
        Each workout to enqueue.

    Raises:
        SuuntoError: A page failed, or carried an error.

    """
    since = catch_up_since(connection, now)
    offset = 0
    while True:
        page = client.list_workouts(
            access_token, since, now, limit=CATCH_UP_PAGE_SIZE, offset=offset
        )
        for item in page:
            workout = workout_from(item)
            if workout is None or not is_wanted(connection, workout):
                continue
            if already_imported(connection.user_id, workout.key):
                continue
            yield workout
        if len(page) < CATCH_UP_PAGE_SIZE:
            return
        offset += CATCH_UP_PAGE_SIZE
