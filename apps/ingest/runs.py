"""
apps/ingest/runs.py — Walk a provider and yield what it published (SNOW-1249).

The fetch half of fetch → normalise → apply. Each provider has its own walk:
SLF pages backwards through a list API, ALBINA visits every (date, region)
slot on a CDN, and Météo-France fetches one XML document per massif — today's
from the DPBRA API, a past day's from the BRA archive on data.gouv.fr
(SNOW-1538). Each
walk is a generator, and ``fetch_bulletins`` picks one by provider. A walk
yields two kinds of item:

  NormalisedBulletin   a CAAML v6 bulletin in the window, ready to apply.
  FetchOutcome         something that is not a bulletin to apply — a slot
                       that failed, a bulletin outside the window, a
                       duplicate, a massif delegated to another body — so
                       the caller can count it the way it always has.

The walk never touches a database. Whether a bulletin already exists,
dry runs and the write itself are the caller's: ``run_slf_pipeline`` and its
two siblings in ``apps/bulletins/services/``. ``on_item`` sees each raw
bulletin at the point the provider's pipeline always exposed it to
``--stash``, and ``FetchStats`` counts the requests made, for the run's log
line.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import requests

from apps.ingest import conf
from apps.ingest.normalise.albina import albina_pdf_url
from apps.ingest.normalise.fetcher_common import OUTCOME_FAILED, OUTCOME_SKIPPED
from apps.ingest.normalise.meteofrance.identity import build_bulletin_id
from apps.ingest.normalise.meteofrance.massifs import (
    CATALOGUE_SLUG_TO_CODE,
    SLUG_TO_CODE,
    normalise_slug,
)
from apps.ingest.normalise.meteofrance.translator import (
    MeteoFranceDelegatedRegionError,
    MeteoFranceTranslationError,
    parse_dpbra_xml,
)
from apps.ingest.normalise.slf import (
    is_slf_tendency,
    resolve_issued_at,
    slf_pdf_url,
)
from apps.ingest.sources import (
    albina as albina_source,
    meteofrance as meteofrance_source,
    slf as slf_source,
)

logger = logging.getLogger(__name__)

PROVIDER_SLF = "SLF"
PROVIDER_ALBINA = "ALBINA"
PROVIDER_METEOFRANCE = "METEOFRANCE"

# Outcomes only some providers produce. The shared ones (skipped, failed)
# live in ``normalise/fetcher_common.py``.
OUTCOME_SKIPPED_NEWER = "skipped_newer"
OUTCOME_DUPLICATE = "duplicate"
OUTCOME_DELEGATED = "delegated"
# SLF's next-day tendency bulletin met in the list walk (SNOW-1436). The list
# API has not been seen to serve one; the tendency is read from SLF's
# single-bulletin endpoint into its own table instead (SNOW-999,
# ``apps.ingest.tendencies``), so this skip is the safety net that keeps one
# out of ``SourceBulletin`` should the list ever carry it.
OUTCOME_SKIPPED_TENDENCY = "skipped_tendency"
# An SLF bulletin issued before the window but within ``SLF_ORDER_SLACK`` of
# its start: not stored, and not yet a reason to stop the walk (SNOW-1567).
OUTCOME_SKIPPED_OLDER = "skipped_older"

_ONE_DAY = timedelta(days=1)

# SLF's list is only roughly newest-first: on 2026-11-26 offsets 2 to 5 read
# 23 Nov 07:00, 22 Nov 16:00, 24 Nov 16:00 and 23 Nov 16:00, an older issue
# ahead of a newer one by about a day and a half. The walk stops only at a
# bulletin issued this long before the window's start (SNOW-1567).
SLF_ORDER_SLACK = timedelta(days=2)

# Météo-France's days — the issue day an archive file is filed under, the
# day a bulletin covers, and "today" — are Paris days.
_PARIS = ZoneInfo("Europe/Paris")

OnItem = Callable[[dict[str, Any]], None]

# Given candidate bulletin ids, return those needing no fetch (stored, linked
# and applied): the caller's question, so the walk never touches a database.
HeldWithPdf = Callable[[set[str]], set[str]]

# An archive XML key: ``…/xml/{Massif name}_{YYYYMMDDHHMMSS}.xml``, the stamp
# the issue's @DATEDIFFUSION in Paris time (true of every file checked).
_XML_KEY_RE = re.compile(r"/xml/(?P<name>[^/]+)_(?P<stamp>\d{14})\.xml$")


@dataclass(frozen=True)
class NormalisedBulletin:
    """One provider bulletin, normalised to CAAML v6 and ready to apply.

    Attributes:
        bulletin_id: The provider's ``bulletinID``.
        provider: ``"SLF"``, ``"ALBINA"`` or ``"METEOFRANCE"``.
        caaml: The CAAML v6 bulletin dict.
        resolve_pdf_url: Returns the PDF the bulletin was published as. A
            callable rather than a value because Météo-France's costs a
            request to its archive, which a bulletin that is never written
            should not spend.

    """

    bulletin_id: str
    provider: str
    caaml: dict[str, Any]
    resolve_pdf_url: Callable[[], str]

    def pdf_url(self) -> str:
        """Return the bulletin's PDF URL, resolving it now."""
        return self.resolve_pdf_url()

    def to_string(self) -> str:
        """Return a short label for logs."""
        return f"{self.provider} {self.bulletin_id}"

    def __str__(self) -> str:
        """Delegate to ``to_string``."""
        return self.to_string()


