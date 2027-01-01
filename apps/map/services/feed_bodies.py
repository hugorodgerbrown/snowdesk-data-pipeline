"""
apps/map/services/feed_bodies.py — map feeds built ahead and served as stored.

SNOW-1787. Five of the map's feeds change only when new data arrives:
ratings, sub-levels, bulletin outlines, problem terrain and weather. Each
variant of one (a day or the whole season, a country or all of them) is a
``FeedBody`` row holding the gzipped JSON, so a request copies bytes out of
one row instead of building the answer
(``docs/decisions/map-feeds-are-stored-encoded.md``).

  MapFeed
      One feed: its builder, the variants the map page asks for, and the
      fingerprint of the tables its builder reads. Declared beside the
      builder, in ``apps/map/api.py`` and ``apps/map/problem_terrain.py``.

  stored_body(feed, day, country)
      What a view sends: the stored row, or one built and stored now.

  warm(feeds, ...)
      What ``warm_map_feeds`` runs: build every variant that is missing or
      out of date, over every day of the map's date track.

A row is out of date when its ``source_version`` differs from the feed's
version now: ``MapFeed.version`` plus the row count and newest
``updated_at`` of each source table (``tables``). The version is always
read before the answer is built, so a write during a build shows as a
difference at the next check. A day no scheduled ingest can still change
becomes ``settled`` and is not compared again, unless one of its ratings is
written (every bulletin write and render-model rebuild writes them), the
feed's own version moves or an operator asks (``--from``).
"""

from __future__ import annotations

import datetime
import hashlib
import logging
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from django.db import DatabaseError
from django.db.models import Count, Max, QuerySet
from django.utils import timezone

from apps.bulletins.models import Bulletin, RegionDayRating
from apps.bulletins.services.settled import earliest_mutable_date
from apps.core.json_body import encode, etag_for
from apps.map.models import FeedBody

logger = logging.getLogger(__name__)

# A variant of a feed: its day (None for the season) and its country.
Variant = tuple[datetime.date | None, str]

# A view compares a row with its source tables itself once this long has
# passed since the last comparison: the scheduled job has stopped.
CHECK_AFTER = datetime.timedelta(minutes=15)

# No day settles while bulletins were written this recently: a fetch may be
# part-way through the days it is catching up on.
INGEST_QUIET = datetime.timedelta(minutes=15)

# One answer is built at a time in a process: the largest take tens of
# megabytes each, and the web service has four threads in 512 (SNOW-1790).
_BUILD_LOCK = threading.Lock()

# The states a variant ends a warm in, in the order they are reported.
UNCHANGED = "unchanged"
SETTLED = "settled"
TO_BUILD = "to_build"
BUILT = "built"
FAILED = "failed"
TO_DELETE = "to_delete"
DELETED = "deleted"
STATES = (UNCHANGED, SETTLED, TO_BUILD, BUILT, FAILED, TO_DELETE, DELETED)


def tables(*querysets: QuerySet[Any]) -> str:
    """Return a fingerprint of some tables: row count and newest change.

    The count catches a deleted row, which moves no ``updated_at``.

    Args:
        querysets: The rows a builder reads, one queryset per table.

    Returns:
        ``"<count>:<newest updated_at>"`` per queryset, joined by ``|``.

    """
    parts = []
    for queryset in querysets:
        found = queryset.aggregate(count=Count("pk"), newest=Max("updated_at"))
        parts.append(f"{found['count']}:{found['newest']}")
    return "|".join(parts)


def required_day(day: datetime.date | None) -> datetime.date:
    """Return the day of a feed that answers one day at a time.

    Args:
        day: The variant's day.

    Returns:
        The day.

    Raises:
        ValueError: ``day`` is None: the feed has no season answer.

    """
    if day is None:
        raise ValueError("this feed has no answer for the whole season")
    return day


