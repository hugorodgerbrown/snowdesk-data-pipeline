"""
export_supported_area — write the supported area as GeoJSON (SNOW-1444).

The supported area is the ground the self-hosted 3-D elevation extract
covers: every z12 tile that touches a ``MicroRegion.boundary``, plus a
ring of one tile round each, dissolved into one Polygon or MultiPolygon
(``apps.regions.services.basemap_tiles.supported_area_tiles`` and
``tiles_to_geometry``). The ``snowdesk-tiles`` repo's ``build-dem.sh``
passes this file to ``pmtiles extract --region=``; the seasonal refresh
that uses it is in ``docs/runbooks/self-hosted-tiles.md``.

Read-only. It writes a file and changes no data, so it takes no
``--commit``; like every ``RegisteredCommand`` it records its own
``CommandRun``. The GeoJSON always goes to ``--output`` (default
``supported-area.geojson``), never to stdout, because stdout carries
``iterate_rows``' per-region progress lines and the closing summary.

By default the area also takes in **extra outlines**: ground we publish
no bulletins for but want terrain over, as vendored EAWS micro-region files
(``EXTRA_OUTLINES``). Today that is the Bavarian Alps (SNOW-1505), EAWS's
``DE-BY`` regions, from the same CC0 upstream as the AT, CH, FR and IT
files. Only current features (``end_date`` null) count, and they get the
same z12-plus-ring treatment as a region. ``--no-extra`` leaves them out.

A region with no boundary is skipped and counted. With no region boundary
at all the command writes nothing and exits non-zero, even though the
extra outlines alone would make an area: an empty database must never
write a Germany-only file.

Usage:
    uv run python manage.py export_supported_area
    uv run python manage.py export_supported_area --no-extra
    uv run python manage.py export_supported_area --output /tmp/area.geojson
"""

from __future__ import annotations

import json
import logging
from argparse import ArgumentParser
from collections.abc import Iterable, Iterator
from itertools import chain
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import CommandError

from apps.core.command_iteration import iterate_rows
from apps.core.command_register import RegisteredCommand
from apps.regions.models import MicroRegion
from apps.regions.services.basemap_tiles import (
    SUPPORTED_AREA_ZOOM,
    supported_area_tiles,
    tiles_to_geometry,
)

logger = logging.getLogger(__name__)

DEFAULT_OUTPUT = "supported-area.geojson"

EAWS_MICRO_REGIONS_DIR = (
    Path(settings.BASE_DIR) / "reference_data" / "eaws" / "micro-regions"
)

# Vendored EAWS files whose current regions join the area by default.
# Ground we hold no MicroRegion rows for, because we publish no bulletins
# there, but still want elevation and terrain over (SNOW-1505).
EXTRA_OUTLINES: tuple[str, ...] = ("DE-BY_micro-regions.geojson.json",)


def load_extra_outlines(
    names: Iterable[str] = EXTRA_OUTLINES,
    directory: Path = EAWS_MICRO_REGIONS_DIR,
) -> list[dict[str, Any]]:
    """Return the current region geometries from the vendored EAWS files.

    A feature counts only while it is current, which EAWS marks with a
    null ``end_date``; a retired outline would otherwise widen the area
    with ground the warning service no longer covers.

    Args:
        names: File names under ``directory``.
        directory: The vendored EAWS micro-regions directory.

    Returns:
        GeoJSON ``Polygon`` / ``MultiPolygon`` geometry dicts, one per
        current feature.

    """
    geometries: list[dict[str, Any]] = []
    for name in names:
        collection = json.loads((directory / name).read_text(encoding="utf-8"))
        for feature in collection["features"]:
            if feature["properties"].get("end_date") is None:
                geometries.append(feature["geometry"])
    return geometries


class Command(RegisteredCommand):
    """Write the union of region boundaries, on z12 tiles, as GeoJSON."""

    help = (
        "Write the supported area (every z12 tile touching a micro-region "
        "boundary or an extra outline, plus a one-tile ring) as GeoJSON to "
        "--output. Read-only."
    )

    def add_arguments(self, parser: ArgumentParser) -> None:
        """Register command-line arguments."""
        parser.add_argument(
            "--output",
            metavar="PATH",
            default=DEFAULT_OUTPUT,
            help=f"Where to write the GeoJSON (overwrites). Default: {DEFAULT_OUTPUT}.",
        )
        parser.add_argument(
            "--no-extra",
            action="store_true",
            dest="no_extra",
            help=(
                "Leave out the extra outlines (the Bavarian Alps), so the "
                "area is the micro-region boundaries alone."
            ),
        )

    def handle(self, *args: Any, **options: Any) -> None:
        """Collect the tiles, write the file, and report what was read."""
        verbosity: int = options["verbosity"]
        path = Path(options["output"])
        counts = {"regions_read": 0, "regions_skipped": 0}
        extras = [] if options["no_extra"] else load_extra_outlines()

        tiles = supported_area_tiles(chain(self._boundaries(counts, verbosity), extras))

        self.tally("regions_read", counts["regions_read"])
        self.tally("regions_skipped", counts["regions_skipped"])
        self.tally("extra_polygons", len(extras))
        self.tally("tiles", len(tiles))

        if not counts["regions_read"]:
            raise CommandError(
                "No micro-region has a boundary, so there is no supported "
                "area to write. Load the region fixtures first."
            )

        collection = {
            "type": "FeatureCollection",
            "features": [
                {
                    "type": "Feature",
                    "properties": {
                        "name": "Snowdesk supported area",
                        "zoom": SUPPORTED_AREA_ZOOM,
                        "tiles": len(tiles),
                        "regions": counts["regions_read"],
                        "extra_polygons": len(extras),
                    },
                    "geometry": tiles_to_geometry(tiles, SUPPORTED_AREA_ZOOM),
                }
            ],
        }
        path.write_text(json.dumps(collection), encoding="utf-8")

        logger.info(
            "export_supported_area wrote %s: regions_read=%d regions_skipped=%d "
            "extra_polygons=%d tiles=%d",
            path,
            counts["regions_read"],
            counts["regions_skipped"],
            len(extras),
            len(tiles),
        )
        if verbosity >= 1:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Wrote {len(tiles)} z{SUPPORTED_AREA_ZOOM} tiles from "
                    f"{counts['regions_read']} region(s) and "
                    f"{len(extras)} extra outline(s) to {path}; "
                    f"{counts['regions_skipped']} skipped with no boundary."
                )
            )

    def _boundaries(
        self, counts: dict[str, int], verbosity: int
    ) -> Iterator[dict[str, Any]]:
        """Yield each region's boundary, counting the regions read and skipped.

        Streams ``MicroRegion`` with ``iterate_rows``, loading only the
        fields it reads, so no region is held once its tiles are counted.

        Args:
            counts: Updated in place with ``regions_read`` and
                ``regions_skipped``.
            verbosity: Django's ``--verbosity`` level, for the progress lines.

        Yields:
            Each non-empty ``boundary`` GeoJSON geometry.

        """
        regions = MicroRegion.objects.only("pk", "region_id", "boundary")
        for region in iterate_rows(
            self,
            regions,
            verbosity=verbosity,
            describe=lambda r: r.region_id,
        ):
            if not region.boundary:
                counts["regions_skipped"] += 1
                continue
            counts["regions_read"] += 1
            yield region.boundary
