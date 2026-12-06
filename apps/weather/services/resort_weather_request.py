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

The task resolves the point's height and fetches today's forecast through
``apps.locations.services.prime.prime_location`` — the path a point placed
in the editor takes — then drops today's memo of the map's weather feed, so
the point's symbol shows at once rather than after the memo expires. The
scheduled ``fetch_weather`` picks the point up at its next run.

``weather_feed_cache_key`` names that memo; ``apps.map.api.weather_geojson``
builds its key with it, so the two cannot drift.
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

from apps.locations.models import Location
from apps.locations.services.prime import prime_location

if TYPE_CHECKING:
    # Typing only: the weather app reads a resort's two flags and imports
    # nothing else from apps.regions.
    from apps.regions.models import Resort

logger = logging.getLogger(__name__)

# v4: each feature names the resort it is the pin of (``resort_id``,
# ``resort_name``), and a v3 entry would leave every symbol unnamed.
WEATHER_FEED_CACHE_VERSION = 4


def weather_feed_cache_key(day: datetime.date) -> str:
    """Return the cache key the map's weather feed is memoised under for a day.

    Args:
        day: The site's local day the feed is for.

    Returns:
        The key, e.g. ``"weather-geojson:v4:2026-12-06"``.

    """
    return f"weather-geojson:v{WEATHER_FEED_CACHE_VERSION}:{day.isoformat()}"


@task()
def fetch_requested_weather_task(location_pk: int) -> None:
    """Background worker: fetch a newly requested point, then refresh the feed.

    Args:
        location_pk: Primary key of the ``Location`` just requested.

    """
    prime_location(location_pk)
    cache.delete(weather_feed_cache_key(timezone.localdate()))
    logger.info("requested weather fetched: location=%s", location_pk)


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