@dataclass(frozen=True)
class MapFeed:
    """One feed the map reads from storage.

    Attributes:
        name: The feed.
        version: Bumped when the answer's shape changes, so every stored
            row, settled ones included, is built again after the deploy.
        build: ``(day, country)`` to the answer and its freshness time.
        fingerprint: ``(day, country)`` to a string that changes when a
            row the builder reads does; see ``tables``.
        is_empty: Whether an answer holds nothing.
        season_countries: The countries whose whole season is warmed.
        day_countries: The countries warmed for each day of the track.
        upcoming_only: Warm today and tomorrow, drop past days and settle
            nothing: the feed is only ever asked for today.
        rebuild_after: Build again once a row is this old, whatever its
            version; it bounds what the fingerprint cannot see.
        release: What else, beside ``version``, outdates every row at once:
            a setting or a constant the builder reads. Settled rows are
            compared with it too, so it must read no table.

    """

    name: FeedBody.Feed
    version: int
    build: Callable[
        [datetime.date | None, str],
        tuple[dict[str, Any], datetime.datetime | None],
    ]
    fingerprint: Callable[[datetime.date | None, str], str]
    is_empty: Callable[[dict[str, Any]], bool]
    season_countries: tuple[str, ...] = ()
    day_countries: tuple[str, ...] = ()
    upcoming_only: bool = False
    rebuild_after: datetime.timedelta | None = None
    release: Callable[[], str] = lambda: ""

    @property
    def version_prefix(self) -> str:
        """Return what a current row's ``source_version`` starts with."""
        return f"v{self.version}{self.release()}:"

    def source_version(self, day: datetime.date | None, country: str) -> str:
        """Return the version a row built now for this variant would carry.

        Args:
            day: The day, or None for the season.
            country: Upper-case ISO-2 code, or ``""``.

        Returns:
            The feed's version and a digest of its fingerprint.

        """
        digest = hashlib.sha256(self.fingerprint(day, country).encode()).hexdigest()
        return f"{self.version_prefix}{digest[:32]}"


def _build(
    feed: MapFeed, day: datetime.date | None, country: str
) -> tuple[FeedBody, bool]:
    """Build one variant, without storing it.

    Args:
        feed: The feed.
        day: The day, or None for the season.
        country: Upper-case ISO-2 code, or ``""``.

    Returns:
        An unsaved row, and whether its answer holds nothing.

    """
    version = feed.source_version(day, country)
    payload, generated_at = feed.build(day, country)
    # The ETag follows the content, so a rebuild that changes nothing still
    # answers a browser's copy with a 304.
    body = encode("", payload).gzipped
    now = timezone.now()
    row = FeedBody(
        feed=feed.name,
        day=day,
        country=country,
        body=body,
        etag=etag_for(hashlib.sha256(body).hexdigest()),
        generated_at=generated_at,
        source_version=version,
        built_at=now,
        checked_at=now,
    )
    return row, feed.is_empty(payload)


def _store(built: FeedBody) -> FeedBody:
    """Store a built answer over the variant's row, or as its first.

    Args:
        built: An unsaved row from ``_build``.

    Returns:
        The stored row, unsettled.

    """
    fields = (
        "body",
        "etag",
        "generated_at",
        "source_version",
        "built_at",
        "checked_at",
        "settled",
    )
    row, _ = FeedBody.objects.update_or_create(
        feed=built.feed,
        day=built.day,
        country=built.country,
        defaults={name: getattr(built, name) for name in fields},
    )
    return row


def _is_current(feed: MapFeed, row: FeedBody) -> bool:
    """Return whether a row may be served without reading its source tables.

    Args:
        feed: The row's feed.
        row: The stored row.

    Returns:
        False when the feed's version has moved or the row is too old.

    """
    if not row.source_version.startswith(feed.version_prefix):
        return False
    return (
        feed.rebuild_after is None or timezone.now() - row.built_at < feed.rebuild_after
    )


def _matches_sources(feed: MapFeed, row: FeedBody) -> bool:
    """Return whether a row still equals what its source tables would give.

    Args:
        feed: The row's feed.
        row: The stored row.

    Returns:
        True when the row is current and its version is unchanged.

    """
    return _is_current(feed, row) and row.source_version == feed.source_version(
        row.day, row.country
    )


def _needs_build(feed: MapFeed, row: FeedBody, *, stale: bool, compare: bool) -> bool:
    """Return whether a view must build a stored variant again.

    Marks the row checked when it was compared with its source tables and
    still equals them.

    Args:
        feed: The row's feed.
        row: The stored row.
        stale: The caller knows the row is out of date.
        compare: Compare an unsettled row however recently it was checked.

    Returns:
        True when the row is out of date.

    """
    if stale or not _is_current(feed, row):
        return True
    recent = timezone.now() - row.checked_at < CHECK_AFTER
    if row.settled or (recent and not compare):
        return False
    if not _matches_sources(feed, row):
        return True
    FeedBody.objects.filter(pk=row.pk).update(checked_at=timezone.now())
    return False


