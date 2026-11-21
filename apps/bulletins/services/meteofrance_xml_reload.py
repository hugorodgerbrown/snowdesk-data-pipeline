"""
apps/bulletins/services/meteofrance_xml_reload.py — Reload the French season from XML.

The 2025/26 Météo-France season was loaded from BRA PDFs scraped offline
(``customData.MF.source_file`` names the PDF each row came from). Since
SNOW-1538 the pipeline reads a past day from the BRA archive's XML on
data.gouv.fr, the same document the live API serves, so the season can be
reloaded from source and the scraped rows retired (SNOW-1539). Two tasks,
each on the background runner (``db_worker`` in production; inline under
``ImmediateBackend`` in dev, test and staging), each enqueued one per unit
by a command through ``apps.core.command_tasks.enqueue_each``:

  load_meteofrance_day_task.enqueue(day)
      ``reload_meteofrance_from_xml``: run the Météo-France pipeline for one
      day, ``run_meteofrance_pipeline(day, day)``, which reads the archive
      for that day and stores and applies what it finds. Fails when the run
      failed or counted a failed record, so the command counts it.

  purge_pdf_bulletin_task.enqueue(pk, allow_orphaned_shares)
      ``purge_pdf_meteofrance_bulletins``: one PDF-scraped ``SourceBulletin``.
      Re-read it through ``pdf_derived``; find its XML sibling (same region
      code and target day, no ``source_file``, published within
      ``PAIRING_TOLERANCE``, held and applied, both rows at the current
      ``RENDER_MODEL_VERSION``, so the day ratings can be read from it);
      then, in one transaction, lock the day ratings it touches, delete it
      and its ``Bulletin``, and recompute the instance's ``RegionDayRating``
      and the service's ``SourceDayRating`` for each (region, day) it
      governed. A row with no
      sibling, or whose bulletin a ``BulletinShare`` still points at
      without ``allow_orphaned_shares``, is left as it is.

The share gate and the recompute come from the retired
``purge_legacy_meteofrance_bulletins`` (SNOW-562, retired by SNOW-1396):
``BulletinShare.bulletin`` and ``RegionDayRating.source_bulletin`` are
``SET_NULL``, so a deleted bulletin nulls them; a share link would lose its
bulletin, and a rating would point at nothing until recomputed.
"""

from __future__ import annotations

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

from django.db import transaction
from django_tasks import task

from apps.bulletins.models import Bulletin, BulletinShare, PipelineRun
from apps.bulletins.services.day_rating import (
    day_rating_pairs,
    invalidate_season_calendars,
    recompute_region_day,
)
from apps.bulletins.services.meteofrance_fetcher import run_meteofrance_pipeline

# The instance-side lock a bulletin rebuild takes, so one purge task and a
# sibling's on the same (region, day) recompute one after the other.
from apps.bulletins.services.render_rebuild import (
    _lock_region_day_ratings as lock_region_day_ratings,
)
from apps.core.command_tasks import (
    BULK_TASK_PRIORITY,
    back_off,
    backing_off,
    calls_outside,
    wait_for_slot,
)
from apps.ingest.public import (
    RENDER_MODEL_VERSION,
    SourceBulletin,
    day_pairs,
    lock_source_day_ratings,
    refresh_source_day_ratings,
)

logger = logging.getLogger(__name__)

# The days the PDF-scraped season covers: the first and last target days
# of the 2025/26 BRA PDFs that were loaded.
RELOAD_FIRST_DAY = date(2025, 11, 4)
RELOAD_LAST_DAY = date(2026, 5, 22)

# How far apart a PDF row's and its XML sibling's publication times may be.
# Both read the issue's @DATEDIFFUSION; the PDF's was scraped off the page.
PAIRING_TOLERANCE = timedelta(minutes=15)

# The slot and breaker name for the BRA archive on data.gouv.fr, the pace
# between one day's task and the next, the pause between files within a
# day, and how long a failed run keeps every later task off the archive.
METEOFRANCE_ARCHIVE = "meteofrance-archive"
RELOAD_PACE_S = 5.0
RELOAD_FILE_DELAY_S = 0.1
RELOAD_BACK_OFF_S = 300.0

TRIGGERED_BY = "reload_meteofrance_from_xml"

# What a purge task's outcome is, kept on the task result.
PURGED = "purged"
UNPAIRED = "unpaired"
SHARED = "shared"

# What the purge task, and the purge command's walk and countdown, read off
# a candidate row.
PURGE_ROW_FIELDS: tuple[str, ...] = (
    "pk",
    "bulletin_id",
    "provider",
    "caaml",
    "target_date",
    "region_codes",
)

# What day_rating_pairs and the log line read off a Bulletin.
_BULLETIN_FIELDS: tuple[str, ...] = ("pk", "bulletin_id", "valid_from", "target_date")


