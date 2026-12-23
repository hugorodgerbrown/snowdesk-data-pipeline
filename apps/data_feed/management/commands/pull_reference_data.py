r"""
apps/data_feed/management/commands/pull_reference_data.py — pull_reference_data.

Seeds or refreshes this instance from the reference-data service's v2 feeds
(``/api/data/v2/``, SNOW-1272): everything the anonymous map shows, read
from the one service that holds it
(``docs/decisions/reference-data-has-one-source-of-truth.md``). The sync is
one-way: nothing here is ever sent back.

**What is pulled, in order.** The regions are code-held fixtures every
instance loads with its migrations, so the pull starts after them:

1. ``locations``, ``passes``, ``resorts`` — the reference estate, always
   whole: a few thousand rows, matched on ``source_uuid``. A tombstone
   (``deleted_at``) removes the row once every live item is in, or — when
   this instance's user data points at it (a favourite, a trip, a field
   report) — detaches it from the estate and leaves the user's row its
   target (``apps/data_feed/services/reference.py``).
2. ``ski-network`` and ``ski-tours`` — swisstopo's ski-touring segments
   and SAC's tours (SNOW-1276), copied into ``SkiSegment`` and ``SkiTour``
   (``apps/routes/services/ski_network.py``). Incremental: only what
   changed since the newest line held, tombstones deleting theirs, since
   the whole network is tens of megabytes and changes about once a year.
   ``rest-zones`` — FOEN's wildlife rest zones (SNOW-1263), copied into
   ``RestZone`` by the same apply and the same incremental rule.
3. ``bulletins`` — each bulletin's CAAML with the service's render model,
   replayed through ``upsert_bulletin``.
4. ``day-ratings`` — the service's ``SourceDayRating``, copied over
   ``RegionDayRating``; then ``tendencies`` — SLF's tendency bulletins
   (SNOW-999), copied into this instance's ``SourceTendency`` by
   ``bulletin_id``, written only when the hash differs.
5. ``weather`` — each place's days, through ``upsert_weather``; a past day
   already recorded here is kept.
6. The storm grid (SNOW-1657), for the staff storm page: ``grid-points``
   whole, then ``grid-forecasts`` and ``storm-candidates`` for the window
   (by run day), through ``apps/data_feed/services/storm_grid.py``. Once
   ``storm-candidates`` is read to the end, a storm production no longer
   has for a run it served is removed. A storm is keyed by its run and
   first day and lists its countries (SNOW-1694); an item in the old
   country-keyed shape, from a production not yet on that release, is
   skipped for both the upsert and the reconcile, and counted.
   ``grid-hourly`` (SNOW-1702) comes after ``grid-forecasts``: each
   point's latest run, hour by hour, for the staff weather page's
   timeline. A point holds one row, so it is matched on the point and the
   newer run wins; an older run's item leaves the row alone.
   ``snow-stations`` (SNOW-1725) comes before the series, whole: SLF's
   stations and the depth each last measured, for the resort page,
   through ``apps/data_feed/services/snow_stations.py``.
7. The fronts (SNOW-1676): ``front-runs``, a marker per run
   ``detect_fronts`` reconciled, then ``fronts``, both for the window. Only
   once both were read to the end without error are the fronts production
   no longer has removed, and only for the runs ``front-runs`` listed: a
   run marked with no front loses its stale ones, a run with no marker is
   left alone, and a feed production does not serve yet deletes nothing.
8. The hours' coverage (SNOW-1702): how many points hold hours of the
   latest complete run (``story.latest_complete_run``) against the
   ``COMPLETE_SHARE`` of the grid the timeline needs, printed and tallied
   as ``grid_hours_rows`` and ``grid_hours_shortfall``. A shortfall is
   reported, never a failure on its own. It counts what is stored here,
   so on a read-only run it is the coverage before the pull, and says so.

One feed that cannot be read — refused or unreachable — costs only
itself: the feeds after it are still pulled and the run then exits
non-zero naming it. Only the estate is fatal, since every series after it
resolves its places against it. (An instance on ``main`` pulling from a
production on an older release asked for ``ski-network`` before
production served it, and that 404 cut off every day of weather after
it.)

A feed the service answers 404 for is not served by its release yet
(SNOW-1727): staging runs ahead of production, so each new feed did this
until the next release. It is skipped with a warning, tallied as
``feeds_not_served``, and does not fail the run. The estate's 404 is
still fatal, so a wrong ``DATA_FEED_URL`` still fails.

``--feeds`` (SNOW-1703) pulls only the feeds it names, comma-separated,
in the order above; with no ``--feeds`` every feed is pulled. A series
pulled without the estate resolves its places against what is stored
here. The fronts' reconcile needs both ``front-runs`` and ``fronts``, and
the hours' coverage needs ``grid-hourly``.

A read-only run (SNOW-1706) counts and does nothing else: per feed, one
one-row page for the ``count`` the service sends on a first page, and
``queryset.count()`` here over the rows a ``--commit`` writes
(``HELD_HERE``, or the feed's own queryset where the service serves the
models a pull writes), in the same window.
It prints one table (production, here, difference) and the hours'
coverage, in seconds. It fetches, compares and writes no row, so it
cannot say which rows a ``--commit`` would create or update. A
``--commit`` run prints the per-item lines and a table of exact
outcomes per feed.

The time series are a subset, by the day each row is about: ``--recent N``
(the default, 14) pulls from N days ago onwards, forecasts included;
``--golden-week`` pulls the seven days ``seed_test_week`` covers, for
deterministic user testing. Every apply is idempotent, so a second run
writes nothing.

Staging runs it daily as the ``snowdesk-staging-data-pull`` cron
(``render.yaml``, SNOW-1281); ``pull_production_data``, the v1 client it
replaced there, stays for v1.

Reads ``DATA_FEED_URL`` (its ``/v1/`` read as ``/v2/``) and either
``DATA_FEED_V2_TOKEN`` (minted on the service with ``mint_feed_token
--resource https://<host>/api/data/v2/``) or the
``DATA_FEED_CLIENT_ID`` / ``DATA_FEED_CLIENT_SECRET`` pair.

Usage:
    # Preview: per feed, rows served against rows held. Seconds.
    uv run python manage.py pull_reference_data

    # Seed: the estate, and the last fortnight of bulletins and weather.
    uv run python manage.py pull_reference_data --commit

    # The golden week instead.
    uv run python manage.py pull_reference_data --golden-week --commit

    # Only the storm grid's hours, as a preview.
    uv run python manage.py pull_reference_data --feeds grid-hourly
"""