@dataclass(frozen=True)
class FetchOutcome:
    """Something a walk met that is not a bulletin to apply.

    Attributes:
        kind: ``OUTCOME_FAILED`` (the caller counts it as a failed record),
            ``OUTCOME_SKIPPED``, ``OUTCOME_SKIPPED_NEWER``,
            ``OUTCOME_DUPLICATE`` or ``OUTCOME_DELEGATED``.

    """

    kind: str


@dataclass
class FetchStats:
    """What a walk spent, for the caller's log line.

    Attributes:
        requests: Requests made to the provider (pages, slots or massifs).

    """

    requests: int = 0


Item = NormalisedBulletin | FetchOutcome


class SlfConflictingBulletinIdError(Exception):
    """One SLF walk met the same ``bulletinID`` with two different contents.

    The 2026/27 export mints one bulletin per micro-region (SNOW-998), so
    SLF's ids are what keep about 149 rows per issue apart. An identical
    repeat is paging overlap and harmless; a repeat that differs — another
    region, another rating — means the id no longer names one bulletin, and
    writing either copy would silently overwrite the other. So the walk
    stops, and ``run_slf_pipeline`` records the run as failed.
    """

    def __init__(self, bulletin_id: str) -> None:
        """Name the id that was published twice with different contents."""
        super().__init__(
            f"SLF published bulletinID {bulletin_id} twice in one walk with "
            "different contents"
        )
        self.bulletin_id = bulletin_id


def _window(start: date, end: date) -> tuple[datetime, datetime]:
    """Return the UTC instants bounding ``[start, end]``, end exclusive."""
    range_start = datetime(start.year, start.month, start.day, tzinfo=UTC)
    range_end = datetime(end.year, end.month, end.day, tzinfo=UTC) + _ONE_DAY
    return range_start, range_end


def _log_unparseable(raw: dict[str, Any]) -> None:
    """Log a bulletin that could not be read, in full, before re-raising."""
    logger.exception("Error parsing bulletin data:\n%s", json.dumps(raw, indent=4))