def stored_body(
    feed: MapFeed,
    day: datetime.date | None,
    country: str = "",
    *,
    stale: bool = False,
    compare: bool = False,
) -> FeedBody:
    """Return the answer a view sends for one variant.

    One query when the row is stored and recent. Otherwise the answer is
    built now and stored. An empty answer for a variant not stored yet is
    sent without being kept: ``?d=`` takes any date, and a row for each one
    somebody types would grow the table without end.

    A row that cannot be brought up to date is sent as it is: an older answer
    is better than none. So is a built one that cannot be stored.

    Args:
        feed: The feed.
        day: The day, or None for the season.
        country: Upper-case ISO-2 code, or ``""`` for every country.
        stale: The caller knows the row is out of date.
        compare: The caller is about to let browsers keep the answer for
            days, so an unsettled row is compared with its source tables
            however recently it was checked.

    Returns:
        The row to serve.

    """
    row = FeedBody.objects.for_variant(feed.name, day, country).first()
    try:
        if row and not _needs_build(feed, row, stale=stale, compare=compare):
            return row
        waited = not _BUILD_LOCK.acquire(blocking=False)
        if waited:
            _BUILD_LOCK.acquire()
        try:
            if waited:
                # The request it waited for may have built this very answer. A
                # stale one is built again all the same: that build may have
                # been another feed's, or have begun before the change.
                row = FeedBody.objects.for_variant(feed.name, day, country).first()
                if row and not _needs_build(feed, row, stale=stale, compare=compare):
                    return row
            return _build_and_store(feed, day, country, row)
        finally:
            _BUILD_LOCK.release()
    except Exception:
        if row is None:
            raise
        logger.exception("Stored map feed %s served as it was", row)
        return row


def _build_and_store(
    feed: MapFeed, day: datetime.date | None, country: str, row: FeedBody | None
) -> FeedBody:
    """Build one variant and keep it, unless it is empty and was never kept.

    Args:
        feed: The feed.
        day: The day, or None for the season.
        country: Upper-case ISO-2 code, or ``""``.
        row: The variant's stored row, or None.

    Returns:
        The stored row, or the built one when it was not stored.

    """
    built, empty = _build(feed, day, country)
    if row is None and empty:
        return built
    try:
        return _store(built)
    except DatabaseError:
        logger.exception("Stored map feed %s could not be stored", built)
        return built


def ingest_is_quiet() -> bool:
    """Return whether no bulletin was written in the last ``INGEST_QUIET``."""
    since = timezone.now() - INGEST_QUIET
    return not Bulletin.objects.filter(updated_at__gt=since).exists()


def track_days(today: datetime.date) -> list[datetime.date]:
    """Return every day on the map's date track, newest first.

    The first rated day of the latest bulletin run to the later of its last
    rated day and today (``apps.map.views._base_map_context``).

    Args:
        today: The site's local day.

    Returns:
        The days; today alone when nothing is rated.

    """
    first, last = RegionDayRating.objects.latest_run() or (today, today)
    last = max(last, today)
    return [
        last - datetime.timedelta(days=back) for back in range((last - first).days + 1)
    ]


def _wanted(
    feed: MapFeed, days: list[datetime.date], today: datetime.date
) -> Iterator[Variant]:
    """Yield the variants of a feed the map page asks for, season first.

    Args:
        feed: The feed.
        days: The days on the map's date track, newest first.
        today: The site's local day.

    Yields:
        ``(day, country)`` pairs.

    """
    for country in feed.season_countries:
        yield None, country
    if feed.upcoming_only:
        days = [today, today + datetime.timedelta(days=1)]
    for day in days:
        for country in feed.day_countries:
            yield day, country


def _last_rated() -> dict[datetime.date, datetime.datetime]:
    """Return when each day's ratings were last written.

    Every bulletin write and every render-model rebuild writes the ratings of
    the days it governs, so this one query finds the settled days that
    changed after all.

    Returns:
        The newest ``updated_at`` by day.

    """
    return dict(
        RegionDayRating.objects.order_by()
        .values_list("date")
        .annotate(newest=Max("updated_at"))
    )


def _stays_settled(
    row: FeedBody,
    rated: dict[datetime.date, datetime.datetime],
    recheck_from: datetime.date | None,
) -> bool:
    """Return whether a settled row can be left uncompared.

    Args:
        row: The stored row.
        rated: When each day's ratings were last written.
        recheck_from: Compare settled days from this one on.

    Returns:
        False for an unsettled row, one the operator asked about, and one
        whose day's ratings were written since it was last checked. The
        ``INGEST_QUIET`` margin covers a write that was still uncommitted
        when the row was checked.

    """
    if not row.settled or row.day is None:
        return False
    if recheck_from is not None and row.day >= recheck_from:
        return False
    newest = rated.get(row.day)
    return newest is None or newest < row.checked_at - INGEST_QUIET


