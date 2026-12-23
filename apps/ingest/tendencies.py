"""
apps/ingest/tendencies.py — SLF's tendency bulletin, kept apart from bulletins.

SLF publishes a tendency bulletin for each region at 16:00 with the evening
bulletin, valid from 16:00 the next day: the level it expects the day after
the one the evening bulletin forecasts. It is served only by SLF's
single-bulletin endpoint, never by the list API the bulletin walk reads
(SNOW-999). It is not a bulletin: it is stored in ``SourceTendency``, never
in ``SourceBulletin``, so nothing that rates a day or picks a day's bulletin
reads it (``docs/decisions/a-tendency-is-not-a-bulletin.md``).

  ingest_slf_tendencies(now, *, commit)
      Ask the endpoint for the bulletins in force 24 h from ``now`` — from
      any hour that lands inside the newest tendency's window — keep those
      ``is_slf_tendency`` accepts, and store each. Returns how many were
      created, updated, unchanged or failed. Asks nothing while the
      ``SLF_API_LEGACY_URL`` pin is set: that export has no tendencies.

  store_tendency(raw, *, commit)
      Write one tendency bulletin, keyed on its ``bulletinID``, only when
      its ``content_hash`` has changed, and say what it did (or would do).

  tendency_fields(raw)
      The columns a tendency bulletin's CAAML gives its row.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

from django.db import transaction
from django.utils import timezone

from apps.ingest import conf
from apps.ingest.models import SourceTendency, content_hash
from apps.ingest.normalise.day_rating import target_day_for_valid_from
from apps.ingest.normalise.fetcher_common import (
    OUTCOME_CREATED,
    OUTCOME_FAILED,
    OUTCOME_UPDATED,
)
from apps.ingest.normalise.slf import (
    is_slf_tendency,
    parse_dt,
    read_slf_tendency,
    resolve_issued_at,
)
from apps.ingest.sources import slf as slf_source
from apps.ingest.store import OUTCOME_UNCHANGED

logger = logging.getLogger(__name__)

# How far ahead of now the endpoint is asked: SLF publishes at 16:00 and a
# tendency is valid 16:00 → 16:00 the day after, so now + 24 h always falls
# inside the newest tendency's window.
TENDENCY_LOOKAHEAD = timedelta(hours=24)

# The outcomes ``ingest_slf_tendencies`` counts, in the order a run reports
# them.
TENDENCY_OUTCOMES: tuple[str, ...] = (
    OUTCOME_CREATED,
    OUTCOME_UPDATED,
    OUTCOME_UNCHANGED,
    OUTCOME_FAILED,
)


def tendency_fields(raw: dict[str, Any]) -> dict[str, Any]:
    """Return the columns a tendency bulletin gives its ``SourceTendency`` row.

    Args:
        raw: One tendency bulletin from SLF's single-bulletin endpoint.

    Returns:
        Every column but the id, the hash and ``fetched_at``.

    Raises:
        KeyError: The bulletin has no ``validTime.startTime``.
        ValueError: A timestamp does not parse.

    """
    valid_from = parse_dt(raw["validTime"]["startTime"])
    reading = read_slf_tendency(raw)
    return {
        "caaml": raw,
        "issued_at": resolve_issued_at(raw),
        "valid_from": valid_from,
        "target_date": target_day_for_valid_from(valid_from),
        "region_codes": sorted(
            {
                str(region["regionID"])
                for region in raw.get("regions") or []
                if isinstance(region, dict) and region.get("regionID")
            }
        ),
        "rating": reading.rating,
        "subdivision": reading.subdivision,
        "hazard_text": reading.hazard_text,
    }


@transaction.atomic
def store_tendency(raw: dict[str, Any], *, commit: bool = True) -> str:
    """Write one tendency bulletin, if it is new or its content has changed.

    Args:
        raw: One tendency bulletin from SLF's single-bulletin endpoint.
        commit: Write; otherwise only decide what would be written.

    Returns:
        ``created``, ``updated`` or ``unchanged``. An unchanged bulletin is
        not written, so ``updated_at`` stays put and the feed does not send
        it again.

    Raises:
        KeyError: The bulletin has no ``bulletinID`` or no
            ``validTime.startTime``.
        ValueError: A timestamp does not parse.

    """
    bulletin_id = str(raw["bulletinID"])
    digest = content_hash(raw)
    fields = tendency_fields(raw)
    row = SourceTendency.objects.filter(bulletin_id=bulletin_id).first()

    if row is not None and row.content_hash == digest:
        return OUTCOME_UNCHANGED
    outcome = OUTCOME_CREATED if row is None else OUTCOME_UPDATED
    if not commit:
        return outcome

    if row is None:
        row = SourceTendency(bulletin_id=bulletin_id)
    for name, value in fields.items():
        setattr(row, name, value)
    row.content_hash = digest
    row.fetched_at = timezone.now()
    row.save()
    logger.debug("Stored %s tendency %s", outcome, row)
    return outcome


def ingest_slf_tendencies(now: datetime, *, commit: bool) -> dict[str, int]:
    """Fetch SLF's tendency bulletins and store each one (SNOW-999).

    Args:
        now: The run's instant; the endpoint is asked for the bulletins in
            force ``TENDENCY_LOOKAHEAD`` after it.
        commit: Write; otherwise count what would be written.

    Returns:
        One count per ``TENDENCY_OUTCOMES`` entry, zeros included. A
        bulletin that cannot be read or stored is ``failed``; the others
        are still stored. All zeros when the legacy pin is set.

    Raises:
        requests.RequestException: The request failed or SLF answered
            with a non-2xx status.
        ValueError: The response is not JSON.

    """
    counts = dict.fromkeys(TENDENCY_OUTCOMES, 0)
    if conf.text("SLF_API_LEGACY_URL"):
        logger.warning(
            "SLF tendency fetch skipped: SLF_API_LEGACY_URL is set, and that "
            "export has no tendency bulletins"
        )
        return counts

    for raw in slf_source.fetch_active_bulletins(now + TENDENCY_LOOKAHEAD):
        try:
            if not is_slf_tendency(raw):
                continue
            outcome = store_tendency(raw, commit=commit)
        except Exception:
            # One unreadable bulletin fails itself, not the rest: the caller
            # sees it in the ``failed`` count and fails the run.
            logger.exception(
                "SLF tendency bulletin %s could not be stored",
                raw.get("bulletinID", "<unknown>") if isinstance(raw, dict) else raw,
            )
            outcome = OUTCOME_FAILED
        counts[outcome] += 1

    logger.info(
        "SLF tendencies%s: %s",
        "" if commit else " (dry run)",
        ", ".join(f"{name}={n}" for name, n in counts.items()),
    )
    return counts