def _fingerprint(raw: dict[str, Any]) -> str:
    """Return a digest of a bulletin's canonical JSON, keys sorted."""
    canonical = json.dumps(raw, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _slf_repeat(raw: dict[str, Any], seen: dict[str, str]) -> FetchOutcome | None:
    """Recognise a bulletin this walk has already met.

    Args:
        raw: The raw bulletin.
        seen: ``bulletinID`` → fingerprint for every bulletin met so far
            this walk; updated with this one when it is new.

    Returns:
        ``FetchOutcome(OUTCOME_DUPLICATE)`` for an identical repeat, which
        is paging overlap — SLF publishing mid-walk shifts every offset —
        or ``None`` for a bulletin met for the first time, or one with no
        id, which ``_slf_item`` rejects with its own error.

    Raises:
        SlfConflictingBulletinIdError: The id was met before with
            different contents.

    """
    bulletin_id = raw.get("bulletinID")
    if not isinstance(bulletin_id, str):
        return None
    fingerprint = _fingerprint(raw)
    previous = seen.get(bulletin_id)
    if previous is None:
        seen[bulletin_id] = fingerprint
        return None
    if previous != fingerprint:
        logger.error(
            "SLF bulletinID %s repeated with different contents:\n%s",
            bulletin_id,
            json.dumps(raw, indent=4),
        )
        raise SlfConflictingBulletinIdError(bulletin_id)
    return FetchOutcome(OUTCOME_DUPLICATE)


def _slf_item(
    raw: dict[str, Any],
    seen: dict[str, str],
    *,
    range_start: datetime,
    range_end: datetime,
) -> Item | None:
    """Decide what one SLF bulletin from a page is.

    Args:
        raw: The raw bulletin.
        seen: The walk's ``bulletinID`` → fingerprint map; see
            ``_slf_repeat``.
        range_start: Window start, inclusive.
        range_end: Window end, exclusive.

    A next-day tendency bulletin (``is_slf_tendency``) in the window is a
    ``skipped_tendency`` outcome: it writes no row, so tomorrow's forecast
    never reads as a day rating (SNOW-1436). ``on_item`` has already seen
    it, so ``--stash`` still archives it. It is the safety net only: the
    tendency is collected from SLF's single-bulletin endpoint into
    ``SourceTendency`` (SNOW-999, ``apps.ingest.tendencies``).

    A bulletin issued before the window but within ``SLF_ORDER_SLACK`` of
    its start is a ``skipped_older`` outcome rather than the end of the
    walk, because SLF's list is only roughly newest-first (SNOW-1567).

    Returns:
        The bulletin, a skipped-newer, skipped-older, duplicate or
        skipped-tendency outcome, or ``None`` once the walk is more than
        ``SLF_ORDER_SLACK`` past the start of the window and should stop.

    Raises:
        KeyError: The bulletin has no usable timestamp or id; its JSON is
            logged first.
        SlfConflictingBulletinIdError: The id was met before with
            different contents.

    """
    repeat = _slf_repeat(raw, seen)
    if repeat is not None:
        return repeat
    try:
        issued_at = resolve_issued_at(raw)
        if issued_at >= range_end:
            return FetchOutcome(OUTCOME_SKIPPED_NEWER)
        if issued_at < range_start - SLF_ORDER_SLACK:
            logger.info("Passed start boundary at %s, stopping", issued_at.isoformat())
            return None
        if issued_at < range_start:
            return FetchOutcome(OUTCOME_SKIPPED_OLDER)
        bulletin_id: str = raw["bulletinID"]
        tendency = is_slf_tendency(raw)
    except KeyError:
        _log_unparseable(raw)
        raise
    if tendency:
        logger.info(
            "Skipping SLF tendency bulletin %s for %s",
            bulletin_id,
            ", ".join(str(r.get("regionID", "")) for r in raw.get("regions") or []),
        )
        return FetchOutcome(OUTCOME_SKIPPED_TENDENCY)
    return NormalisedBulletin(bulletin_id, PROVIDER_SLF, raw, lambda: slf_pdf_url(raw))


def iter_slf(
    start: date,
    end: date,
    *,
    base_url: str | None = None,
    delay: float = 0.0,
    on_item: OnItem | None = None,
    stats: FetchStats | None = None,
) -> Iterator[Item]:
    """Page backwards through SLF's list API, yielding the window's bulletins.

    The API is roughly reverse-chronological and cannot filter by date, so
    the walk skips bulletins issued after ``end`` and stops at the first one
    issued more than ``SLF_ORDER_SLACK`` before ``start``, or at a short or
    empty page.

    A page's ``limit`` counts issues, each of which holds one bulletin per
    region (about 130 in the 2026/27 export, ~2.3 MB). The first page asks
    for ``FIRST_PAGE_SIZE`` issues and each further page doubles it, up to
    ``PAGE_SIZE``, so a routine one-day run downloads a few issues rather
    than fifty (SNOW-1567: fifty was 35 MB a run and ran the scheduler out
    of memory) while a long backfill still reaches full pages quickly.

    Args:
        start: First date to include.
        end: Last date to include.
        base_url: Override for the API base URL (see
            ``sources.slf.resolve_base_url``).
        delay: Seconds to sleep between pages.
        on_item: Called with every raw bulletin on every page, before the
            window is applied.
        stats: Counts the pages fetched.

    Yields:
        ``NormalisedBulletin`` for each bulletin in the window,
        ``FetchOutcome(OUTCOME_SKIPPED_NEWER)`` for each one after it,
        ``FetchOutcome(OUTCOME_SKIPPED_OLDER)`` for each one just before it,
        ``FetchOutcome(OUTCOME_DUPLICATE)`` for an identical repeat of one
        already met — ALBINA's precedent, applied to paging overlap — and
        ``FetchOutcome(OUTCOME_SKIPPED_TENDENCY)`` for a next-day tendency
        bulletin, which is held back (SNOW-1436).

    Raises:
        KeyError: A bulletin carries no usable timestamp; its JSON is
            logged first.
        SlfConflictingBulletinIdError: A ``bulletinID`` came back with
            different contents (SNOW-998).

    """
    range_start, range_end = _window(start, end)
    stats = stats if stats is not None else FetchStats()
    seen: dict[str, str] = {}
    offset = 0
    limit = min(slf_source.FIRST_PAGE_SIZE, slf_source.PAGE_SIZE)
    while True:
        page = slf_source.fetch_bulletin_page(
            slf_source.LANG, limit, offset, base_url=base_url
        )
        stats.requests += 1
        if not page:
            return
        for raw in page:
            if on_item is not None:
                on_item(raw)
            item = _slf_item(raw, seen, range_start=range_start, range_end=range_end)
            if item is None:
                return
            yield item
        if len(page) < limit:
            return
        offset += limit
        limit = min(limit * 2, slf_source.PAGE_SIZE)
        if delay > 0:
            time.sleep(delay)


def iter_albina(
    start: date,
    end: date,
    *,
    regions: tuple[str, ...] | None = None,
    base_url: str | None = None,
    delay: float = 0.0,
    on_item: OnItem | None = None,
    stats: FetchStats | None = None,
) -> Iterator[Item]:
    """Visit every ALBINA (date, region) slot, yielding each bulletin once.

    A bulletin covering several regions is published in each region's
    file; it is yielded the first time and counted as a duplicate after.

    The EAWS feed files a bulletin under the date it is valid for, so the
    evening bulletin issued on ``end`` for the next day sits in the file
    dated ``end + 1``. The walk visits that extra date too; the
    ``issued_at`` window still decides what is kept (SNOW-1458).

    Args:
        start: First date to visit.
        end: Last date of the window; the file for the day after is
            visited too.
        regions: ALBINA region codes; ``ALBINA_REGIONS`` when ``None``.
        base_url: Override for the CDN base URL.
        delay: Seconds to sleep between requests.
        on_item: Called once per unique bulletin, before the window is
            applied.
        stats: Counts the slots requested.

    Yields:
        ``NormalisedBulletin`` for each unique bulletin issued in the
        window; ``FetchOutcome`` for a failed slot, a bulletin with no id
        or outside the window (skipped), and a repeat (duplicate).

    """
    resolved_regions: tuple[str, ...] = (
        regions if regions is not None else conf.get("ALBINA_REGIONS", ())
    )
    range_start, range_end = _window(start, end)
    stats = stats if stats is not None else FetchStats()
    seen_ids: set[str] = set()
    current = start
    last_file_date = end + _ONE_DAY
    while current <= last_file_date:
        for region in resolved_regions:
            if delay > 0 and stats.requests > 0:
                time.sleep(delay)
            try:
                bulletins = albina_source.fetch_albina_for_date(
                    current, region, base_url=base_url
                )
            except requests.HTTPError as exc:
                logger.exception(
                    "HTTP error fetching %s / %s: %s — skipping slot",
                    current.isoformat(),
                    region,
                    exc,
                )
                stats.requests += 1
                yield FetchOutcome(OUTCOME_FAILED)
                continue
            stats.requests += 1
            for raw in bulletins:
                yield _albina_item(
                    raw,
                    region,
                    seen_ids,
                    range_start=range_start,
                    range_end=range_end,
                    on_item=on_item,
                )
        current += _ONE_DAY


def _albina_item(
    raw: dict[str, Any],
    region: str,
    seen_ids: set[str],
    *,
    range_start: datetime,
    range_end: datetime,
    on_item: OnItem | None,
) -> Item:
    """Decide what one ALBINA bulletin from one slot is.

    Args:
        raw: The raw bulletin.
        region: The slot's region code, which the PDF URL needs.
        seen_ids: Bulletin ids already yielded this walk; updated.
        range_start: Window start, inclusive.
        range_end: Window end, exclusive.
        on_item: The walk's per-bulletin callback.

    Returns:
        The bulletin, or the outcome that stands in for it.

    """
    bulletin_id: str = raw.get("bulletinID", "")
    if not bulletin_id:
        logger.warning("ALBINA bulletin with no bulletinID — skipping")
        return FetchOutcome(OUTCOME_SKIPPED)
    if bulletin_id in seen_ids:
        return FetchOutcome(OUTCOME_DUPLICATE)
    seen_ids.add(bulletin_id)
    if on_item is not None:
        on_item(raw)
    issued_at = albina_source.parse_issued_at(raw, fallback=range_start)
    if not (range_start <= issued_at < range_end):
        return FetchOutcome(OUTCOME_SKIPPED)
    return NormalisedBulletin(
        bulletin_id,
        PROVIDER_ALBINA,
        raw,
        lambda: albina_pdf_url(raw, region),
    )


def paris_today() -> date:
    """Return today's date in Paris, the day Météo-France's live API serves."""
    return datetime.now(_PARIS).date()


def _utc_today() -> date:
    """Return today's date in UTC, the command's window end."""
    return datetime.now(UTC).date()


def iter_meteofrance(
    start: date | None = None,
    end: date | None = None,
    *,
    massif_ids: tuple[int, ...] | None = None,
    base_url: str | None = None,
    delay: float = 0.0,
    on_item: OnItem | None = None,
    stats: FetchStats | None = None,
    held_with_pdf: HeldWithPdf | None = None,
) -> Iterator[Item]:
    """Walk Météo-France over ``[start, end]``: the archive, then today.

    DPBRA's live API serves only the current issue per massif, with no
    date-range API. A past day comes from the BRA archive on data.gouv.fr
    instead (SNOW-1538): each day in the window before today (Paris) is
    walked by ``_iter_meteofrance_archive_day``, and when the window
    reaches today the live walk runs after it, exactly as before. An end
    of today in UTC (the command's) counts as reaching today in Paris.

    A ``file://`` mirror stands in for the live API and has no archive, so
    with one the window is ignored and only the mirror is read, as before.
    With no window at all (``start`` and ``end`` both ``None``) the walk is
    the live one alone.

    Args:
        start: First day the bulletins must cover, inclusive.
        end: Last day, inclusive.
        massif_ids: Massifs to fetch; ``METEOFRANCE_MASSIF_IDS`` when
            ``None``.
        base_url: Override for the API base URL; a ``file://`` URL reads a
            local mirror.
        delay: Seconds to sleep between massifs and between archive files.
        on_item: Called with each translated bulletin.
        stats: Counts the massifs, listings and archive files requested.
        held_with_pdf: Says which candidate ids are already stored with a
            PDF link; their archive files are not fetched. ``None`` (as
            with ``--force``) fetches every file.

    Yields:
        ``NormalisedBulletin`` per translated bulletin; ``FetchOutcome``
        for a failed fetch (a 404 included), listing or translation, a
        massif the local mirror has no file for (skipped) and a delegated
        massif.

    """
    resolved_ids: tuple[int, ...] = (
        massif_ids if massif_ids is not None else conf.get("METEOFRANCE_MASSIF_IDS", ())
    )
    resolved_base_url = meteofrance_source.resolve_base_url(base_url)
    api_key = conf.text("METEOFRANCE_API_KEY")
    mirror = resolved_base_url.startswith("file://")
    today = paris_today()
    archive_days: list[date] = []
    live = True
    if not mirror and start is not None and end is not None:
        # The command's end is today in UTC, which until about 02:00 Paris
        # is still yesterday there; an end of today in either zone reaches
        # Paris today, so the live walk runs as it always did.
        if end >= _utc_today():
            end = max(end, today)
        day = start
        while day <= end and day < today:
            archive_days.append(day)
            day += _ONE_DAY
        live = end >= today
    # SNOW-1380: a live run without a key fails once, before any request,
    # rather than once per massif. A ``file://`` mirror needs no key and
    # makes no HTTP request, so it gets no DPBRA session either, and an
    # archive-only window needs neither.
    if live and not mirror and not api_key:
        raise RuntimeError(
            "METEOFRANCE_API_KEY must be set when base_url is not a file:// mirror."
        )
    stats = stats if stats is not None else FetchStats()
    # One shared archive session for listings, files and PDF lookups, and
    # one listing per issue day for the run (SNOW-1538).
    listings = meteofrance_source.ArchiveListings(meteofrance_source.pdf_session())
    for day in archive_days:
        yield from _iter_meteofrance_archive_day(
            day,
            listings,
            massif_ids=frozenset(resolved_ids),
            delay=delay,
            on_item=on_item,
            stats=stats,
            held_with_pdf=held_with_pdf,
        )
    if not live:
        return
    yield from _iter_meteofrance_live(
        resolved_ids,
        resolved_base_url,
        api_key,
        listings,
        delay=delay,
        on_item=on_item,
        stats=stats,
    )


def _covered_day(raw: dict[str, Any]) -> date | None:
    """Return the Paris day a translated bulletin covers, or ``None``.

    The day its ``validTime.endTime`` (@DATEVALIDITE) falls on in Paris —
    the same day the translator writes into the ``bulletinID``.

    Args:
        raw: A CAAML v6 bulletin translated from DPBRA XML.

    Returns:
        The day, or ``None`` when the end time is missing or unparseable.

    """
    end_time = (raw.get("validTime") or {}).get("endTime") or ""
    try:
        parsed = datetime.fromisoformat(end_time.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(_PARIS).date()


def _iter_meteofrance_archive_day(
    target: date,
    listings: meteofrance_source.ArchiveListings,
    *,
    massif_ids: frozenset[int],
    delay: float,
    on_item: OnItem | None,
    stats: FetchStats,
    held_with_pdf: HeldWithPdf | None = None,
) -> Iterator[Item]:
    """Walk the BRA archive for the bulletins covering one past day.

    An afternoon or evening issue covers the next day; a morning refresh
    (before noon, Paris) covers its own day. So the archive is listed at
    issue days ``target - 1`` and ``target`` (each day listed once per run,
    however many walks ask), and each ``xml/`` key whose name says it
    covers ``target`` is fetched and translated. Only bulletins that
    actually cover ``target`` and whose massif is in ``massif_ids`` are
    yielded; the rest are dropped without a count. The ids are those the
    live walk gives, since both read @DATEDIFFUSION, so a bulletin the live
    walk already stored is found again unchanged.

    Each run re-reads yesterday, so a file is not fetched when its name
    already settles it: one that covers another day, by its stamp, is
    left to that day's walk; a massif outside ``massif_ids`` is dropped;
    and an issue ``held_with_pdf`` reports fully held is skipped — one
    question per day. A blank link is fetched again, so a late PDF is still
    picked up; a name that does not parse is fetched, and a name with an
    unknown massif slug is fetched as before.

    Args:
        target: The Paris day the bulletins must cover.
        listings: The run's archive listings.
        massif_ids: The massifs to keep.
        delay: Seconds to sleep between files.
        on_item: Called with each kept bulletin.
        stats: Counts each listing made and each file requested.
        held_with_pdf: See ``iter_meteofrance``.

    Yields:
        ``NormalisedBulletin`` per kept bulletin; ``FetchOutcome`` for a
        failed listing (one per issue day), a failed file or translation
        (one per file), a delegated massif, and an issue already held
        (skipped).

    """
    candidates: dict[str, str | None] = {}
    for issue_day in (target - _ONE_DAY, target):
        keys = _list_issue_day(issue_day, listings, stats)
        if keys is None:
            if listings.first_failure(issue_day):
                yield FetchOutcome(OUTCOME_FAILED)
            continue
        candidates.update(_select_keys(keys, target, massif_ids))
    wanted = {c for c in candidates.values() if c is not None}
    held = held_with_pdf(wanted) if held_with_pdf is not None and wanted else set()
    fetched = 0
    for key, candidate in candidates.items():
        if candidate is not None and candidate in held:
            logger.debug("MeteoFrance archive file %s is already held", key)
            yield FetchOutcome(OUTCOME_SKIPPED)
            continue
        if delay > 0 and fetched > 0:
            time.sleep(delay)
        fetched += 1
        stats.requests += 1
        item = _meteofrance_archive_item(key, target, listings, massif_ids, on_item)
        if item is not None:
            yield item


def _list_issue_day(
    issue_day: date,
    listings: meteofrance_source.ArchiveListings,
    stats: FetchStats,
) -> list[str] | None:
    """List one issue day, counting the request only the first time.

    Args:
        issue_day: The Paris day to list.
        listings: The run's archive listings.
        stats: Counts the listing when one is made.

    Returns:
        The day's keys, or ``None`` when the listing failed.

    """
    if not listings.has(issue_day):
        stats.requests += 1
    try:
        return listings.keys(issue_day)
    except (
        requests.RequestException,
        meteofrance_source.ArchiveListingError,
    ) as exc:
        logger.exception(
            "Error listing the MeteoFrance archive for %s: %s", issue_day, exc
        )
        return None


def _select_keys(
    keys: list[str], target: date, massif_ids: frozenset[int]
) -> dict[str, str | None]:
    """Pick the ``xml/`` keys a walk for ``target`` must consider.

    Args:
        keys: One issue day's keys.
        target: The Paris day the walk is for.
        massif_ids: The massifs to keep.

    Returns:
        Each key to consider, with the bulletin id its name gives (``None``
        when the name does not parse or its massif slug is unknown).

    """
    selected: dict[str, str | None] = {}
    for key in keys:
        if "/xml/" not in key or not key.lower().endswith(".xml"):
            continue
        name = _archive_name(key)
        if name is None:
            selected[key] = None
            continue
        code, covers, candidate = name
        if covers != target:
            continue  # another day's issue: that day's walk reads it
        if code is not None and code not in massif_ids:
            continue  # settled by its name: no fetch
        selected[key] = candidate
    return selected


# A morning refresh is published before noon Paris and covers its own day;
# every other issue covers the next. True of all 611 files checked
# (8 to 9 h for the morning, 14 to 19 h for the rest).
_MORNING_BEFORE_HOUR = 12


def _archive_name(key: str) -> tuple[int | None, date, str | None] | None:
    """Read an archive XML key's massif, covered day and bulletin id from its name.

    Args:
        key: An ``xml/`` key.

    Returns:
        ``(massif code, covered day, bulletin id)``, the code and id
        ``None`` when the massif slug is unknown; or ``None`` when the name
        does not parse.

    """
    match = _XML_KEY_RE.search(key)
    if match is None:
        return None
    local = datetime.strptime(match["stamp"], "%Y%m%d%H%M%S").replace(tzinfo=_PARIS)
    covers = local.date()
    if local.hour >= _MORNING_BEFORE_HOUR:
        covers += _ONE_DAY
    slug = normalise_slug(match["name"])
    # The whole catalogue first; SLUG_TO_CODE adds the known misspellings.
    code = CATALOGUE_SLUG_TO_CODE.get(slug) or SLUG_TO_CODE.get(slug)
    if code is None:
        return None, covers, None
    bulletin_id = build_bulletin_id(
        f"FR-{code:02d}", covers.isoformat(), local.astimezone(UTC)
    )
    return code, covers, bulletin_id


def _meteofrance_archive_item(
    key: str,
    target: date,
    listings: meteofrance_source.ArchiveListings,
    massif_ids: frozenset[int],
    on_item: OnItem | None,
) -> Item | None:
    """Fetch and translate one archive XML, and decide whether to keep it.

    Args:
        key: The file's archive key.
        target: The Paris day a kept bulletin must cover.
        listings: The run's archive listings, for the PDF lookup.
        massif_ids: The massifs to keep.
        on_item: The walk's per-bulletin callback.

    Returns:
        The bulletin, the outcome that stands in for it, or ``None`` for a
        bulletin dropped as outside the day or the massif set.

    """
    try:
        xml_bytes = meteofrance_source.fetch_archive_file(key, listings.session)
    except requests.RequestException as exc:
        logger.exception("Error fetching MeteoFrance archive file %s: %s", key, exc)
        return FetchOutcome(OUTCOME_FAILED)
    try:
        raw = parse_dpbra_xml(xml_bytes)
    except MeteoFranceDelegatedRegionError as exc:
        logger.info("MeteoFrance archive file %s is delegated — skipping: %s", key, exc)
        return FetchOutcome(OUTCOME_DELEGATED)
    except MeteoFranceTranslationError as exc:
        logger.exception(
            "Translation error for MeteoFrance archive file %s: %s", key, exc
        )
        return FetchOutcome(OUTCOME_FAILED)
    massif_id = (raw.get("customData") or {}).get("MF", {}).get("mfInternalId")
    if massif_id not in massif_ids or _covered_day(raw) != target:
        logger.debug("MeteoFrance archive file %s is outside the walk — dropped", key)
        return None
    if on_item is not None:
        on_item(raw)
    return NormalisedBulletin(
        raw.get("bulletinID", ""),
        PROVIDER_METEOFRANCE,
        raw,
        lambda: meteofrance_source.bulletin_pdf_url(raw, listings),
    )


def _iter_meteofrance_live(
    resolved_ids: tuple[int, ...],
    resolved_base_url: str,
    api_key: str,
    listings: meteofrance_source.ArchiveListings,
    *,
    delay: float,
    on_item: OnItem | None,
    stats: FetchStats,
) -> Iterator[Item]:
    """Fetch and translate today's DPBRA bulletin for each massif.

    Args:
        resolved_ids: Massifs to fetch.
        resolved_base_url: The API base URL, or a ``file://`` mirror.
        api_key: The APIM key; checked by the caller.
        listings: The run's archive listings, for the PDF lookup.
        delay: Seconds to sleep between massifs.
        on_item: Called with each translated bulletin.
        stats: Counts the massifs requested.

    Yields:
        What ``_meteofrance_item`` makes of each massif.

    """
    dpbra: requests.Session | None = None
    if not resolved_base_url.startswith("file://"):
        # One keep-alive connection for the whole walk (SNOW-1380).
        dpbra = meteofrance_source.dpbra_session(api_key)
    try:
        for i, massif_id in enumerate(resolved_ids):
            if delay > 0 and i > 0:
                time.sleep(delay)
            yield _meteofrance_item(
                massif_id,
                resolved_base_url,
                api_key,
                listings,
                dpbra=dpbra,
                on_item=on_item,
            )
            stats.requests += 1
    finally:
        # The DPBRA session is used only inside the walk; release its
        # connection when the walk ends, however it ends. The archive
        # session stays open: a bulletin's PDF URL resolves lazily, later.
        if dpbra is not None:
            dpbra.close()


def _meteofrance_item(
    massif_id: int,
    base_url: str,
    api_key: str,
    listings: meteofrance_source.ArchiveListings,
    *,
    dpbra: requests.Session | None,
    on_item: OnItem | None,
) -> Item:
    """Fetch and translate one massif's bulletin.

    A failed request — a refused connection, a timeout or an HTTP error —
    is this massif's failure alone: it returns ``OUTCOME_FAILED`` and the
    walk moves on to the next massif (SNOW-1380).

    Args:
        massif_id: The Météo-France massif id.
        base_url: The resolved API or mirror base URL.
        api_key: The APIM key.
        listings: The run's archive listings, for the PDF lookup.
        dpbra: The run's DPBRA session; ``None`` for a ``file://`` mirror.
        on_item: The walk's per-bulletin callback.

    Returns:
        The bulletin, or the outcome that stands in for it.

    """
    try:
        xml_bytes = meteofrance_source.fetch_meteofrance_bulletin(
            massif_id, base_url, api_key, session=dpbra
        )
    except requests.RequestException as exc:
        logger.exception("Error fetching MeteoFrance massif %d: %s", massif_id, exc)
        return FetchOutcome(OUTCOME_FAILED)
    if xml_bytes is None:
        # Only a ``file://`` mirror with no file for this massif; the live
        # API raises on a 404 (SNOW-1534).
        logger.info("No mirror file for MeteoFrance massif %d", massif_id)
        return FetchOutcome(OUTCOME_SKIPPED)
    try:
        raw = parse_dpbra_xml(xml_bytes)
    except MeteoFranceDelegatedRegionError as exc:
        logger.info("MeteoFrance massif %d is delegated — skipping: %s", massif_id, exc)
        return FetchOutcome(OUTCOME_DELEGATED)
    except MeteoFranceTranslationError as exc:
        logger.exception(
            "Translation error for MeteoFrance massif %d: %s", massif_id, exc
        )
        return FetchOutcome(OUTCOME_FAILED)
    if on_item is not None:
        on_item(raw)
    return NormalisedBulletin(
        raw.get("bulletinID", ""),
        PROVIDER_METEOFRANCE,
        raw,
        lambda: meteofrance_source.bulletin_pdf_url(raw, listings),
    )


def fetch_bulletins(
    provider: str,
    start: date,
    end: date,
    *,
    base_url: str | None = None,
    delay: float = 0.0,
    on_item: OnItem | None = None,
    stats: FetchStats | None = None,
    regions: tuple[str, ...] | None = None,
    massif_ids: tuple[int, ...] | None = None,
    held_with_pdf: HeldWithPdf | None = None,
) -> Iterator[Item]:
    """Walk one provider over ``[start, end]``.

    Args:
        provider: ``"SLF"``, ``"ALBINA"`` or ``"METEOFRANCE"``.
        start: First date to include. For Météo-France, the first day the
            bulletins cover: a past day is read from the BRA archive.
        end: Last date to include.
        base_url: Override for the provider's base URL.
        delay: Seconds to sleep between requests.
        on_item: Called with each raw bulletin; see the provider's walk for
            exactly when.
        stats: Counts the requests made.
        regions: ALBINA only — region codes to visit.
        massif_ids: Météo-France only — massifs to fetch.
        held_with_pdf: Météo-France only — says which archive issues are
            already stored with a PDF link, so they are not fetched.

    Returns:
        The provider's walk, as a generator of bulletins and outcomes.

    Raises:
        ValueError: ``provider`` is not one of the three.

    """
    common: dict[str, Any] = {
        "base_url": base_url,
        "delay": delay,
        "on_item": on_item,
        "stats": stats,
    }
    if provider == PROVIDER_SLF:
        return iter_slf(start, end, **common)
    if provider == PROVIDER_ALBINA:
        return iter_albina(start, end, regions=regions, **common)
    if provider == PROVIDER_METEOFRANCE:
        return iter_meteofrance(
            start, end, massif_ids=massif_ids, held_with_pdf=held_with_pdf, **common
        )
    raise ValueError(f"Unknown provider {provider!r}")
