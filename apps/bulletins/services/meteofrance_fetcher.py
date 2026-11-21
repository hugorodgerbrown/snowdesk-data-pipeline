"""
apps/bulletins/services/meteofrance_fetcher.py — The Météo-France pipeline, app side.

Since SNOW-1249 the walk — one DPBRA XML document per configured massif from
the Météo-France APIM, translated to CAAML v6, with a 404 or a delegated
massif (e.g. Andorre / massif 71) a clean skip, and a ``file://`` base URL
read from a local mirror so a keyless session can run it — is
``apps.ingest.public.fetch_bulletins("METEOFRANCE", …)``. A past day in the
window is read from the BRA archive on data.gouv.fr instead (SNOW-1538). This
module
decides what to do with each bulletin it yields and records the run.

``run_meteofrance_pipeline``, ``latest_meteofrance_date``, and
``meteofrance_stash_writer`` are the public entry points that the management
command wires up via the ``BulletinSource`` registry.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from django.conf import settings

from apps.bulletins.models import Bulletin, PipelineRun
from apps.bulletins.services.apply import (
    UnknownRegionError,
    apply_bulletin,
    count_outcome,
)
from apps.ingest.public import (
    OUTCOME_CREATED,
    OUTCOME_DELEGATED,
    OUTCOME_FAILED,
    OUTCOME_SKIPPED,
    OUTCOME_UNCHANGED,
    OUTCOME_UPDATED,
    PROVIDER_METEOFRANCE,
    FetchOutcome,
    FetchStats,
    NormalisedBulletin,
    SourceBulletin,
    fetch_bulletins,
    source_bulletin_exists,
    write_ndjson_archive,
)

logger = logging.getLogger(__name__)

# Météo-France's days are Paris days.
_PARIS = ZoneInfo("Europe/Paris")


def run_meteofrance_pipeline(
    start: date,
    end: date,
    triggered_by: str = "unknown",
    dry_run: bool = False,
    force: bool = False,
    base_url: str | None = None,
    on_fetched: Callable[[dict[str, Any]], None] | None = None,
    delay: float = 0.0,
    massif_ids: tuple[int, ...] | None = None,
) -> PipelineRun:
    """
    Orchestrate a MeteoFrance bulletin ingest over ``[start, end]``.

    DPBRA's live API serves only the current issue per massif. Each day of
    the window before today (Paris) is read from the BRA archive on
    data.gouv.fr instead — the issues published the afternoon before it
    and its own morning refresh — and
    a window reaching today fetches the live issue as well (SNOW-1538). A
    ``file://`` mirror has no archive: it is read alone, whatever the
    window.

    Args:
        start: First day the bulletins cover (inclusive).
        end: Last day the bulletins cover (inclusive).
        triggered_by: Human-readable label for who/what triggered the run.
        dry_run: If ``True``, fetch and translate but do not write to the DB.
        force: If ``True``, upsert bulletins that already exist in the DB.
        base_url: Override for the API base URL. ``None`` defers to
            ``settings.METEOFRANCE_API_BASE_URL``. The mirror setting is
            only used when ``fetch_bulletins --local-mirror`` forwards it
            explicitly; it is never picked up by default.
        on_fetched: Optional per-bulletin callback invoked for each
            successfully translated dict, before dry-run / upsert decisions.
            The ``--stash`` flag wires this to a list collector.
        delay: Seconds to sleep between successive API requests.
        massif_ids: Override the massif ID set. Falls back to
            ``settings.METEOFRANCE_MASSIF_IDS``.

    Returns:
        The completed (or failed) ``PipelineRun`` instance.

    """
    resolved_massif_ids: tuple[int, ...] = (
        massif_ids
        if massif_ids is not None
        else getattr(settings, "METEOFRANCE_MASSIF_IDS", ())
    )

    run = PipelineRun.objects.create(triggered_by=triggered_by)
    run.mark_running()

    counts: dict[str, int] = {
        OUTCOME_CREATED: 0,
        OUTCOME_UPDATED: 0,
        OUTCOME_SKIPPED: 0,
        OUTCOME_DELEGATED: 0,
        OUTCOME_FAILED: 0,
    }
    stats = FetchStats()

    try:
        logger.info(
            "MeteoFrance pipeline run %s: %d massifs force=%s dry_run=%s",
            run.pk,
            len(resolved_massif_ids),
            force,
            dry_run,
        )
        for item in fetch_bulletins(
            PROVIDER_METEOFRANCE,
            start,
            end,
            massif_ids=resolved_massif_ids,
            base_url=base_url,
            delay=delay,
            on_item=on_fetched,
            stats=stats,
            # An archive issue already stored with its PDF is not fetched
            # again; --force fetches every one (SNOW-1538).
            held_with_pdf=None if force else held_and_applied,
        ):
            if isinstance(item, FetchOutcome):
                count_outcome(item, run, counts)
                continue
            counts[_process_bulletin(item, run, dry_run=dry_run, force=force)] += 1

    except Exception as exc:
        run.mark_failed(exc)
        return run

    logger.info(
        "MeteoFrance pipeline run %s finished: %d requests, "
        "%d created, %d updated, %d skipped, %d delegated, %d failed",
        run.pk,
        stats.requests,
        counts[OUTCOME_CREATED],
        counts[OUTCOME_UPDATED],
        counts[OUTCOME_SKIPPED],
        counts[OUTCOME_DELEGATED],
        counts[OUTCOME_FAILED],
    )

    if dry_run:
        run.mark_finished(0, 0)
        # Not stored: what the dry run would have done, for the command's
        # report (SNOW-1538).
        run.dry_run_counts = dict(counts)
    else:
        run.mark_finished(counts[OUTCOME_CREATED], counts[OUTCOME_UPDATED])

    return run


def _process_bulletin(
    record: NormalisedBulletin,
    run: PipelineRun,
    *,
    dry_run: bool,
    force: bool,
) -> str:
    """
    Decide what to do with one translated Météo-France bulletin.

    The archive PDF is looked up only when the bulletin is written — it
    costs a request to the BRA archive.

    Args:
        record: The bulletin.
        run: The active ``PipelineRun`` (updated on failure).
        dry_run: When ``True``, count without writing: ``"skipped"`` for a
            bulletin ingest already holds, else ``"created"`` (SNOW-1538).
        force: When ``True``, upsert even if the bulletin already exists.

    Returns:
        ``"created"``, ``"updated"``, ``"skipped"`` or ``"failed"``.

    """
    bulletin_id = record.bulletin_id
    if dry_run:
        if source_bulletin_exists(bulletin_id):
            logger.info("[dry-run] MeteoFrance %s is already stored", bulletin_id)
            return OUTCOME_SKIPPED
        logger.info("[dry-run] Would store MeteoFrance %s", bulletin_id)
        return OUTCOME_CREATED

    try:
        outcome = apply_bulletin(record, run, force=force)
    except UnknownRegionError as exc:
        logger.exception(
            "Unknown region for MeteoFrance bulletin %s: %s", bulletin_id, exc
        )
        run.records_failed += 1
        run.save(update_fields=["records_failed"])
        return OUTCOME_FAILED
    except Exception as exc:
        logger.exception(
            "Failed to upsert MeteoFrance bulletin %s: %s", bulletin_id, exc
        )
        run.records_failed += 1
        run.save(update_fields=["records_failed"])
        return OUTCOME_FAILED

    return OUTCOME_SKIPPED if outcome == OUTCOME_UNCHANGED else outcome


def held_and_applied(bulletin_ids: set[str]) -> set[str]:
    """Return which archive issues need no fetch: stored and applied in full.

    An id counts only when ingest holds it with a PDF link and ``Bulletin``
    holds the same content hash and link — what ``apply_feed_item`` would
    call unchanged. A stored bulletin whose apply failed, or whose link has
    not reached ``Bulletin``, is fetched again, so ``apply_bulletin``
    retries it (SNOW-1538). Two queries per archive day.

    Args:
        bulletin_ids: Candidate ids the archive walk read from file names.

    Returns:
        The ids to skip.

    """
    stored = {
        bulletin_id: (digest, pdf_url)
        for bulletin_id, digest, pdf_url in SourceBulletin.objects.filter(
            bulletin_id__in=bulletin_ids
        )
        .exclude(pdf_url="")
        .values_list("bulletin_id", "content_hash", "pdf_url")
    }
    if not stored:
        return set()
    applied = {
        bulletin_id: (digest, pdf_url)
        for bulletin_id, digest, pdf_url in Bulletin.objects.filter(
            bulletin_id__in=stored
        ).values_list("bulletin_id", "content_hash", "pdf_url")
    }
    return {bid for bid, state in stored.items() if applied.get(bid) == state}


# ---------------------------------------------------------------------------
# Latest-date helper (used by the management command default start-date)
# ---------------------------------------------------------------------------


def latest_meteofrance_date() -> date | None:
    """
    Return the Météo-France resume day: the latest valid_from day, up to yesterday.

    Filters on the ``source`` column (``Bulletin.Source.METEOFRANCE``) — mirrors
    the approach used in ``latest_albina_date()``. Provenance is an ingest
    fact set by ``upsert_bulletin`` regardless of whether the render model
    built successfully, so this no longer depends on
    ``render_model["source"]`` at all (SNOW-582).

    Used by the management command to derive the default ``--start-date``
    (resume from where the last run left off). The day is capped at
    yesterday in Paris (SNOW-1538): an issue's archive files are uploaded
    the day after, so every run re-reads the archive for yesterday, picking
    up an issue the live API replaced before a run saw it and the PDFs that
    were not there yet. Returns ``None`` when no MeteoFrance bulletins exist
    yet.

    Returns:
        The earlier of the latest ``valid_from.date()`` across all
        MeteoFrance ``Bulletin`` rows and yesterday (Paris), or ``None``
        when the table has no MeteoFrance rows.

    """
    result = (
        Bulletin.objects.filter(source=Bulletin.Source.METEOFRANCE)
        .order_by("-valid_from")
        .values_list("valid_from", flat=True)
        .first()
    )
    if result is None:
        return None
    yesterday = datetime.now(_PARIS).date() - timedelta(days=1)
    return min(result.date(), yesterday)


# ---------------------------------------------------------------------------
# Stash writer (used by the --stash flag)
# ---------------------------------------------------------------------------


def meteofrance_stash_writer(records: list[dict[str, Any]], path: Path) -> int:
    """
    Merge ``records`` into the on-disk MeteoFrance archive and return the new size.

    Delegates to ``write_ndjson_archive`` from ``fetcher_common``, which
    reads the existing archive at ``path`` (if it exists), overlays the
    supplied records (later ``bulletinID`` wins), sorts ascending by
    ``validTime.startTime``, and writes the result back atomically via a
    sibling ``.tmp`` file plus ``os.replace``.

    Args:
        records: Raw MeteoFrance CAAML dicts collected during a pipeline run.
        path: Filesystem path to the MeteoFrance archive NDJSON file.

    Returns:
        The total number of records in the archive after the merge.

    """
    return write_ndjson_archive(records, path, source_label="meteofrance")
