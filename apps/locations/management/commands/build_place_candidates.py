"""build_place_candidates — build place_candidates.tsv from OpenStreetMap and GeoNames.

The offline half of the bulk village import (SNOW-1609). It reads every
town, village and hamlet, aerialway and mapped ski area inside this
instance's avalanche regions from Overpass, and the alternate names from the
GeoNames per-country dumps, applies the selection rule and writes one row
per candidate to ``apps/locations/data/place_candidates.tsv``. The file is
committed, and ``import_place_candidates`` loads it on each environment:
production edits reference data from a committed file
(``docs/decisions/reference-data-has-one-source-of-truth.md``) and the ops
server's ``run_command`` takes no ``--file``, so the default path must hold
the data.

**The extent is the avalanche regions.** For each country asked for, the
builder queries Overpass by the bounding box of each ``SubRegion`` that has
micro-regions in it, tiled where a box is wider than 1°, and keeps only the
settlements ``regions_for_points`` places in one of that country's
``MicroRegion`` rows. The regions are bulletin regions, so a settlement
outside the mountains falls outside them. GeoNames is read from
``https://download.geonames.org/export/dump/<CC>.zip`` (or ``--geonames-file``)
and matched by name and proximity. Both sources are keyless.

The rules themselves — 2 km of a lift or ski area for a town or village,
500 m of a station for a hamlet, the nearest station within 10 km, the
alternate-name merge — are in ``apps.locations.services.place_candidates``.

Read-only unless ``--commit``: a bare run fetches, builds and reports what
it would write. Not ``mcp_runnable``: it calls two outside hosts for minutes
and its product is a file to commit, not a database change.

SNOW-602 exempt: no queryset loop — it reads a bounded set of region rows
once and works over fetched payloads in memory.

Usage:
    # Build all four countries and report (writes nothing).
    uv run python manage.py build_place_candidates

    # Switzerland only, written to the committed file.
    uv run python manage.py build_place_candidates --country CH --commit

    # Offline, from saved answers.
    uv run python manage.py build_place_candidates --country CH \
        --osm-file /tmp/ch.json --geonames-file /tmp/CH.zip --commit
"""

from __future__ import annotations

import json
import logging
import tempfile
import time
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from typing import Any

import requests
from django.core.management.base import CommandError
from django.db.models import Q

from apps.core.command_iteration import non_negative_float
from apps.core.command_register import RegisteredCommand
from apps.locations.services import place_candidates as pc
from apps.regions.models import MicroRegion, SubRegion
from apps.regions.services.point_match import regions_for_points

logger = logging.getLogger(__name__)

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "data" / "place_candidates.tsv"
COUNTRIES = ("CH", "FR", "AT", "IT")

OVERPASS_URL = "https://overpass-api.de/api/interpreter"
GEONAMES_URL = "https://download.geonames.org/export/dump/{country}.zip"
# A generic client name: both services ask for one, and neither for contact.
USER_AGENT = "place-candidates-builder/1.0"
_TIMEOUT_S = 240
# overpass-api.de answers 429/502/503/504 when busy, often for a minute or
# more; a tile is retried with a doubling wait before the run gives up.
_RETRY_STATUSES = frozenset({429, 502, 503, 504})
_ATTEMPTS = 5
_FIRST_WAIT_S = 15.0


