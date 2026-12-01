"""import_place_candidates — load place_candidates.tsv into the review queue.

The second half of the bulk village import (SNOW-1609). Reads
``apps/locations/data/place_candidates.tsv`` (built offline by
``build_place_candidates`` and committed) and upserts one ``PlaceCandidate``
per row, keyed by its OpenStreetMap id, so a refresh updates rather than
duplicates. Staff then review the queue from chat with the ops tools in
``apps.mcp_server.place_tools``.

**The refresh rules.**

* A new row becomes a candidate in the avalanche region ``regions_for_points``
  places it in, scored against every live resort
  (``place_candidates.match_score``): 90 or above is left out as matched,
  anything else is pending. A point in no region is skipped and counted.
* A pending (or matched) candidate takes the file's values and is scored
  again, so a resort added since moves it.
* A dropped candidate stays dropped: staff said no, and a refresh never
  brings it back.
* An approved candidate keeps its status. Its listed place takes the file's
  point (through ``Location.move_to``, which clears what the old point
  derived) and alternate names, and keeps its name, so a staff rename
  survives. A place a resort has since curated is the resort's, so only its
  alternate names are refreshed.
* Last, every pending or matched candidate the file no longer lists is
  scored again too, streamed with ``iterate_rows``.

Read-only unless ``--commit``: the run is made in one transaction and rolled
back, so a dry run's counts are exactly what a commit would do.

``mcp_runnable`` so ``run_command`` can run it on production, where the file
is deployed with the code. It does not use ``enqueue_each`` (AGENTS.md rule
7): about 1,000 rows from a committed file, no outside call, written in one
transaction that finishes in seconds.

Usage:
    # Preview (default — writes nothing).
    uv run python manage.py import_place_candidates

    # Apply it.
    uv run python manage.py import_place_candidates --commit
"""

from __future__ import annotations

import logging
from argparse import ArgumentParser
from pathlib import Path
from typing import Any

from django.core.management.base import CommandError
from django.db import transaction
from django.utils import timezone

from apps.core.command_iteration import countdown, iterate_rows
from apps.core.command_register import RegisteredCommand
from apps.locations.models import Location, PlaceCandidate
from apps.locations.services import place_candidates as pc
from apps.regions.models import MicroRegion
from apps.regions.services.point_match import regions_for_points

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "place_candidates.tsv"

# What a candidate takes from the file, whatever its status.
_FILE_FIELDS = (
    "name",
    "alt_names",
    "latitude",
    "longitude",
    "settlement",
    "qualified_by",
    "nearest_lift_name",
    "nearest_lift_m",
    "micro_region_id",
)
_SCORE_FIELDS = ("match_score", "matched_resort_id", "match_reason", "status")
_REFRESHED = (PlaceCandidate.STATUS.PENDING, PlaceCandidate.STATUS.MATCHED)
_OUTCOMES = (
    "created",
    "updated",
    "unchanged",
    "kept_dropped",
    "approved_updated",
    "approved_unchanged",
    "skipped_no_region",
    "rescored",
)


def _assign(instance: Any, values: dict[str, Any]) -> list[str]:
    """Set ``values`` on ``instance`` and return the names that changed."""
    changed = [
        name for name, value in values.items() if getattr(instance, name) != value
    ]
    for name in changed:
        setattr(instance, name, values[name])
    return changed


def _save_if_status(candidate: PlaceCandidate, status: str, changed: list[str]) -> bool:
    """Write ``changed`` only while the candidate still has the status it was read with.

    A staff review can approve or drop a candidate while an import runs. The
    write is conditional on the status the import read, so it never puts a
    reviewed candidate back to pending or matched.

    Returns:
        Whether the row was written.

    """
    values = {name: getattr(candidate, name) for name in changed}
    return bool(
        PlaceCandidate.objects.filter(pk=candidate.pk, status=status).update(
            **values, updated_at=timezone.now()
        )
    )


def _scored(match: pc.Match) -> dict[str, Any]:
    """Return a candidate's score fields for a match."""
    matched = pc.band(match.score) == "MATCHED"
    return {
        "match_score": match.score,
        "matched_resort_id": match.resort_pk,
        "match_reason": match.reason,
        "status": PlaceCandidate.STATUS.MATCHED
        if matched
        else PlaceCandidate.STATUS.PENDING,
    }