def _bring_up_to_date(
    feed: MapFeed,
    variant: Variant,
    found: FeedBody | None,
    *,
    commit: bool,
    trusted: bool,
) -> tuple[FeedBody | None, str]:
    """Compare one variant with its source tables and build it if it differs.

    Args:
        feed: The feed.
        variant: The variant's day and country.
        found: Its stored row, or None.
        commit: Whether to build.
        trusted: The row is settled and need not be compared.

    Returns:
        The variant's row after this, and the state it ended in.

    """
    try:
        if found is not None and trusted and _is_current(feed, found):
            return found, SETTLED
        if found is not None and not trusted and _matches_sources(feed, found):
            return found, UNCHANGED
        if not commit:
            return found, TO_BUILD
        return _store(_build(feed, *variant)[0]), BUILT
    except Exception:
        # One answer that cannot be built must not stop the others; the
        # command exits non-zero on the count.
        logger.exception("Stored map feed %s %s could not be built", feed.name, variant)
        return None, FAILED


def _drop_past_days(
    stored: dict[Variant, FeedBody], today: datetime.date, *, commit: bool
) -> Iterator[tuple[str, str]]:
    """Take past days out of ``stored``, and out of the table on commit.

    Args:
        stored: One feed's rows by variant; changed in place.
        today: The site's local day.
        commit: Whether to delete.

    Yields:
        ``(label, state)`` per row: ``DELETED``, or ``TO_DELETE`` read-only.

    """
    for key in [key for key in stored if key[0] is not None and key[0] < today]:
        row = stored.pop(key)
        if commit:
            row.delete()
        yield row.to_string(), DELETED if commit else TO_DELETE


def _warm_feed(
    feed: MapFeed,
    days: list[datetime.date],
    today: datetime.date,
    *,
    settled_before: datetime.date,
    rated: dict[datetime.date, datetime.datetime],
    commit: bool,
    recheck_from: datetime.date | None,
) -> Iterator[tuple[str, str]]:
    """Bring one feed's rows up to date; see ``warm``.

    Args:
        feed: The feed.
        days: The days on the map's date track, newest first.
        today: The site's local day.
        settled_before: Days before this one may settle.
        rated: When each day's ratings were last written.
        commit: Whether to write.
        recheck_from: Compare settled days from this one on as well.

    Yields:
        ``(label, state)`` per variant.

    """
    stored = {
        (row.day, row.country): row
        for row in FeedBody.objects.filter(feed=feed.name).defer("body")
    }
    if feed.upcoming_only:
        yield from _drop_past_days(stored, today, commit=commit)

    compared: list[FeedBody] = []
    # A variant somebody asked for is kept up to date with the wanted ones.
    for variant in dict.fromkeys([*_wanted(feed, days, today), *stored]):
        found = stored.get(variant)
        row, state = _bring_up_to_date(
            feed,
            variant,
            found,
            commit=commit,
            trusted=found is not None and _stays_settled(found, rated, recheck_from),
        )
        if row is not None and state in (UNCHANGED, BUILT):
            compared.append(row)
        label = FeedBody(feed=feed.name, day=variant[0], country=variant[1])
        yield label.to_string(), state

    if commit:
        _mark_checked(
            compared,
            settled_before=datetime.date.min if feed.upcoming_only else settled_before,
        )


def _mark_checked(rows: list[FeedBody], *, settled_before: datetime.date) -> None:
    """Record that rows equal their source tables, and settle the past ones.

    Args:
        rows: The rows compared or built in this run.
        settled_before: Days before this one settle.

    """
    now = timezone.now()
    for row in rows:
        # Matched on the version too: a request may have replaced the row
        # since, and that answer was not the one compared.
        FeedBody.objects.filter(pk=row.pk, source_version=row.source_version).update(
            checked_at=now,
            settled=row.day is not None and row.day < settled_before,
        )


def warm(
    feeds: Iterable[MapFeed],
    *,
    commit: bool,
    recheck_from: datetime.date | None = None,
) -> Iterator[tuple[MapFeed, str, str]]:
    """Bring every feed's rows up to date with their source tables.

    Every variant the map page asks for is built when it is missing or out
    of date, and so is any other variant already stored. Nothing is written
    for one that has not changed beyond its ``checked_at``.

    The settled boundary is read before any source table, and no day
    settles while bulletins were written in the last ``INGEST_QUIET``: a
    fetch catching up after an outage moves the boundary past days it has
    not finished writing.

    Args:
        feeds: The feeds to warm.
        commit: Whether to write. Without it every state is a prediction.
        recheck_from: Compare settled days from this one on as well.

    Yields:
        ``(feed, label, state)`` per variant, ``state`` one of ``STATES``.

    """
    today = timezone.localdate()
    settled_before = earliest_mutable_date()
    if not ingest_is_quiet():
        settled_before = datetime.date.min
    days = track_days(today)
    rated = _last_rated()
    for feed in feeds:
        for label, state in _warm_feed(
            feed,
            days,
            today,
            settled_before=settled_before,
            rated=rated,
            commit=commit,
            recheck_from=recheck_from,
        ):
            yield feed, label, state