def fetch_overpass(query: str) -> dict[str, Any]:
    """POST one Overpass query and return its decoded JSON.

    Args:
        query: Overpass QL.

    Returns:
        The answer.

    A busy answer (429, 502, 503, 504), a timeout or a dropped connection
    is retried up to ``_ATTEMPTS`` times, waiting 15 s, then 30 s, 60 s and
    so on. Any other error status, or an answer that is not JSON, fails at
    once.

    Raises:
        CommandError: The request failed or the answer is not JSON.

    """
    wait = _FIRST_WAIT_S
    for attempt in range(1, _ATTEMPTS + 1):
        try:
            response = requests.post(
                OVERPASS_URL,
                data={"data": query},
                headers={"User-Agent": USER_AGENT},
                timeout=_TIMEOUT_S,
            )
            if response.status_code not in _RETRY_STATUSES:
                response.raise_for_status()
                payload: dict[str, Any] = response.json()
                return payload
            failure = f"HTTP {response.status_code}"
        except (requests.ConnectionError, requests.Timeout) as exc:
            failure = str(exc)
        except (requests.RequestException, ValueError) as exc:
            raise CommandError(f"Overpass did not answer: {exc}") from exc
        if attempt == _ATTEMPTS:
            break
        logger.warning(
            "Overpass busy (%s); attempt %s of %s, retrying in %ss",
            failure,
            attempt,
            _ATTEMPTS,
            wait,
        )
        time.sleep(wait)
        wait *= 2
    raise CommandError(f"Overpass did not answer after {_ATTEMPTS} attempts: {failure}")


def download_geonames(country: str, directory: Path) -> Path:
    """Download one GeoNames per-country dump into ``directory``.

    Args:
        country: ISO alpha-2 code.
        directory: Where to put the zip.

    Returns:
        The downloaded file.

    Raises:
        CommandError: The download failed.

    """
    target = directory / f"{country}.zip"
    try:
        with requests.get(
            GEONAMES_URL.format(country=country),
            headers={"User-Agent": USER_AGENT},
            timeout=_TIMEOUT_S,
            stream=True,
        ) as response:
            response.raise_for_status()
            with target.open("wb") as handle:
                for chunk in response.iter_content(chunk_size=1 << 16):
                    handle.write(chunk)
    except requests.RequestException as exc:
        raise CommandError(f"GeoNames {country} did not download: {exc}") from exc
    return target