class Command(RegisteredCommand):
    """Upsert PlaceCandidate from apps/locations/data/place_candidates.tsv."""

    help = (
        "Load the place-candidate file into the review queue, keyed by OSM id: "
        "new rows are scored against the resorts, pending ones refreshed and "
        "re-scored, dropped ones left dropped, approved ones keep their name. "
        "Read-only unless --commit is passed."
    )

    # About 1,000 rows, no outside call, one transaction: seconds.
    mcp_runnable = True

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Declare command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Apply the changes. Without it the run is rolled back.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Upsert the file's candidates and re-score the rest."""
        commit: bool = options["commit"]
        verbosity: int = options["verbosity"]
        try:
            rows = pc.read_tsv(DEFAULT_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CommandError(f"{DEFAULT_PATH}: {exc}") from exc

        counts = dict.fromkeys(_OUTCOMES, 0)
        with transaction.atomic():
            self._upsert(rows, counts, verbosity)
            self._rescore_the_rest({row.osm_id for row in rows}, counts, verbosity)
            if not commit:
                transaction.set_rollback(True)

        for name, value in counts.items():
            self.tally(name, value)
        logger.info(
            "import_place_candidates: %s commit=%s",
            " ".join(f"{k}={v}" for k, v in counts.items()),
            commit,
        )
        if verbosity >= 1:
            self.stdout.write(", ".join(f"{v} {k}" for k, v in counts.items()) + ".")
            if not commit:
                self.stdout.write(
                    self.style.WARNING("Dry-run (no --commit) — nothing written.")
                )

    def _upsert(
        self, rows: list[pc.CandidateRow], counts: dict[str, int], verbosity: int
    ) -> None:
        """Create or refresh one candidate per file row."""
        resorts = pc.load_resort_refs()
        regions = regions_for_points([(row.latitude, row.longitude) for row in rows])
        # SNOW-602 exempt: the file's rows are the unit of work, so the
        # countdown counts them down; the candidates they meet are read once,
        # slim, keyed by OSM id — about 1,000 rows.
        existing = {
            candidate.osm_id: candidate
            for candidate in PlaceCandidate.objects.filter(
                osm_id__in=[row.osm_id for row in rows]
            ).only(
                "id", "osm_id", "status", "location_id", *_FILE_FIELDS, *_SCORE_FIELDS
            )
        }
        for row, region in countdown(
            self,
            zip(rows, regions, strict=True),
            total=len(rows),
            verbosity=verbosity,
            label="row(s)",
            describe=lambda pair: f"{pair[0].osm_id} {pair[0].name}",
        ):
            if region is None:
                counts["skipped_no_region"] += 1
                continue
            counts[
                self._upsert_one(row, region, existing.get(row.osm_id), resorts)
            ] += 1

    def _upsert_one(
        self,
        row: pc.CandidateRow,
        region: MicroRegion,
        candidate: PlaceCandidate | None,
        resorts: list[pc.ResortRef],
    ) -> str:
        """Apply one row and return the outcome it counts as."""
        values: dict[str, Any] = {
            "name": row.name,
            "alt_names": list(row.alt_names),
            "latitude": row.latitude,
            "longitude": row.longitude,
            "settlement": row.settlement,
            "qualified_by": row.qualified_by,
            "nearest_lift_name": row.nearest_lift_name,
            "nearest_lift_m": row.nearest_lift_m,
            "micro_region_id": region.pk,
        }
        if candidate is None:
            match = pc.match_score(
                row.name, row.alt_names, (row.latitude, row.longitude), resorts
            )
            PlaceCandidate.objects.create(osm_id=row.osm_id, **values, **_scored(match))
            return "created"
        if candidate.status == PlaceCandidate.STATUS.DROPPED:
            return "kept_dropped"
        if candidate.status == PlaceCandidate.STATUS.APPROVED:
            changed = _assign(candidate, values)
            if changed:
                candidate.save(update_fields=[*changed, "updated_at"])
            moved = self._refresh_place(candidate.location_id, row)
            return "approved_updated" if changed or moved else "approved_unchanged"
        status = candidate.status
        match = pc.match_score(
            row.name, row.alt_names, (row.latitude, row.longitude), resorts
        )
        changed = _assign(candidate, {**values, **_scored(match)})
        if not changed or not _save_if_status(candidate, status, changed):
            return "unchanged"
        return "updated"

    def _refresh_place(self, location_id: int | None, row: pc.CandidateRow) -> bool:
        """Give an approved candidate's place the file's point and alternates.

        The name is never touched: a staff rename is kept. The point moves
        through ``Location.move_to`` only while the row is still a place — a
        resort that has curated it owns its point.

        Returns:
            Whether the place changed.

        """
        if location_id is None:
            return False
        location = Location.objects.select_for_update().filter(pk=location_id).first()
        if location is None:
            return False
        fields: list[str] = []
        if location.alt_names != list(row.alt_names):
            location.alt_names = list(row.alt_names)
            fields.append("alt_names")
        if Location.objects.places().filter(pk=location.pk).exists():
            fields += location.move_to(row.latitude, row.longitude)
        if fields:
            location.save(update_fields=[*fields, "updated_at"])
        return bool(fields)

    def _rescore_the_rest(
        self, in_file: set[str], counts: dict[str, int], verbosity: int
    ) -> None:
        """Score again every pending or matched candidate the file no longer lists."""
        resorts = pc.load_resort_refs()
        queryset = (
            PlaceCandidate.objects.filter(status__in=_REFRESHED)
            .exclude(osm_id__in=in_file)
            .only(
                "id",
                "osm_id",
                "name",
                "alt_names",
                "latitude",
                "longitude",
                *_SCORE_FIELDS,
            )
        )
        for candidate in iterate_rows(
            self,
            queryset,
            verbosity=verbosity,
            describe=lambda c: f"{c.osm_id} {c.name}",
        ):
            match = pc.match_score(
                candidate.name,
                candidate.alt_names,
                (candidate.latitude, candidate.longitude),
                resorts,
            )
            status = candidate.status
            changed = _assign(candidate, _scored(match))
            if changed and _save_if_status(candidate, status, changed):
                counts["rescored"] += 1
