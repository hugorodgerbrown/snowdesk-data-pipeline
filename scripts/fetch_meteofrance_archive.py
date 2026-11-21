r"""
scripts/fetch_meteofrance_archive.py — Season fetcher for Météo-France bulletins.

Walks the open-data BRA archive on data.gouv.fr for every day of a window
and writes the Météo-France bulletins covering those days, translated from
the archive's DPBRA XML, one bare CAAML bulletin per line, to
``apps/bulletins/local_mirrors/meteofrance_archive.ndjson`` (ascending by
``validTime.startTime``, deduplicated by ``bulletinID``) — the shape of
``slf_archive.ndjson`` and ``albina_archive.ndjson`` (SNOW-1539).

The walk is ingest's own (``apps.ingest.public.fetch_bulletins``, SNOW-1538):
for each day it lists the archive's issue days before it and of it, fetches
each XML whose name says it covers the day, translates it with the DPBRA
translator, and keeps the configured massifs
(``METEOFRANCE_MASSIF_IDS``) whose bulletin covers the day — its
``validTime.endTime`` in Paris. So the file holds exactly what the pipeline
would store for those days, under the same ids. Nothing is written to the
database; the archive needs no API key.

This replaces the PDF-scraping tools under ``scripts/meteofrance-archive/``.
It is a committed one-off script, not a management command. Re-running it
overwrites the output file.

A day whose walk meets a failed listing, file or translation is walked
again, up to three times; the archive times a read out now and then. A
failure that survives the retries stops the file being written unless
``--allow-failures`` is passed. The 2025/26 season needs no such pass: the
Queyras issue of 4 December 2025 (``Queyras_20251204162000.xml``), whose
``RISQUE1="-1"`` the translator once refused, now translates to
``no_rating``.

Usage::

    uv run python scripts/fetch_meteofrance_archive.py
    uv run python scripts/fetch_meteofrance_archive.py \
        --start-date 2026-02-09 --end-date 2026-02-15 --output /tmp/week.ndjson
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Any

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = (
    REPO_ROOT / "apps" / "bulletins" / "local_mirrors" / "meteofrance_archive.ndjson"
)

# The 2025/26 season, as the XML reload covers it
# (apps/bulletins/services/meteofrance_xml_reload.py).
DEFAULT_START_DATE = date(2025, 11, 4)
DEFAULT_END_DATE = date(2026, 5, 22)

# Seconds between archive files — courteous to data.gouv.fr.
REQUEST_DELAY = 0.05

# How many times a day is walked before its failures count.
DAY_ATTEMPTS = 3


def _bootstrap_django() -> None:
    """Configure Django so ingest can read its settings.

    Adds the repository root to ``sys.path`` and calls ``django.setup()``
    under ``DJANGO_SETTINGS_MODULE`` (default
    ``config.settings.development``).

    """
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings.development")
    django.setup()
    # The project's LOGGING replaces basicConfig; keep this script's progress
    # on the terminal.
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def collect(start_date: date, end_date: date) -> tuple[list[dict[str, Any]], int]:
    """Return the bulletins covering ``[start_date, end_date]``, and the failures.

    Args:
        start_date: First covered day, inclusive.
        end_date: Last covered day, inclusive.

    Returns:
        The unique bulletins, sorted by ``validTime.startTime`` then
        ``bulletinID``; and how many listings, files or translations
        failed.

    """
    from django.conf import settings

    from apps.ingest.public import (
        OUTCOME_FAILED,
        PROVIDER_METEOFRANCE,
        FetchOutcome,
        FetchStats,
        fetch_bulletins,
    )

    stats = FetchStats()
    by_id: dict[str, dict[str, Any]] = {}
    failed = 0
    day = start_date
    # One walk per day, so progress can be told and a day can be retried;
    # each lists its two issue days again, which costs a request or two.
    while day <= end_date:
        for attempt in range(1, DAY_ATTEMPTS + 1):
            day_items: dict[str, dict[str, Any]] = {}
            day_failed = 0
            for item in fetch_bulletins(
                PROVIDER_METEOFRANCE,
                day,
                day,
                massif_ids=tuple(settings.METEOFRANCE_MASSIF_IDS),
                delay=REQUEST_DELAY,
                stats=stats,
            ):
                if isinstance(item, FetchOutcome):
                    day_failed += item.kind == OUTCOME_FAILED
                elif item.bulletin_id:
                    day_items[item.bulletin_id] = item.caaml
            if not day_failed:
                break
            # The archive times a read out now and then; the day again
            # usually lands.
            logger.warning(
                "%s: %d failure(s) on attempt %d", day.isoformat(), day_failed, attempt
            )
        failed += day_failed
        by_id.update(day_items)
        logger.info("%s: %d bulletin(s)", day.isoformat(), len(day_items))
        day += timedelta(days=1)
    logger.info("%d request(s), %d failure(s)", stats.requests, failed)
    collected = sorted(
        by_id.values(),
        key=lambda b: (
            (b.get("validTime") or {}).get("startTime") or "",
            b.get("bulletinID") or "",
        ),
    )
    return collected, failed


def write(bulletins: list[dict[str, Any]], output: Path) -> None:
    """Write ``bulletins`` to ``output`` as NDJSON, one per line, keys sorted.

    Args:
        bulletins: The bulletins.
        output: Destination path.

    """
    output.parent.mkdir(parents=True, exist_ok=True)
    tmp = output.with_suffix(output.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        for entry in bulletins:
            fh.write(json.dumps(entry, ensure_ascii=False, sort_keys=True))
            fh.write("\n")
    tmp.replace(output)
    logger.info("Wrote %d bulletin(s) to %s", len(bulletins), output)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse CLI arguments.

    Args:
        argv: Raw argument list (typically ``sys.argv[1:]``).

    Returns:
        Parsed namespace.

    """
    parser = argparse.ArgumentParser(
        description="Fetch a season of Météo-France bulletins into an NDJSON archive.",
    )
    parser.add_argument(
        "--start-date",
        type=date.fromisoformat,
        default=DEFAULT_START_DATE,
        metavar="YYYY-MM-DD",
        help=f"First covered day (default: {DEFAULT_START_DATE.isoformat()}).",
    )
    parser.add_argument(
        "--end-date",
        type=date.fromisoformat,
        default=DEFAULT_END_DATE,
        metavar="YYYY-MM-DD",
        help=f"Last covered day (default: {DEFAULT_END_DATE.isoformat()}).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Destination NDJSON path (default: {DEFAULT_OUTPUT}).",
    )
    parser.add_argument(
        "--allow-failures",
        action="store_true",
        help=(
            "Write the file even when a file still fails after its day's "
            "retries, e.g. an issue the translator refuses."
        ),
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    """Script entry point.

    Args:
        argv: Raw argument list (typically ``sys.argv[1:]``).

    Returns:
        0 on success; 1 on an argument error, or when anything still failed
        after its day's retries and ``--allow-failures`` was not passed, so
        a partial season is never written by accident.

    """
    args = _parse_args(argv)
    if args.start_date > args.end_date:
        logger.error("start-date must be on or before end-date")
        return 1
    _bootstrap_django()
    bulletins, failed = collect(args.start_date, args.end_date)
    if failed and not args.allow_failures:
        logger.error("%d failure(s); %s left as it was", failed, args.output)
        return 1
    if failed:
        logger.warning("%d failure(s) left out, as --allow-failures asks", failed)
    write(bulletins, args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
