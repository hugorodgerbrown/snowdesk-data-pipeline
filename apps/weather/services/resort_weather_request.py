"""
apps/weather/services/resort_weather_request.py — listed resort weather on demand.

SNOW-1628. A listed resort (``Resort.curated`` False) borrows the nearest
fetched forecast (``docs/decisions/a-resort-is-listed-before-it-is-curated.md``).
Hugo, 5 Dec 2026: it should get weather of its own the first time a reader
opens it, and keep it from then on.

``request_resort_weather`` is called inline by the two views a reader opens a
resort through — the resort page and the map's resort sheet — never from a
signal (``docs/decisions/no-signals-for-side-effects.md``). It stamps each of
the resort's own points that nobody has asked for yet with
``Location.weather_requested_at``, which puts it in ``Location.objects.
fetched()`` for good, and enqueues one ``fetch_requested_weather_task`` per
point stamped. The stamp is a conditional ``UPDATE`` on the still-null
column, so two readers opening the resort at once enqueue one fetch.

The task mirrors the estate into ingest (``mirror_reference_locations``), so
the point's ``SourceLocation`` becomes fetched, then fetches that one station
through ``fetch_station_task``'s body — the scheduled path, with its Open-Meteo
breaker, shared slot and ``SourceWeather`` writes — and finally marks today's
stored weather feed stale, so the point's symbol shows on the next request
rather than after the next ``warm_map_feeds``. The scheduled
``fetch_weather`` picks the point up at its next run.

``weather_feed_stale_key`` names that mark; ``apps.map.api.weather_geojson``
looks for it and rebuilds its row (SNOW-1787), so this app never touches the
map's storage.
"""

from __future__ import annotations

import datetime
import functools
import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING

from django.core.cache import cache
from django.db import transaction
from django.utils import timezone
from django_tasks import task

from apps.core.command_tasks import BULK_TASK_PRIORITY, calls_outside
from apps.ingest.public import SourceLocation
from apps.locations.models import Location
from apps.weather.services.reference import mirror_reference_locations
from apps.weather.services.station_tasks import fetch_station_task

if TYPE_CHECKING:
    # Typing only: the weather app reads a resort's two flags and imports
    # nothing else from apps.regions.
    from apps.regions.models import Resort

logger = logging.getLogger(__name__)

# How long the mark lasts: past this the five-minute warm has long since
# built the feed with the new weather in it.
WEATHER_FEED_STALE_TTL_S = 900


def weather_feed_stale_key(day: datetime.date) -> str:
    """Return the cache key that marks a day's stored weather feed stale.

    Args:
        day: The site's local day the feed is for.

    Returns:
        The key, e.g. ``"weather-geojson:stale:2026-12-06"``.

    """
    return f"weather-geojson:stale:{day.isoformat()}"


@task(priority=BULK_TASK_PRIORITY)
def fetch_requested_weather_task(location_pk: int) -> dict[str, int] | None:
    """Background worker: fetch a newly requested point, then refresh the feed.

    Args:
        location_pk: Primary key of the ``Location`` just requested.

    Returns:
        ``fetch_station_task``'s counts, or None when the point is gone, has
        no station, or the Open-Meteo breaker is open.

    Raises:
        OpenMeteoThrottled: Open-Meteo answered 429 or is down; the breaker
            is open (raised by ``fetch_station_task``).

    """
    mirror_reference_locations()
    source_uuid = (
        Location.objects.filter(pk=location_pk)
        .values_list("source_uuid", flat=True)
        .first()
    )
    station_pk = (
        SourceLocation.objects.filter(uuid=source_uuid)
        .values_list("pk", flat=True)
        .first()
        if source_uuid
        else None
    )
    if station_pk is None:
        logger.info("requested weather: location=%s has no station", location_pk)
        return None
    counts = fetch_station_task.call(station_pk)
    cache.set(
        weather_feed_stale_key(timezone.localdate()), True, WEATHER_FEED_STALE_TTL_S
    )
    logger.info(
        "requested weather fetched: location=%s station=%s", location_pk, station_pk
    )
    return counts


calls_outside(fetch_requested_weather_task)


def request_resort_weather(resort: "Resort", points: Iterable[Location | None]) -> int:
    """Request weather of its own for a listed resort's points, once.

    A curated resort already fetches its own and a retired one is on no
    surface, so both are left alone. Each point not yet requested is
    stamped and gets one fetch, enqueued on commit.

    Args:
        resort: The resort a reader has just opened.
        points: The resort's own points — the Base its page shows and its
            pin (``bulletin_panels.resort_own_points``). ``None`` entries and
            repeats are ignored.

    Returns:
        How many points were stamped by this call; 0 when nothing changed.

    """
    if resort.curated or resort.is_retired:
        return 0
    pks = {point.pk for point in points if point is not None}
    stamped = 0
    now = timezone.now()
    for pk in sorted(pks):
        written = Location.objects.filter(
            pk=pk, weather_requested_at__isnull=True
        ).update(weather_requested_at=now, updated_at=now)
        if not written:
            continue
        stamped += 1
        logger.info("weather requested: resort=%s location=%s", resort.slug, pk)
        transaction.on_commit(
            functools.partial(fetch_requested_weather_task.enqueue, pk)
        )
    return stamped