from __future__ import annotations

import datetime as dt
import logging
import math
from argparse import ArgumentParser
from collections import Counter
from collections.abc import Callable, Iterator
from typing import Any
from urllib.parse import urlsplit

from django.conf import settings
from django.core.management.base import CommandError
from django.db.models import QuerySet
from django.utils import timezone

from apps.bulletins.models import Bulletin, PipelineRun, RegionDayRating
from apps.bulletins.services.golden_week import golden_week_dates
from apps.core.command_iteration import countdown
from apps.core.command_register import RegisteredCommand
from apps.data_feed.client import FeedClient, FeedError, FeedNotServed, v2_url
from apps.data_feed.feeds import FEEDS_V2
from apps.data_feed.services.apply import apply_bulletin, apply_weather, lookups_for
from apps.data_feed.services.reference import (
    ABSENT,
    CREATED,
    DELETED,
    DETACHED,
    UNCHANGED,
    UPDATED,
    ReferenceIndex,
    SlugTaken,
    apply_reference_day_rating,
    apply_reference_location,
    apply_reference_pass,
    apply_reference_resort,
    apply_reference_tendency,
    apply_tombstone,
    reference_weather_lookups,
)
from apps.data_feed.services.snow_stations import apply_snow_station
from apps.data_feed.services.storm_grid import (
    apply_front,
    apply_front_run,
    apply_grid_forecast,
    apply_grid_hourly,
    apply_grid_point,
    apply_storm_candidate,
    candidate_key,
    front_key,
    front_run_day,
    grid_point_index,
    is_legacy_candidate,
    reconcile_candidates,
    reconcile_fronts_from_feed,
)
from apps.locations.models import Location
from apps.regions.models import Pass, Resort
from apps.routes.models import RestZone, SkiSegment, SkiTour
from apps.routes.services.ski_network import (
    FAILED as SKI_FAILED,
    OUTCOMES as SKI_OUTCOMES,
    REST_ZONE_KINDS,
    SKI_KINDS,
    apply_ski_items,
    synced_since,
)
from apps.weather.models import GridHourly, GridPoint, Weather
from apps.weather_site.services.story import COMPLETE_SHARE, latest_complete_run

logger = logging.getLogger(__name__)

COMMAND_NAME = "pull_reference_data"

# The estate, pulled whole, in the order a resort's references need.
REFERENCE_FEEDS: tuple[str, ...] = ("locations", "passes", "resorts")
# Tombstones are applied after every live item, resorts first, so a resort
# has let go of a place before the place is removed.
TOMBSTONE_ORDER: tuple[str, ...] = ("resorts", "passes", "locations")
# Each estate feed's live-item apply.
REFERENCE_APPLY: dict[str, Callable[..., str]] = {
    "locations": apply_reference_location,
    "passes": apply_reference_pass,
    "resorts": apply_reference_resort,
}
# The time series, pulled for a window of days. SNOW-1657: the storm grid's
# records and storms come last, windowed by run day; SNOW-1702: its hours
# after its records.
GRID_HOURLY_FEED = "grid-hourly"
SERIES_FEEDS: tuple[str, ...] = (
    "bulletins",
    "day-ratings",
    "tendencies",
    "weather",
    "grid-forecasts",
    GRID_HOURLY_FEED,
    "storm-candidates",
)
# The series applied one item at a time, with no page lookups: the day
# ratings, and SNOW-999's tendencies.
ITEM_APPLY: dict[str, Callable[..., str]] = {
    "day-ratings": apply_reference_day_rating,
    "tendencies": apply_reference_tendency,
}
# The series applied by ``_apply_storm_grid`` rather than page lookups.
STORM_GRID_SERIES: frozenset[str] = frozenset(
    {"grid-forecasts", GRID_HOURLY_FEED, "storm-candidates"}
)
# SNOW-1657: the storm grid's points, pulled whole (about 740 rows).
GRID_POINTS_FEED = "grid-points"
# SNOW-1725: SLF's stations and their latest depth, pulled whole (~300 rows).
SNOW_STATIONS_FEED = "snow-stations"
# SNOW-1676: the fronts, windowed by run day; the markers first, so the
# fronts' reconcile knows which runs are whole.
FRONT_RUNS_FEED = "front-runs"
FRONTS_FEED = "fronts"
FRONT_FEEDS: tuple[str, ...] = (FRONT_RUNS_FEED, FRONTS_FEED)

# Every outcome each feed can tally, so the register records zeros too.
FAILED = "failed"
KEPT = "kept"
RECOMPUTED = "recomputed"
SKIPPED = "skipped"
# Not an outcome: an item set aside to retry after the tombstones.
DEFERRED = "deferred"
OUTCOMES: dict[str, tuple[str, ...]] = {
    "locations": (CREATED, UPDATED, UNCHANGED, DELETED, DETACHED, ABSENT, FAILED),
    "passes": (CREATED, UPDATED, UNCHANGED, DELETED, ABSENT, FAILED),
    "resorts": (CREATED, UPDATED, UNCHANGED, DELETED, DETACHED, ABSENT, FAILED),
    "bulletins": (CREATED, UPDATED, UNCHANGED, FAILED),
    "day-ratings": (CREATED, UPDATED, UNCHANGED, RECOMPUTED, SKIPPED, FAILED),
    "tendencies": (CREATED, UPDATED, UNCHANGED, FAILED),
    "weather": (CREATED, UPDATED, UNCHANGED, KEPT, SKIPPED, FAILED),
    "grid-points": (CREATED, UPDATED, UNCHANGED, FAILED),
    SNOW_STATIONS_FEED: (CREATED, UPDATED, UNCHANGED, FAILED),
    "grid-forecasts": (CREATED, UPDATED, UNCHANGED, SKIPPED, FAILED),
    GRID_HOURLY_FEED: (CREATED, UPDATED, UNCHANGED, SKIPPED, FAILED),
    "storm-candidates": (CREATED, UPDATED, UNCHANGED, DELETED, SKIPPED, FAILED),
    "front-runs": (CREATED, UPDATED, UNCHANGED, FAILED),
    "fronts": (CREATED, UPDATED, UNCHANGED, DELETED, FAILED),
    **dict.fromkeys((*SKI_KINDS, *REST_ZONE_KINDS), SKI_OUTCOMES),
}

