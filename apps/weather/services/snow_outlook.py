"""
apps/weather/services/snow_outlook.py — the next 48 hours of snow, by fetch.

SNOW-1575.

The powder alert sends only once two forecast updates in a row agree, but
``Weather`` is refined in place, so each fetch overwrites the last. This
module keeps the small history the comparison needs:

  outlook_from_rows(rows, fetched_at)
      Pure. The total and the onset of the 48 hours from ``fetched_at``,
      read from the hourly series of the rows given (today, +1 and +2).

  record_outlook(location, fetched_at)
      Write one ``SnowOutlook`` for the location from its stored rows, and
      delete its outlooks older than ``OUTLOOK_RETENTION``.

The rules
---------
  Window   The hours whose timestamp is in ``[fetched_at, fetched_at + 48 h)``,
           whichever day row holds them. Hours before the fetch and past
           48 hours are left out.
  Total    Their ``snowfall`` summed, a null hour counted as none. Every hour
           in the window null, or none in it at all: ``None``.
  Onset    The first hour in the window with at least ``ONSET_MIN_CM``, or
           ``None``.

Called only from ``fetch_station_task``, after the station's rows are
applied, inside its transaction: the live fetch is the one write path. The
data feed's pull writes no outlooks, so an instance fed by it never sends
a powder alert.
"""

from __future__ import annotations

import datetime
import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol
from zoneinfo import ZoneInfo

from apps.locations.models import Location
from apps.weather.models import SnowOutlook, Weather

logger = logging.getLogger(__name__)

# The window an outlook sums.
OUTLOOK_WINDOW = datetime.timedelta(hours=48)

# The least snowfall in one hour, in cm, that counts as the snow starting.
ONSET_MIN_CM: float = 0.5

# How long a location's outlooks are kept: long enough to hold the two the
# alert compares, at a fetch every six hours, with a day to spare.
OUTLOOK_RETENTION = datetime.timedelta(hours=72)

# The time zone an hourly entry without an offset is read in, and the one
# the day rows are dated in (snow_strip.LOCAL_TZ's reason).
LOCAL_TZ = ZoneInfo("Europe/Zurich")


class HourlyRows(Protocol):
    """What the outlook reads off a ``Weather`` row."""

    hourly: Any


@dataclass(frozen=True)
class Outlook:
    """The 48 hours from one fetch: the total and when the snow starts."""

    total_48h_cm: float | None
    onset_at: datetime.datetime | None


def _hour(entry: Any) -> tuple[datetime.datetime, float | None] | None:
    """Return an hourly entry's time and snowfall, or None when unreadable."""
    if not isinstance(entry, Mapping):
        return None
    try:
        at = datetime.datetime.fromisoformat(str(entry.get("time", "")))
    except ValueError:
        return None
    if at.tzinfo is None:
        at = at.replace(tzinfo=LOCAL_TZ)
    snowfall = entry.get("snowfall")
    return at, float(snowfall) if isinstance(snowfall, int | float) else None


def outlook_from_rows(
    rows: Iterable[HourlyRows], fetched_at: datetime.datetime
) -> Outlook:
    """
    Return the snow in the 48 hours from ``fetched_at``.

    Args:
        rows: The day rows whose hourly series cover the window.
        fetched_at: The fetch instant (aware).

    Returns:
        The total (None when no hour in the window has a figure) and the
        first hour with at least ``ONSET_MIN_CM`` (None for none).

    """
    end = fetched_at + OUTLOOK_WINDOW
    hours: list[tuple[datetime.datetime, float | None]] = []
    for row in rows:
        series = row.hourly if isinstance(row.hourly, Sequence) else ()
        for entry in series:
            hour = _hour(entry)
            if hour is not None and fetched_at <= hour[0] < end:
                hours.append(hour)
    hours.sort(key=lambda h: h[0])
    figures = [cm for _, cm in hours if cm is not None]
    total = sum(figures) if figures else None
    onset = next(
        (at for at, cm in hours if cm is not None and cm >= ONSET_MIN_CM), None
    )
    return Outlook(total_48h_cm=total, onset_at=onset)


def record_outlook(location: Location, fetched_at: datetime.datetime) -> SnowOutlook:
    """
    Write the location's outlook for one fetch, and prune its old ones.

    Reads the location's rows for the local days the window touches (the
    fetch's day and the two after it), so the call belongs after the
    fetch's rows are applied.

    Args:
        location: The forecast point just fetched.
        fetched_at: The fetch instant (aware).

    Returns:
        The outlook written.

    """
    first = fetched_at.astimezone(LOCAL_TZ).date()
    rows = Weather.objects.filter(
        location=location,
        observed_on__gte=first,
        observed_on__lte=first + datetime.timedelta(days=2),
    ).only("observed_on", "hourly")
    outlook = outlook_from_rows(rows, fetched_at)
    written = SnowOutlook.objects.create(
        location=location,
        fetched_at=fetched_at,
        total_48h_cm=outlook.total_48h_cm,
        onset_at=outlook.onset_at,
    )
    pruned, _ = SnowOutlook.objects.filter(
        location=location, fetched_at__lt=fetched_at - OUTLOOK_RETENTION
    ).delete()
    logger.debug(
        "record_outlook: location=%s total=%s onset=%s pruned=%s",
        location.pk,
        outlook.total_48h_cm,
        outlook.onset_at,
        pruned,
    )
    return written
