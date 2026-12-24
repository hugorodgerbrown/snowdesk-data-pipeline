"""
apps/trips/services/pace.py — a trip's pace record, and an account's pace.

SNOW-1650. Two halves:

* ``refresh_trip_pace`` rebuilds one trip's ``pace`` record
  (``track.pace.pace_record``) from its stored recording, read the way
  ``apps.trips.services.review.trip_review`` reads it: the timed points,
  the timing record, the terrain and the current render, cut by
  ``track.day_breakdown``. Every trip-side writer that changes what the
  breakdown reads calls it inline, with no signal
  (``docs/decisions/no-signals-for-side-effects.md``): ``create_tour`` and
  ``replace_trip_line``, and Add to through ``_queue_recording_work``
  (``trips.py``), ``edit_tour`` and ``restore_tour`` (``tours.py``), the
  terrain walk (``slope.py``) and the render rebuild
  (``render_tasks.py``), each after its write.
* ``personal_pace`` reads an account's pace for Settings, row by row, Up
  and Down: the rate the account set by hand when there is one, else the
  rate its recorded days hold once it stands, else the textbook rate. The
  recorded rate is reported either way, for "Use my days · M3.7".

The recorded days are the trips the account organised that carry a
record, grouped by the trip's ``date`` (its wall-clock day), so two trips
on one day count as one day toward both the window and the threshold.
The latest ``track.pace.WINDOW_DAYS`` touring days are read. A few dozen
small JSON rows at most, read on each Settings visit with no cache.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import date
from typing import TYPE_CHECKING, Any

from django.core.exceptions import ObjectDoesNotExist
from django.db import transaction
from django.db.models import Q
from django_tasks import task

from apps.core.command_tasks import BULK_TASK_PRIORITY
from apps.routes.services.track_render import current_render
from apps.trips.models import Trip
from track.day_breakdown import day_breakdown
from track.pace import (
    DEFAULT_MUNTER,
    WINDOW_DAYS,
    estimated_m_per_h,
    is_touring_day,
    merge_records,
    pace_record,
    recorded_rate,
)
from track.timing_summary import timing_summary

if TYPE_CHECKING:
    from apps.accounts.models import Account

logger = logging.getLogger(__name__)

#: Which Account field holds each direction's rate set by hand.
_SET_FIELDS = {"up": "pace_up_munter", "down": "pace_down_munter"}


def trip_pace_record(trip: Trip) -> dict[str, Any] | None:
    """Return the pace record a trip's stored recording holds.

    Args:
        trip: The trip, read for its points, timing, terrain and render.

    Returns:
        The record, or None for a plan or an untimed tour.

    """
    # SNOW-1732: a kept line with gaps is cut stretch by stretch, so no row
    # holds the time a gap stood for.
    summary = timing_summary(trip.points, trip.timing, trip.breaks)
    if summary is None:
        return None
    rows = day_breakdown(
        trip.points,
        current_render(trip),
        samples=trip.slope_samples,
        timing=trip.timing,
        summary=summary,
        breaks=trip.breaks,
    )
    return pace_record(rows)


def refresh_trip_pace(trip: Trip) -> dict[str, Any] | None:
    """Rebuild and store one trip's pace record.

    Writes the one column, and only when it changed, so a refresh after a
    write that moved nothing the breakdown reads costs a read.

    Args:
        trip: The trip, as its writer left it.

    Returns:
        The record stored, or None.

    """
    record = trip_pace_record(trip)
    if record != trip.pace:
        Trip.objects.filter(pk=trip.pk).update(pace=record)
        trip.pace = record
        logger.info(
            "Trip pace refreshed: pk=%s uuid=%s recorded=%s",
            trip.pk,
            trip.uuid,
            record is not None,
        )
    return record


def needs_pace() -> Q:
    """Return the filter for trips with a recording and no pace record yet.

    Returns:
        A ``Q`` on ``Trip``: a recording's start, and a null ``pace``.

    """
    return Q(started_at__isnull=False, pace__isnull=True)


@task(priority=BULK_TASK_PRIORITY)
def backfill_trip_pace_task(trip_pk: int) -> str | None:
    """Background worker: give one recorded trip its pace record.

    ``backfill_trip_pace --commit`` enqueues it once per candidate. It
    re-reads and locks its row through ``needs_pace`` and writes in that
    transaction, so a duplicate enqueue or a trip refreshed since is a
    no-op. Pure computation: no pace is needed between tasks.

    Args:
        trip_pk: The ``Trip``'s primary key.

    Returns:
        ``"recorded"`` or ``"untimed"``, kept on the task result, or None
        when the trip is gone or already has its record.

    """
    # Locked, so an edit landing between the read and the write cannot be
    # overwritten by a record built from the line as it was.
    with transaction.atomic():
        trip = Trip.objects.select_for_update().filter(needs_pace(), pk=trip_pk).first()
        if trip is None:
            logger.info("trip pk=%s needs no pace record; skipping", trip_pk)
            return None
        record = refresh_trip_pace(trip)
    return "recorded" if record is not None else "untimed"


def recorded_days(account: Account) -> list[dict[str, Any]]:
    """Return the account's latest touring days, one merged record per date.

    Args:
        account: The account whose organised trips are read.

    Returns:
        Up to ``WINDOW_DAYS`` merged records, newest date first.

    """
    by_date: dict[date, list[dict[str, Any]]] = defaultdict(list)
    rows = (
        Trip.objects.filter(
            created_by_id=account.user_id, pace__isnull=False, is_example=False
        )
        .order_by("-date")
        .values_list("date", "pace")
    )
    for day, record in rows:
        if record is not None:  # filtered out above; narrows the type
            by_date[day].append(record)
    days = [
        merge_records(records) for _, records in sorted(by_date.items(), reverse=True)
    ]
    return [day for day in days if is_touring_day(day)][:WINDOW_DAYS]


def personal_pace(account: Account) -> dict[str, dict[str, Any]]:
    """Return the account's pace, Up and Down, for Settings.

    Args:
        account: The account.

    Returns:
        ``{"up": row, "down": row}``, each row ``{"munter", "m_per_h",
        "source", "days", "recorded"}``. ``source`` is ``"yours"`` (set by
        hand), ``"days"`` (recorded, once it stands) or ``"default"``.
        ``m_per_h`` is the recorded figure for ``"days"`` and an estimate
        at a typical tour's gradient otherwise. ``recorded`` is the
        recorded rate when it stands, whichever source wins, else None.

    """
    days = recorded_days(account)
    pace: dict[str, dict[str, Any]] = {}
    for direction, field in _SET_FIELDS.items():
        rate = recorded_rate(days, direction)
        recorded = rate if rate["stands"] else None
        set_by_hand = getattr(account, field)
        if set_by_hand is not None:
            munter = float(set_by_hand)
            row = {
                "munter": munter,
                "m_per_h": estimated_m_per_h(munter),
                "source": "yours",
            }
        elif recorded is not None:
            row = {
                "munter": recorded["munter"],
                "m_per_h": recorded["m_per_h"],
                "source": "days",
            }
        else:
            munter = DEFAULT_MUNTER[direction]
            row = {
                "munter": munter,
                "m_per_h": estimated_m_per_h(munter),
                "source": "default",
            }
        pace[direction] = {**row, "days": rate["days"], "recorded": recorded}
    return pace


def own_pace(user: Any) -> dict[str, float] | None:
    """Return the rates a reader's estimates are timed at, or None.

    SNOW-1651. An estimate is the reader's own, so it is shown only for a
    signed-in account whose Up rate is its own, recorded or set by hand,
    and never on the textbook default.

    Args:
        user: ``request.user``, signed in or not.

    Returns:
        ``{"up": munter, "down": munter}``, or None when signed out, with
        no Account, or on the default Up rate.

    """
    if not getattr(user, "is_authenticated", False):
        return None
    try:
        account = user.account
    except ObjectDoesNotExist:  # staff with no Account
        return None
    pace = personal_pace(account)
    if pace["up"]["source"] == "default":
        return None
    return {"up": pace["up"]["munter"], "down": pace["down"]["munter"]}