# SNOW-1703: every feed ``--feeds`` can name, in the order they are pulled.
ALL_FEEDS: tuple[str, ...] = (
    *REFERENCE_FEEDS,
    *SKI_KINDS,
    *REST_ZONE_KINDS,
    GRID_POINTS_FEED,
    SNOW_STATIONS_FEED,
    *SERIES_FEEDS,
    *FRONT_FEEDS,
)
# The summary table's columns, in order; a feed's outcome it cannot have
# is shown as a dash.
SUMMARY_COLUMNS: tuple[str, ...] = (
    CREATED,
    UPDATED,
    DELETED,
    DETACHED,
    UNCHANGED,
    KEPT,
    RECOMPUTED,
    SKIPPED,
    ABSENT,
    FAILED,
)

DEFAULT_RECENT_DAYS = 14

# SNOW-1706: what a preview counts here for the feeds the service serves
# from its ingest tables, by feed: the destination rows a --commit writes,
# and the day field that windows them (None: pulled whole). Every other
# feed is served from the models a pull writes; its FEEDS_V2 queryset is
# counted instead.
HELD_HERE: dict[str, tuple[Callable[[], QuerySet[Any]], str | None]] = {
    "locations": (lambda: Location.objects.reference_data(), None),
    "passes": (lambda: Pass.objects.filter(source_uuid__isnull=False), None),
    "resorts": (lambda: Resort.all_objects.filter(source_uuid__isnull=False), None),
    "ski-network": (lambda: SkiSegment.objects.all(), None),
    "ski-tours": (lambda: SkiTour.objects.all(), None),
    "rest-zones": (lambda: RestZone.objects.all(), None),
    "bulletins": (lambda: Bulletin.objects.all(), "target_date"),
    "day-ratings": (lambda: RegionDayRating.objects.all(), "date"),
    "weather": (lambda: Weather.objects.all(), "observed_on"),
}


def parse_feeds(value: str | None) -> tuple[str, ...]:
    """Return the feeds ``--feeds`` names, in pull order (SNOW-1703).

    Args:
        value: The option's comma-separated names, or None for every feed.

    Returns:
        The chosen feeds, in the order of ``ALL_FEEDS``.

    Raises:
        CommandError: A name is not a feed, or none is given.

    """
    if value is None:
        return ALL_FEEDS
    names = {name.strip() for name in value.split(",") if name.strip()}
    unknown = sorted(names - set(ALL_FEEDS))
    if unknown or not names:
        raise CommandError(
            f"Unknown feed(s): {', '.join(unknown) or '(none given)'}. "
            f"Choose from: {', '.join(ALL_FEEDS)}."
        )
    return tuple(feed for feed in ALL_FEEDS if feed in names)


def place_label(item: dict[str, Any]) -> str:
    """Return what an operator reads for one v2 place.

    Its curated name; an unnamed region centre by the regions it is the
    centre of; anything else by its service uuid.

    Args:
        item: A v2 ``locations`` item, tombstone or live.

    Returns:
        The label.

    """
    name = (item.get("fields") or {}).get("name")
    if name:
        return str(name)
    centroid_of = (item.get("document") or {}).get("centroid_of")
    if centroid_of:
        return "centre of " + ", ".join(sorted(centroid_of))
    return str(item["uuid"])


# The storm grid's and the fronts' countdown labels, by feed (SNOW-1657,
# SNOW-1676): each reads only its item.
_GRID_LABELS: dict[str, Callable[[dict[str, Any]], str]] = {
    "grid-points": lambda item: f"{item['latitude']}, {item['longitude']}",
    SNOW_STATIONS_FEED: lambda item: f"{item['network']} {item['code']}",
    "grid-forecasts": lambda item: (
        f"{item['grid_point'][0]}, {item['grid_point'][1]} · "
        f"run {item['forecast_on']}, {item['observed_on']}"
    ),
    GRID_HOURLY_FEED: lambda item: (
        f"{item['grid_point'][0]}, {item['grid_point'][1]} · run {item['forecast_on']}"
    ),
    "storm-candidates": lambda item: (
        f"{storm_countries(item)} run {item['forecast_on']}, from {item['first_day']}"
    ),
    FRONT_RUNS_FEED: lambda item: f"run {item['forecast_on']}",
    FRONTS_FEED: lambda item: (
        f"{item['kind']} run {item['forecast_on']}, to {item['valid_to']}"
    ),
}


def describe_item(
    feed: str, places: dict[str, str] | None = None
) -> Callable[[dict[str, Any]], str]:
    """Return the countdown label for one item of ``feed``.

    Reads only the item and ``places``, never the database.

    Args:
        feed: The feed's name.
        places: Each place's label by service uuid, from this run's
            ``locations`` feed, so a day of weather names its place.

    Returns:
        A function from item to label.

    """
    if feed == "locations":
        return place_label
    if feed in ("passes", "resorts", *SKI_KINDS, *REST_ZONE_KINDS):
        return lambda item: str(item.get("slug") or item["uuid"])
    if feed == "bulletins":
        return lambda item: f"{item['bulletin_id']} {item.get('target_date') or ''}"
    if feed == "day-ratings":
        return lambda item: f"{item['region_code']} {item['date']}"
    if feed == "tendencies":
        return lambda item: f"{item['bulletin_id']} {item['target_date']}"
    if feed in _GRID_LABELS:
        return _GRID_LABELS[feed]
    names = places or {}
    return lambda item: (
        f"{item['observed_on']} at "
        f"{names.get(str(item['location'])) or item['location']}"
    )


def item_key(item: dict[str, Any]) -> object:
    """Return what names a failed item in the log."""
    named = item.get("uuid") or item.get("slug") or item.get("bulletin_id")
    if named:
        return named
    if item.get("region_code"):
        return (item.get("region_code"), item.get("date"))
    if item.get("grid_point"):
        return (item["grid_point"], item.get("forecast_on"), item.get("observed_on"))
    if item.get("first_day"):
        return (item.get("forecast_on"), item.get("first_day"))
    if item.get("valid_to"):
        return (
            item.get("forecast_on"),
            item.get("valid_to"),
            item.get("kind"),
            tuple(item.get("anchor") or ()),
        )
    if item.get("forecast_on"):
        return item["forecast_on"]
    return (item.get("latitude"), item.get("longitude"))