class MeteoFranceReloadFailed(RuntimeError):
    """A day's reload run failed or counted a failed record.

    Attributes:
        outage: The run itself failed (the walk raised), not one file or
            listing in it, so later tasks should leave the archive alone. A
            listing that fails is a failed record: the walk counts it and
            goes on, and the run finishes PARTIAL.

    """

    def __init__(self, message: str, *, outage: bool) -> None:
        """Keep the message and whether the run failed outright."""
        super().__init__(message)
        self.outage = outage


def reload_days(
    first_day: date = RELOAD_FIRST_DAY, last_day: date = RELOAD_LAST_DAY
) -> list[date]:
    """Return every day the reload walks, newest first.

    Newest first, as a bulk command streams its rows, so a run that stops
    early has reloaded the most recent days.

    Args:
        first_day: The first day, inclusive.
        last_day: The last day, inclusive.

    Returns:
        The days.

    """
    span = (last_day - first_day).days
    return [last_day - timedelta(days=offset) for offset in range(span + 1)]


def load_meteofrance_day(day: date) -> PipelineRun:
    """Run the Météo-France pipeline for one day; the load task's body.

    Args:
        day: The Paris day the bulletins cover.

    Returns:
        The finished run.

    Raises:
        MeteoFranceReloadFailed: The run failed, or counted a failed record.

    """
    run = run_meteofrance_pipeline(
        day, day, triggered_by=TRIGGERED_BY, delay=RELOAD_FILE_DELAY_S
    )
    if run.status == PipelineRun.Status.FAILED:
        raise MeteoFranceReloadFailed(
            f"Météo-France reload of {day} failed (PipelineRun #{run.pk})",
            outage=True,
        )
    if run.records_failed:
        raise MeteoFranceReloadFailed(
            f"Météo-France reload of {day} failed {run.records_failed} "
            f"record(s) (PipelineRun #{run.pk})",
            outage=False,
        )
    logger.info(
        "Météo-France reload of %s: %d created, %d updated (PipelineRun #%s)",
        day,
        run.records_created,
        run.records_updated,
        run.pk,
    )
    return run


@task(priority=BULK_TASK_PRIORITY)
def load_meteofrance_day_task(day: str) -> int | None:
    """Background worker: reload one Météo-France day from the XML archive.

    Args:
        day: The Paris day, ISO format (a task's arguments are JSON).

    Returns:
        The run's primary key, kept on the task result, or None when the
        breaker is open and the day is left for the next run.

    Raises:
        MeteoFranceReloadFailed: The run failed; when it failed outright
            the breaker is open by then.

    """
    if backing_off(METEOFRANCE_ARCHIVE):
        logger.info("Météo-France reload: backing off; %s left for the next run", day)
        return None
    wait_for_slot(METEOFRANCE_ARCHIVE, RELOAD_PACE_S)
    try:
        run = load_meteofrance_day(date.fromisoformat(day))
    except MeteoFranceReloadFailed as exc:
        if exc.outage:
            back_off(METEOFRANCE_ARCHIVE, RELOAD_BACK_OFF_S)
        raise
    return run.pk


# Each task reads the BRA archive, so enqueue_each refuses it unpaced.
calls_outside(load_meteofrance_day_task)


def _published(caaml: dict[str, Any]) -> datetime | None:
    """Return a bulletin's ``publicationTime`` as an aware datetime, or None.

    Args:
        caaml: The bulletin's CAAML.

    Returns:
        The instant, UTC when it carries no offset; None when absent or
        unparseable.

    """
    raw = caaml.get("publicationTime")
    if not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def current_bulletins(bulletin_id: str) -> Any:
    """Return the ``Bulletin`` ``bulletin_id`` when its render model is current.

    The predicate ``recompute_region_day`` qualifies a candidate by: a
    bulletin whose render-model build failed (version 0) or is outdated is
    not rated from, so a sibling like that cannot stand in for a purged row.

    Args:
        bulletin_id: The bulletin's provider id.

    Returns:
        A queryset of at most one ``Bulletin``.

    """
    return Bulletin.objects.filter(
        bulletin_id=bulletin_id, render_model_version__gte=RENDER_MODEL_VERSION
    )