class Command(RegisteredCommand):
    """Build apps/locations/data/place_candidates.tsv from OSM and GeoNames."""

    help = (
        "Build the place-candidate file from Overpass (OpenStreetMap) and the "
        "GeoNames dumps, over this instance's avalanche regions: towns and "
        "villages within 2 km of a lift or ski area, hamlets within 500 m of "
        "a station. Read-only unless --commit is passed."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Declare command-line arguments."""
        parser.add_argument(
            "--commit",
            action="store_true",
            help="Write the file. Without it the command reports and writes nothing.",
        )
        parser.add_argument(
            "--country",
            action="append",
            type=str.upper,
            choices=COUNTRIES,
            help="A country to build (repeatable). Default: all four.",
        )
        parser.add_argument(
            "--osm-file",
            action="append",
            type=Path,
            help=(
                "An Overpass JSON answer to read instead of querying "
                "(repeatable). Every element in it is used."
            ),
        )
        parser.add_argument(
            "--geonames-file",
            action="append",
            type=Path,
            help=(
                "A GeoNames dump (.zip as downloaded, or .txt) to read instead "
                "of downloading (repeatable)."
            ),
        )
        parser.add_argument(
            "--output",
            type=Path,
            default=DEFAULT_PATH,
            help=f"Where --commit writes (default: {DEFAULT_PATH}).",
        )
        parser.add_argument(
            "--delay",
            type=non_negative_float,
            default=5.0,
            help="Seconds between two Overpass requests (default 5).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Build the candidates and, with ``--commit``, write the file."""
        verbosity: int = options["verbosity"]
        countries = set(options["country"] or COUNTRIES)
        regions = self._regions(countries)
        if not regions:
            named = ", ".join(sorted(countries))
            raise CommandError(f"No avalanche region with a boundary in {named}.")
        osm = self._osm(options, regions, verbosity)
        geonames = self._geonames(options, countries, verbosity)
        allowed = set(regions)

        def in_extent(points: list[pc.Point]) -> list[bool]:
            """Return whether each point is in one of the countries' regions."""
            return [
                region is not None and region.pk in allowed
                for region in regions_for_points(points)
            ]

        rows = pc.build_candidates(osm, geonames, in_extent)
        by_kind = Counter(row.settlement for row in rows)
        self.tally("settlements_read", len(osm.settlements))
        self.tally("candidates", len(rows))
        for kind in pc.SETTLEMENTS.values():
            self.tally(kind.lower(), by_kind[kind])
        if verbosity >= 1:
            self.stdout.write(
                f"{len(osm.settlements)} settlement(s), {len(osm.stations)} "
                f"station(s), {len(osm.lifts)} lift(s), {len(osm.ski_areas)} "
                f"ski area(s) and {len(geonames)} GeoNames place(s) read; "
                f"{len(rows)} candidate(s): "
                + ", ".join(
                    f"{by_kind[k]} {k.lower()}" for k in pc.SETTLEMENTS.values()
                )
                + "."
            )
        if not options["commit"]:
            self.tally("written", 0)
            if verbosity >= 1:
                self.stdout.write(
                    self.style.WARNING("Dry-run (no --commit) — nothing written.")
                )
            return
        output: Path = options["output"]
        with output.open("w", encoding="utf-8", newline="") as handle:
            written = pc.write_tsv(rows, handle)
        self.tally("written", written)
        logger.info("build_place_candidates: wrote %d row(s) to %s", written, output)
        if verbosity >= 1:
            self.stdout.write(
                self.style.SUCCESS(f"Wrote {written} row(s) to {output}.")
            )

    def _regions(self, countries: set[str]) -> dict[int, str]:
        """Return the countries' bounded micro-regions: pk to sub-region prefix."""
        match = Q()
        for country in countries:
            match |= Q(subregion__major__country__iexact=country)
        return dict(
            MicroRegion.objects.filter(match)
            .exclude(boundary__isnull=True)
            .values_list("pk", "subregion__prefix")
        )

    def _boxes(
        self, regions: dict[int, str]
    ) -> list[tuple[float, float, float, float]]:
        """Return the tiles of every sub-region the micro-regions are in."""
        boxes: list[tuple[float, float, float, float]] = []
        for prefix, bbox in (
            SubRegion.objects.filter(prefix__in=set(regions.values()))
            .order_by("prefix")
            .values_list("prefix", "bbox")
        ):
            if not bbox or len(bbox) != 4:
                logger.warning("build_place_candidates: %s has no bbox", prefix)
                continue
            west, south, east, north = (float(v) for v in bbox)
            boxes += pc.tiles((west, south, east, north))
        return boxes

    def _osm(
        self, options: dict[str, Any], regions: dict[int, str], verbosity: int
    ) -> pc.OsmData:
        """Read the Overpass answers: the files given, or one query per tile."""
        data = pc.OsmData()
        self.tally("tiles_queried", 0)
        if options["osm_file"]:
            for path in options["osm_file"]:
                data.merge(pc.parse_overpass(json.loads(path.read_text("utf-8"))))
            return data
        boxes = self._boxes(regions)
        for index, box in enumerate(boxes):
            if index and options["delay"]:
                time.sleep(options["delay"])
            if verbosity >= 1:
                self.stdout.write(f"{len(boxes) - index} tile(s) remaining {box}")
            data.merge(pc.parse_overpass(fetch_overpass(pc.overpass_query(box))))
            self.tally("tiles_queried")
        return data

    def _geonames(
        self, options: dict[str, Any], countries: set[str], verbosity: int
    ) -> list[pc.GeoName]:
        """Read the GeoNames dumps: the files given, or each country's download."""
        if options["geonames_file"]:
            return [
                place
                for path in options["geonames_file"]
                for place in pc.read_geonames_file(path, countries)
            ]
        places: list[pc.GeoName] = []
        with tempfile.TemporaryDirectory() as directory:
            for country in sorted(countries):
                if verbosity >= 1:
                    self.stdout.write(f"Downloading GeoNames {country}")
                path = download_geonames(country, Path(directory))
                places += pc.read_geonames_file(path, {country})
        return places