def storm_countries(item: dict[str, Any]) -> str:
    """Return a ``storm-candidates`` item's countries for its label (SNOW-1694).

    ``AT, CH`` from ``fields.countries``; an old country row's ``country``;
    ``no country`` when it names none.
    """
    countries = (item.get("fields") or {}).get("countries")
    if countries is None:
        return str(item.get("country") or "no country")
    return ", ".join(str(code) for code in countries) or "no country"


class Command(RegisteredCommand):
    """Pull the reference estate and a window of its time series from v2.

    Read-only by default; pass --commit to write. Exits non-zero when any
    item failed or a feed could not be read.
    """

    help = (
        "Pull the reference-data service's places, passes and resorts "
        "(whole, tombstones honoured) and a window of its bulletins, day "
        "ratings and weather from /api/data/v2/. Read-only unless --commit."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        window = parser.add_mutually_exclusive_group()
        window.add_argument(
            "--recent",
            type=int,
            default=DEFAULT_RECENT_DAYS,
            metavar="DAYS",
            help=(
                "Pull bulletins, day ratings and weather from this many days "
                f"ago onwards, forecasts included. Default: {DEFAULT_RECENT_DAYS}."
            ),
        )
        window.add_argument(
            "--golden-week",
            action="store_true",
            help="Pull the golden week's days instead (seed_test_week's).",
        )
        parser.add_argument(
            "--feeds",
            metavar="FEED[,FEED...]",
            help=(
                "Pull only these feeds, comma-separated. Default: every feed. "
                f"Feeds: {', '.join(ALL_FEEDS)}."
            ),
        )
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write. Without it the feeds are read and compared, nothing written.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Pull the estate, apply its tombstones, then the time series."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        if options["recent"] < 0:
            raise CommandError("--recent must be zero or more days")
        feeds = parse_feeds(options["feeds"])
        day_from, day_to = self._window(options)
        client = self._client()

        label = "" if commit else " [READ-ONLY]"
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                f"Pulling reference data from {client.base_url}, days "
                f"{day_from} to {day_to or 'the latest'}{label}"
                + ("" if feeds == ALL_FEEDS else f"; feeds: {', '.join(feeds)}")
            )
        )
        self._feeds = feeds
        self._commit = commit
        self._verbosity = verbosity
        self._outcomes: dict[str, Counter[str]] = {f: Counter() for f in OUTCOMES}
        # Places a dry run would create, by service uuid, so their weather
        # counts as created rather than failing.
        self._planned: set[str] = set()
        # Places the service has tombstoned, by service uuid: their days
        # are skipped, not failed, since this run just buried the place.
        self._buried: set[str] = set()
        # Every place's label by service uuid, filled from the estate (pulled
        # whole), so the weather countdown names a place without a query.
        self._places: dict[str, str] = {}
        # Feeds that could not be read, each with why; the run fails on any.
        self._unread: dict[str, str] = {}
        # SNOW-1727: feeds the service answered 404 for, not served by its
        # release yet; each is warned of and skipped, never a failure.
        self._not_served: dict[str, str] = {}
        # SNOW-1702: the latest complete run's hours here, and how many
        # more points the timeline needs; zero until measured.
        self._hours_coverage = (0, 0)
        if not commit:
            # SNOW-1706: a preview counts; it walks no rows, applies nothing
            # and so loads no reference index (Codex, PR 2015).
            self._preview(client, day_from=day_from, day_to=day_to)
            return
        self._index = ReferenceIndex.load()
        try:
            self._pull_all(client, day_from=day_from, day_to=day_to)
        except FeedError as exc:
            raise CommandError(str(exc)) from exc
        finally:
            self._tally_all()
            self._summary()
            self._warn_not_served()

        failed = sum(c[FAILED] for c in self._outcomes.values())
        if self._unread:
            raise CommandError(
                f"{COMMAND_NAME} could not read "
                + "; ".join(f"{feed} ({why})" for feed, why in self._unread.items())
                + (f", and {failed} item(s) failed" if failed else "")
                + "."
            )
        if failed:
            raise CommandError(
                f"{COMMAND_NAME} finished with {failed} failed item(s). "
                "Check the log for details."
            )
        if verbosity >= 1:
            self.stdout.write(
                self.style.SUCCESS(
                    "Done." if commit else "Read-only run complete. Pass --commit."
                )
            )

    def _pull_all(
        self, client: FeedClient, *, day_from: dt.date, day_to: dt.date | None
    ) -> None:
        """Pull the estate, apply its tombstones, then the time series.

        Args:
            client: The feed client.
            day_from: The time series' first day.
            day_to: Their last day, or None for no bound.

        """
        chosen = self._feeds
        self._pull_estate(client)

        def ski(feed: str) -> None:
            """Pull one line feed since the newest line held."""
            self._pull_ski(client, feed)

        def series(feed: str) -> None:
            """Pull one time series for the window."""
            self._pull_series(client, feed, day_from=day_from, day_to=day_to)

        # After the estate, in order: the lines, the storm grid's points and
        # SLF's stations (SNOW-1725), both whole, then the time series.
        pulls: list[tuple[str, Callable[[str], None]]] = [
            *((feed, ski) for feed in (*SKI_KINDS, *REST_ZONE_KINDS)),
            (GRID_POINTS_FEED, lambda f: self._pull_grid_points(client)),
            (SNOW_STATIONS_FEED, lambda f: self._pull_snow_stations(client)),
            *((feed, series) for feed in SERIES_FEEDS),
        ]
        for feed, pull in pulls:
            if feed in chosen:
                self._isolated(feed, pull)
        if any(feed in chosen for feed in FRONT_FEEDS):
            self._pull_fronts(client, day_from=day_from, day_to=day_to)
        if GRID_HOURLY_FEED in chosen:
            self._report_hours_coverage()

    def _preview(
        self, client: FeedClient, *, day_from: dt.date, day_to: dt.date | None
    ) -> None:
        """Print, per feed, the rows production serves and the rows held here.

        SNOW-1706 (Hugo, 20 Dec 2026: a command without ``--commit``
        summarises its impact and does not run the work): one one-row page
        per feed for the service's ``count``, and ``queryset.count()`` here
        over the rows a pull writes (``_held``), in the same window. No
        row is fetched, compared or written. A feed that cannot be read is
        listed and fails the run.

        Args:
            client: The feed client.
            day_from: The time series' first day.
            day_to: Their last day, or None for no bound.

        Raises:
            CommandError: A feed could not be read.

        """
        rows: list[tuple[str, int | None, int]] = []
        for feed in self._feeds:
            windowed = feed in SERIES_FEEDS or feed in FRONT_FEEDS
            try:
                served: int | None = client.count(
                    feed,
                    day_from=day_from.isoformat() if windowed else None,
                    day_to=day_to.isoformat() if windowed and day_to else None,
                )
            except FeedError as exc:
                self._could_not_read(feed, exc, echo=False)
                served = None
            held = self._held(
                feed,
                day_from=day_from if windowed else None,
                day_to=day_to if windowed else None,
            )
            rows.append((feed, served, held))
            self.tally(f"{feed}_served", served or 0)
            self.tally(f"{feed}_held", held)
        if GRID_HOURLY_FEED in self._feeds:
            self._report_hours_coverage()
        rows_held, shortfall = self._hours_coverage
        self.tally("grid_hours_rows", rows_held)
        self.tally("grid_hours_shortfall", shortfall)
        # Nothing is applied, so nothing fails; tallied so the register's
        # PARTIAL test reads the same key as on a --commit run.
        self.tally("failed", 0)
        self.tally("feeds_unread", len(self._unread))
        self.tally("feeds_not_served", len(self._not_served))
        self._preview_table(rows)
        self._warn_not_served()
        if self._unread:
            raise CommandError(
                f"{COMMAND_NAME} could not read "
                + "; ".join(f"{feed} ({why})" for feed, why in self._unread.items())
                + "."
            )
        if self._verbosity >= 1:
            self.stdout.write(
                self.style.SUCCESS("Read-only run complete. Pass --commit to pull.")
            )

    @staticmethod
    def _held(feed: str, *, day_from: dt.date | None, day_to: dt.date | None) -> int:
        """Count the rows a ``--commit`` writes ``feed`` into, held here.

        The service serves some feeds from its ingest tables (``Source*``);
        a pull writes the destination models, so those are counted
        (HELD_HERE, Codex on PR 2015). The storm grid, the fronts and the tendencies are
        served from the models a pull writes, so their ``FEEDS_V2``
        queryset is counted. The window is the feed's day field.

        Args:
            feed: The feed's name.
            day_from: The window's first day, or None for the whole feed.
            day_to: The window's last day, or None for no bound.

        Returns:
            How many rows this database holds.

        """
        if feed in HELD_HERE:
            make, day_field = HELD_HERE[feed]
            queryset = make()
        else:
            spec = FEEDS_V2[feed]
            queryset, day_field = spec.queryset(), spec.day_field
        if day_field is not None and day_from is not None:
            queryset = queryset.filter(**{f"{day_field}__gte": day_from})
        if day_field is not None and day_to is not None:
            queryset = queryset.filter(**{f"{day_field}__lte": day_to})
        return queryset.count()

    def _preview_table(self, rows: list[tuple[str, int | None, int]]) -> None:
        """Print the preview's one table: served, held and the difference.

        Args:
            rows: ``(feed, served, held)``; ``served`` None when unread.

        """
        if self._verbosity < 1:
            return
        width = max([len("feed"), *(len(feed) for feed, _, _ in rows)])
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                "Preview (counts only; nothing read row by row or written)"
            )
        )
        self.stdout.write(
            f"{'feed':<{width}}  {'production':>10}  {'here':>10}  {'difference':>10}"
        )
        for feed, served, held in rows:
            if served is None:
                state = "unserved" if feed in self._not_served else "unread"
                cells = (state, str(held), "-")
            else:
                cells = (str(served), str(held), f"{served - held:+d}")
            self.stdout.write(
                f"{feed:<{width}}  " + "  ".join(f"{cell:>10}" for cell in cells)
            )

    def _isolated(self, feed: str, pull: Callable[[str], None]) -> None:
        """Pull one feed, so that failing to read it stops only that feed.

        Args:
            feed: The feed's name.
            pull: Pulls it.

        """
        try:
            pull(feed)
        except FeedError as exc:
            self._could_not_read(feed, exc)

    def _could_not_read(self, feed: str, exc: FeedError, *, echo: bool = True) -> None:
        """Record a feed that could not be read, by why (SNOW-1727).

        A 404 (``FeedNotServed``) is a feed the service's release does not
        serve yet: a warning, kept apart from the failures. Anything else
        is unread, and fails the run. The estate has always been served, so
        its 404 is a wrong feed address: unread, on a preview too (Codex,
        PR 2057).

        Args:
            feed: The feed's name.
            exc: Why it could not be read.
            echo: Also write the line to stderr (a ``--commit`` run).

        """
        if isinstance(exc, FeedNotServed) and feed not in REFERENCE_FEEDS:
            logger.warning(
                "%s: %s is not served by the service yet, skipped: %s",
                COMMAND_NAME,
                feed,
                exc,
            )
            if echo:
                self.stderr.write(
                    self.style.WARNING(f"{feed}: not served yet, skipped: {exc}")
                )
            self._not_served[feed] = str(exc)
            return
        logger.error("%s: %s could not be read: %s", COMMAND_NAME, feed, exc)
        if echo:
            self.stderr.write(f"{feed}: could not be read: {exc}")
        self._unread[feed] = str(exc)

    def _warn_not_served(self) -> None:
        """Name the feeds skipped as not served yet, if any (SNOW-1727)."""
        if self._not_served and self._verbosity >= 1:
            self.stdout.write(
                self.style.WARNING(
                    "Skipped, not served by the service yet: "
                    + ", ".join(self._not_served)
                    + ". A release of the service will serve them."
                )
            )

    def _pull_estate(self, client: FeedClient) -> None:
        """Pull places, passes and resorts whole, then apply their tombstones.

        Args:
            client: The feed client.

        """
        estate = [f for f in REFERENCE_FEEDS if f in self._feeds]
        tombstones: dict[str, list[dict[str, Any]]] = {f: [] for f in estate}
        deferred: dict[str, list[dict[str, Any]]] = {f: [] for f in estate}
        for feed in estate:
            self._pull_reference(client, feed, tombstones[feed], deferred[feed])
        for feed in TOMBSTONE_ORDER:
            for item in tombstones.get(feed, ()):
                self._record(feed, item, self._burier(feed))
        # A pass or resort recreated under a new uuid wanted a slug its old
        # row held; that row is gone (or detached, and so adoptable) now.
        for feed in estate:
            for item in deferred[feed]:
                self._record(feed, item, self._applier(feed))
            if deferred[feed] and self._verbosity >= 1:
                self.stdout.write(
                    f"{feed}: {len(deferred[feed])} retried after the tombstones"
                )

    def _applier(self, feed: str) -> Callable[[dict[str, Any]], str]:
        """Return the live-item apply for ``feed``, bound to this run."""

        def apply(item: dict[str, Any]) -> str:
            """Apply one live item of ``feed``."""
            return REFERENCE_APPLY[feed](item, commit=self._commit, index=self._index)

        return apply

    def _burier(self, feed: str) -> Callable[[dict[str, Any]], str]:
        """Return the tombstone apply for ``feed``, bound to this run."""

        def bury(item: dict[str, Any]) -> str:
            """Apply one tombstone of ``feed``."""
            return apply_tombstone(feed, item, commit=self._commit, index=self._index)

        return bury

    def _tally_all(self) -> None:
        """Record every feed's outcomes in the run register, zeros included.

        ``failed`` is tallied under its bare name too, which is what marks
        the run PARTIAL in the register; ``feeds_unread`` counts the feeds
        that could not be read at all.
        """
        for feed, counts in self._outcomes.items():
            for outcome in OUTCOMES[feed]:
                self.tally(f"{feed}_{outcome}", counts[outcome])
        self.tally("failed", sum(c[FAILED] for c in self._outcomes.values()))
        self.tally("feeds_unread", len(self._unread))
        self.tally("feeds_not_served", len(self._not_served))
        rows, shortfall = self._hours_coverage
        self.tally("grid_hours_rows", rows)
        self.tally("grid_hours_shortfall", shortfall)

    def _summary(self) -> None:
        """Print one table of every pulled feed's outcomes (SNOW-1703).

        A row per feed pulled, a column per outcome one of them can have,
        ``-`` where a feed has no such outcome. On a read-only run the counts are what a
        ``--commit`` would do.
        """
        if self._verbosity < 1:
            return
        width = max(len(feed) for feed in self._feeds)
        # Only the outcomes some pulled feed can have.
        columns = [
            column
            for column in SUMMARY_COLUMNS
            if any(column in OUTCOMES[feed] for feed in self._feeds)
        ]
        header = f"{'feed':<{width}}  " + "  ".join(
            f"{column:>{max(len(column), 5)}}" for column in columns
        )
        self.stdout.write(
            self.style.MIGRATE_HEADING(
                "Summary" if self._commit else "Summary (would be; nothing written)"
            )
        )
        self.stdout.write(header)
        for feed in self._feeds:
            counts = self._outcomes[feed]
            cells = (
                str(counts[column]) if column in OUTCOMES[feed] else "-"
                for column in columns
            )
            self.stdout.write(
                f"{feed:<{width}}  "
                + "  ".join(
                    f"{cell:>{max(len(column), 5)}}"
                    for column, cell in zip(columns, cells, strict=True)
                )
            )

    def _report_hours_coverage(self) -> None:
        """Measure and print the latest complete run's hourly coverage (SNOW-1702).

        The staff weather page plays its timeline only while at least
        ``COMPLETE_SHARE`` of the grid's points hold the run's hours
        (``apps.weather_site.services.hours``). Counts what is stored, so a
        read-only run reports the coverage before the pull. A shortfall is
        reported and tallied, never a failure on its own.
        """
        run = latest_complete_run()
        if run is None:
            self._hours_coverage = (0, 0)
            if self._verbosity >= 1:
                self.stdout.write("grid hours: no complete run to cover")
            return
        rows = GridHourly.objects.filter(forecast_on=run).count()
        needed = math.ceil(COMPLETE_SHARE * GridPoint.objects.count())
        shortfall = max(0, needed - rows)
        self._hours_coverage = (rows, shortfall)
        if self._verbosity >= 1:
            self.stdout.write(
                f"grid hours: {rows} point(s) hold run {run}, {needed} needed"
                + (f", {shortfall} short" if shortfall else "")
                + ("" if self._commit else " (stored here; nothing was written)")
            )

    def _window(self, options: dict[str, Any]) -> tuple[dt.date, dt.date | None]:
        """Return the first and last day of the time series to pull.

        Args:
            options: The parsed options.

        Returns:
            ``(day_from, day_to)``; ``day_to`` None for no upper bound.

        """
        if options["golden_week"]:
            days = golden_week_dates()
            return days[0], days[-1]
        return timezone.localdate() - dt.timedelta(days=options["recent"]), None

    def _client(self) -> FeedClient:
        """Build the v2 feed client from settings, refusing a misconfiguration.

        Returns:
            The client.

        Raises:
            CommandError: A setting is missing or unusable, or the URL points
                at this site.

        """
        token = getattr(settings, "DATA_FEED_V2_TOKEN", "")
        required = (
            ("DATA_FEED_URL",)
            if token
            else ("DATA_FEED_URL", "DATA_FEED_CLIENT_ID", "DATA_FEED_CLIENT_SECRET")
        )
        missing = [name for name in required if not getattr(settings, name, "")]
        if missing:
            raise CommandError(
                f"{', '.join(missing)} not set — set DATA_FEED_V2_TOKEN to a "
                "token minted for /api/data/v2/, or a service client's id and "
                "secret (docs/data-feed.md)."
            )
        try:
            client = FeedClient(
                v2_url(settings.DATA_FEED_URL),
                settings.DATA_FEED_CLIENT_ID,
                settings.DATA_FEED_CLIENT_SECRET,
                token=token,
            )
        except FeedError as exc:
            raise CommandError(str(exc)) from exc
        own_host = urlsplit(settings.SITE_BASE_URL).hostname
        if own_host and urlsplit(client.base_url).hostname == own_host:
            raise CommandError(
                f"DATA_FEED_URL points at this site ({own_host}); a site "
                "cannot pull from its own feed."
            )
        return client

    def _walk(
        self, client: FeedClient, feed: str, **params: str | None
    ) -> Iterator[tuple[list[dict[str, Any]], Iterator[dict[str, Any]]]]:
        """Walk ``feed`` one page at a time, counting its items down as applied.

        Pages, so a page's lookups are read once; each page comes with an
        iterator over its items that prints the countdown as it is reached.

        Args:
            client: The feed client.
            feed: The feed's name.
            **params: ``day_from`` / ``day_to`` for a time series.

        Yields:
            ``(items, counted)``: the page's items, and the same items
            through the countdown.

        """
        pages = client.pages(feed, **params)
        first = next(pages)
        remaining = first.count if first.count is not None else len(first.results)
        # SNOW-1703: a read-only run is a preview, read from its summary
        # table, so its per-item lines need --verbosity 2.
        verbosity = self._verbosity if self._commit else max(0, self._verbosity - 1)
        if verbosity >= 1:
            self.stdout.write(self.style.MIGRATE_LABEL(f"{feed}: {remaining} item(s)"))
        describe = describe_item(feed, self._places)
        page = first
        while True:
            # SNOW-602 exempt: the unit of work is a feed item fetched over
            # HTTPS, not a row of a local queryset; countdown counts down
            # the total the feed's first page reports.
            yield (
                page.results,
                countdown(
                    self,
                    page.results,
                    total=max(remaining, len(page.results)),
                    verbosity=verbosity,
                    label=f"{feed} item(s)",
                    describe=describe,
                ),
            )
            remaining -= len(page.results)
            nxt = next(pages, None)
            if nxt is None:
                return
            page = nxt

    def _record(
        self, feed: str, item: dict[str, Any], apply: Callable[[dict[str, Any]], str]
    ) -> str:
        """Apply one item, turning any failure into ``failed``, and count it.

        One bad item must not stop a pull of thousands, so every exception
        is caught, logged with its traceback and counted; a failed count
        above zero makes the command exit non-zero.

        Args:
            feed: The feed's name.
            item: The item.
            apply: Applies it and returns the outcome.

        Returns:
            The outcome.

        """
        try:
            outcome = str(apply(item))
        except Exception:
            # Broad on purpose: a failure is any exception the owning write
            # path raises (a constraint, an unknown region, a malformed
            # item), and each is reported per item, not fatal.
            logger.exception(
                "%s: %s item failed: %s", COMMAND_NAME, feed, item_key(item)
            )
            outcome = FAILED
        if outcome != DEFERRED:
            self._outcomes[feed][outcome] += 1
        return outcome

    def _report(self, feed: str) -> None:
        """Print one feed's counts, on a commit run (a preview has its table)."""
        if self._commit and self._verbosity >= 1:
            counts = self._outcomes[feed]
            self.stdout.write(
                f"{feed}: "
                + ", ".join(f"{counts[o]} {o}" for o in OUTCOMES[feed])
                + ("" if self._commit else " (would be)")
            )

    def _pull_reference(
        self,
        client: FeedClient,
        feed: str,
        tombstones: list[dict[str, Any]],
        deferred: list[dict[str, Any]],
    ) -> None:
        """Apply every live item of one estate feed; set its tombstones aside.

        Args:
            client: The feed client.
            feed: ``locations``, ``passes`` or ``resorts``.
            tombstones: Filled with the feed's tombstoned items.
            deferred: Filled with items whose slug a tombstoned row holds.

        """
        apply_item = REFERENCE_APPLY[feed]

        def apply(i: dict[str, Any], **kwargs: Any) -> str:
            """Apply one item, deferring it when its slug is taken."""
            try:
                return apply_item(i, **kwargs)
            except SlugTaken:
                deferred.append(i)
                return DEFERRED

        for _page, items in self._walk(client, feed):
            for item in items:
                if feed == "locations":
                    self._note_place(item)
                if item.get("deleted_at"):
                    tombstones.append({"uuid": item["uuid"]})
                    continue
                outcome = self._record(
                    feed,
                    item,
                    lambda i: apply(i, commit=self._commit, index=self._index),
                )
                if feed == "locations" and outcome == CREATED and not self._commit:
                    self._planned.add(str(item["uuid"]))
        self._report(feed)

    def _pull_ski(self, client: FeedClient, feed: str) -> None:
        """Apply what changed in one ski or rest-zone feed since the newest row held.

        A page is applied in one go (one read of the rows it names, one
        bulk insert), after its items have been counted down.

        Args:
            client: The feed client.
            feed: ``ski-network``, ``ski-tours`` or ``rest-zones``.

        """
        since = synced_since(feed)
        for _page, items in self._walk(
            client, feed, since=since.isoformat() if since else None
        ):
            outcomes = apply_ski_items(feed, list(items), commit=self._commit)
            self._outcomes[feed].update(outcomes)
            # Nothing past a failed page: it would move "since" beyond it.
            if outcomes[SKI_FAILED]:
                break
        self._report(feed)

    def _apply_storm_grid(self, feed: str, items: Iterator[dict[str, Any]]) -> None:
        """Apply one page of grid records, hours or storms (SNOW-1657).

        Every storm the feed served joins the set reconciliation keeps, one
        that failed to apply included: a failure must not delete it here.
        An old country row (SNOW-1694) is skipped and joins nothing.

        Args:
            feed: ``grid-forecasts``, ``grid-hourly`` or ``storm-candidates``.
            items: The page's items, through the countdown.

        """
        commit = self._commit
        if feed in ("grid-forecasts", GRID_HOURLY_FEED):
            index = grid_point_index()
            apply = (
                apply_grid_forecast if feed == "grid-forecasts" else apply_grid_hourly
            )
            for item in items:
                self._record(feed, item, lambda i: apply(i, commit=commit, index=index))
            return
        for item in items:
            self._record(feed, item, lambda i: apply_storm_candidate(i, commit=commit))
            if is_legacy_candidate(item):
                continue
            try:
                self._served_storms.add(candidate_key(item))
            except KeyError, ValueError, TypeError:
                # Malformed: already counted failed, and keys nothing.
                continue

    def _pull_grid_points(self, client: FeedClient) -> None:
        """Apply every storm grid point, the whole grid (SNOW-1657).

        Args:
            client: The feed client.

        """
        commit = self._commit
        for _page, items in self._walk(client, GRID_POINTS_FEED):
            for item in items:
                self._record(
                    GRID_POINTS_FEED, item, lambda i: apply_grid_point(i, commit=commit)
                )
        self._report(GRID_POINTS_FEED)

    def _pull_snow_stations(self, client: FeedClient) -> None:
        """Apply every SLF station and its latest depth (SNOW-1725).

        Args:
            client: The feed client.

        """
        commit = self._commit
        for _page, items in self._walk(client, SNOW_STATIONS_FEED):
            for item in items:
                self._record(
                    SNOW_STATIONS_FEED,
                    item,
                    lambda i: apply_snow_station(i, commit=commit),
                )
        self._report(SNOW_STATIONS_FEED)

    def _pull_fronts(
        self, client: FeedClient, *, day_from: dt.date, day_to: dt.date | None
    ) -> None:
        """Apply the run markers and the fronts, then reconcile (SNOW-1676).

        Each feed is isolated: one that cannot be read costs only itself
        and the reconcile. The reconcile runs only when both were read to
        the end, and only for the runs ``front-runs`` listed.

        Args:
            client: The feed client.
            day_from: The first run day.
            day_to: The last run day, or None for no bound.

        """
        runs: set[dt.date] = set()
        served: set[Any] = set()
        # SNOW-1703: the markers alone would list runs with no served front
        # and delete every front of them, so the reconcile needs both feeds.
        chosen = [feed for feed in FRONT_FEEDS if feed in self._feeds]
        whole = len(chosen) == len(FRONT_FEEDS)
        for feed in chosen:
            try:
                for _page, items in self._walk(
                    client,
                    feed,
                    day_from=day_from.isoformat(),
                    day_to=day_to.isoformat() if day_to else None,
                ):
                    self._apply_fronts(feed, items, runs, served)
            except FeedError as exc:
                self._could_not_read(feed, exc)
                whole = False
        if whole:
            for outcome in reconcile_fronts_from_feed(
                runs, served, commit=self._commit
            ):
                self._outcomes[FRONTS_FEED][outcome] += 1
        for feed in chosen:
            self._report(feed)

    def _apply_fronts(
        self,
        feed: str,
        items: Iterator[dict[str, Any]],
        runs: set[dt.date],
        served: set[Any],
    ) -> None:
        """Apply one page of run markers or fronts, noting what was served.

        A front that fails to apply is still served: a failure must not
        delete it here. A malformed key is counted failed and keys nothing.

        Args:
            feed: ``front-runs`` or ``fronts``.
            items: The page's items, through the countdown.
            runs: Filled with every marked run.
            served: Filled with every served front's key.

        """
        commit = self._commit
        apply = apply_front_run if feed == FRONT_RUNS_FEED else apply_front
        for item in items:
            self._record(feed, item, lambda i: apply(i, commit=commit))
            try:
                if feed == FRONT_RUNS_FEED:
                    runs.add(front_run_day(item))
                else:
                    served.add(front_key(item))
            except KeyError, ValueError, TypeError:
                # Malformed: already counted failed, and keys nothing.
                continue

    def _note_place(self, item: dict[str, Any]) -> None:
        """Remember one place's label, and whether the service buried it.

        Args:
            item: A v2 ``locations`` item, tombstone or live.

        """
        uuid = str(item["uuid"])
        self._places[uuid] = place_label(item)
        if item.get("deleted_at"):
            self._buried.add(uuid)

    def _pull_series(
        self,
        client: FeedClient,
        feed: str,
        *,
        day_from: dt.date,
        day_to: dt.date | None,
    ) -> None:
        """Apply one time-series feed's items for the window of days.

        Args:
            client: The feed client.
            feed: ``bulletins``, ``day-ratings``, ``tendencies``,
                ``weather`` or a storm-grid series.
            day_from: The first day.
            day_to: The last day, or None for no bound.

        """
        run = (
            PipelineRun.objects.create(triggered_by=COMMAND_NAME)
            if self._commit and feed == "bulletins"
            else None
        )
        if run is not None:
            run.mark_running()
        self._served_storms: set[tuple[dt.date, dt.date]] = set()
        try:
            for page, items in self._walk(
                client,
                feed,
                day_from=day_from.isoformat(),
                day_to=day_to.isoformat() if day_to else None,
            ):
                self._apply_page(feed, page, items, run)
        except FeedError as exc:
            if run is not None:
                run.mark_failed(exc)
            raise
        if run is not None:
            counts = self._outcomes[feed]
            run.mark_finished(counts[CREATED], counts[UPDATED])
        if feed == "storm-candidates":
            # Read to the end without error: the served set is whole.
            for outcome in reconcile_candidates(
                self._served_storms, commit=self._commit
            ):
                self._outcomes[feed][outcome] += 1
        self._report(feed)

    def _apply_page(
        self,
        feed: str,
        page: list[dict[str, Any]],
        items: Iterator[dict[str, Any]],
        run: PipelineRun | None,
    ) -> None:
        """Apply one page of a time series, its lookups read once.

        Args:
            feed: A name from ``SERIES_FEEDS``.
            page: The page's items, for its lookups.
            items: The same items, through the countdown.
            run: The bulletins ``PipelineRun``, when committing bulletins.

        """
        commit = self._commit
        apply_one = ITEM_APPLY.get(feed)
        if apply_one is not None:
            for item in items:
                self._record(feed, item, lambda i: apply_one(i, commit=commit))
            return
        if feed in STORM_GRID_SERIES:
            self._apply_storm_grid(feed, items)
            return
        try:
            lookups = (
                lookups_for("bulletins", page)
                if feed == "bulletins"
                else reference_weather_lookups(page, planned=self._planned)
            )
        except Exception:
            # Broad on purpose: a malformed item must cost only itself, so
            # each item then reads its own lookups.
            logger.exception("%s: %s page lookups failed", COMMAND_NAME, feed)
            lookups = None
        for item in items:
            if feed == "bulletins":
                self._record(
                    feed,
                    item,
                    lambda i: apply_bulletin(
                        i,
                        commit=commit,
                        run=run,
                        lookups=lookups or lookups_for("bulletins", [i]),
                    ),
                )
            elif str(item.get("location")) in self._buried:
                self._record(feed, item, lambda i: SKIPPED)
            else:
                self._record(
                    feed,
                    item,
                    lambda i: apply_weather(
                        i,
                        commit=commit,
                        lookups=lookups
                        or reference_weather_lookups([i], planned=self._planned),
                    ),
                )