def xml_sibling(row: SourceBulletin) -> str | None:
    """Return the ``bulletin_id`` of the XML bulletin that replaces ``row``.

    The sibling is a Météo-France row on the same target day covering the
    same region code, with no ``customData.MF.source_file`` (it came from
    the XML), published within ``PAIRING_TOLERANCE`` of ``row``, and
    applied as a ``Bulletin`` — so deleting ``row`` leaves the instance
    holding the replacement. Both its ``SourceBulletin`` and its
    ``Bulletin`` must carry a current render model, the predicate
    ``refresh_source_day_ratings`` and ``recompute_region_day`` rate by;
    otherwise the purge would leave the day unrated.

    Args:
        row: A PDF-scraped row, with ``caaml``, ``target_date`` and
            ``region_codes`` loaded.

    Returns:
        The sibling's id, or None when there is none.

    """
    published = _published(row.caaml)
    codes = set(row.region_codes or [])
    if published is None or not codes or row.target_date is None:
        return None
    candidates = (
        SourceBulletin.objects.filter(
            provider=SourceBulletin.Provider.METEOFRANCE,
            target_date=row.target_date,
            render_model_version__gte=RENDER_MODEL_VERSION,
        )
        .exclude(pk=row.pk)
        .exclude(caaml__customData__MF__has_key="source_file")
        .values_list("bulletin_id", "region_codes", "caaml__publicationTime")
    )
    matched: list[tuple[timedelta, str]] = []
    for bulletin_id, region_codes, publication_time in candidates:
        if not codes <= set(region_codes or []):
            continue
        other = _published({"publicationTime": publication_time})
        if other is None:
            continue
        gap = abs(other - published)
        if gap <= PAIRING_TOLERANCE:
            matched.append((gap, bulletin_id))
    for _gap, bulletin_id in sorted(matched):
        if current_bulletins(bulletin_id).exists():
            return bulletin_id
    return None


def shares_of(bulletin_id: str) -> int:
    """Return how many share links point at the bulletin ``bulletin_id``.

    Args:
        bulletin_id: The bulletin's provider id.

    Returns:
        The count of ``BulletinShare`` rows a delete would null.

    """
    return BulletinShare.objects.filter(bulletin__bulletin_id=bulletin_id).count()


def purge_one_pdf_bulletin(
    pk: int, *, allow_orphaned_shares: bool = False
) -> str | None:
    """Delete one PDF-scraped French bulletin once its XML sibling is held.

    The purge task's body. The row and its ``Bulletin`` go in one
    transaction with the recompute of every (region, day) they governed, so
    a recompute that fails rolls the delete back and the row stays a
    candidate. The sibling's ``Bulletin`` is locked in that transaction, so
    it cannot be deleted while the row it replaces goes.

    Args:
        pk: The ``SourceBulletin``'s primary key.
        allow_orphaned_shares: Delete even when a ``BulletinShare`` points
            at the bulletin, nulling its link.

    Returns:
        ``PURGED``; ``UNPAIRED`` when no XML sibling is held; ``SHARED``
        when a share holds it and that is not allowed; or None when the
        row is gone or no longer a PDF-scraped candidate.

    """
    with transaction.atomic():
        row = (
            SourceBulletin.objects.pdf_derived(RELOAD_FIRST_DAY, RELOAD_LAST_DAY)
            .select_for_update()
            .only(*PURGE_ROW_FIELDS)
            .filter(pk=pk)
            .first()
        )
        if row is None:
            logger.info("Météo-France purge: source bulletin pk=%s is gone", pk)
            return None
        sibling = xml_sibling(row)
        if sibling is None:
            logger.warning("Météo-France purge: %s has no XML sibling, kept", row)
            return UNPAIRED
        if not allow_orphaned_shares and shares_of(row.bulletin_id):
            logger.warning("Météo-France purge: %s is shared, kept", row)
            return SHARED
        # Hold the sibling's Bulletin until commit, so it cannot go while the
        # row it replaces is deleted; gone, or its render model outdated,
        # since the check means unpaired.
        if not current_bulletins(sibling).select_for_update().exists():
            logger.warning("Météo-France purge: %s lost its XML sibling, kept", row)
            return UNPAIRED
        bulletin = (
            Bulletin.objects.only(*_BULLETIN_FIELDS)
            .filter(bulletin_id=row.bulletin_id)
            .first()
        )
        # Collected before the delete: the region links cascade with it.
        instance_pairs = day_rating_pairs([bulletin]) if bulletin is not None else set()
        source_pairs = day_pairs(row)
        lock_region_day_ratings(instance_pairs)
        lock_source_day_ratings(source_pairs)
        if bulletin is not None:
            bulletin.delete()
        row.delete()
        for region, day in sorted(instance_pairs, key=lambda p: (p[0].pk, p[1])):
            # Not caught: a failure here must roll the delete back with it.
            recompute_region_day(region, day, commit=True)
        refresh_source_day_ratings(source_pairs)
        regions = list({region.pk: region for region, _day in instance_pairs}.values())
        transaction.on_commit(lambda: invalidate_season_calendars(regions))
    logger.info("Météo-France purge: %s replaced by %s", row.bulletin_id, sibling)
    return PURGED


@task(priority=BULK_TASK_PRIORITY)
def purge_pdf_bulletin_task(pk: int, allow_orphaned_shares: bool = False) -> str | None:
    """Background worker: purge one PDF-scraped French bulletin (SNOW-1539).

    Args:
        pk: The ``SourceBulletin``'s primary key.
        allow_orphaned_shares: Delete even a shared bulletin.

    Returns:
        The outcome, kept on the task result.

    """
    return purge_one_pdf_bulletin(pk, allow_orphaned_shares=allow_orphaned_shares)
