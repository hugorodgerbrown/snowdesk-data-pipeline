"""
scripts/front_study/export_points.py — Export the storm grid for SNOW-1675's study.

The only part of the study that needs Django. It reads every ``GridPoint``
with a country, resolves the ``MicroRegion`` holding it with
``apps.regions.services.point_match.regions_for_points``, takes the
region's climate band from ``apps.weather.services.climate_bands.band_for``
and writes ``data/grid_points.csv`` with the columns
``id,latitude,longitude,country,region_id,band``, sorted by id. A point
outside every region we hold, or in a region with no band, is written with
a blank ``region_id`` or ``band`` and counted in the log.

Run once, against a database that holds the grid and the regions::

    uv run python scripts/front_study/export_points.py

The report records the run date and the point count.
"""

from __future__ import annotations

import argparse
import csv
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Imported after the repo root joins sys.path, so the script runs from a file.
from scripts.fetch_meteofrance_archive import _bootstrap_django  # noqa: E402

logger = logging.getLogger(__name__)

OUTPUT = Path(__file__).resolve().parent / "data" / "grid_points.csv"
COLUMNS: tuple[str, ...] = (
    "id",
    "latitude",
    "longitude",
    "country",
    "region_id",
    "band",
)


def grid_rows() -> list[dict[str, object]]:
    """Return every grid point with a country as a CSV row, sorted by id.

    Needs Django set up.

    Returns:
        One ``{column: value}`` per point.

    """
    from apps.regions.services import point_match  # noqa: PLC0415 - needs Django
    from apps.weather.models import GridPoint  # noqa: PLC0415 - needs Django
    from apps.weather.services.climate_bands import band_for  # noqa: PLC0415 - kept together

    points = list(
        GridPoint.objects.exclude(country="")
        .order_by("id")
        .values_list("id", "latitude", "longitude", "country")
    )
    regions = point_match.regions_for_points(
        [(lat, lon) for _pk, lat, lon, _c in points]
    )
    rows: list[dict[str, object]] = []
    for (pk, latitude, longitude, country), region in zip(points, regions, strict=True):
        region_id = region.region_id if region is not None else ""
        rows.append(
            {
                "id": pk,
                "latitude": latitude,
                "longitude": longitude,
                "country": country,
                "region_id": region_id,
                "band": (band_for(region_id) or "") if region_id else "",
            }
        )
    unplaced = sum(1 for row in rows if not row["band"])
    if unplaced:
        logger.warning("%d of %d points have no climate band", unplaced, len(rows))
    return rows


def write(rows: Sequence[dict[str, object]], output: Path) -> None:
    """Write the rows to ``output`` as CSV.

    Args:
        rows: The points, sorted by id.
        output: The file.

    """
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main(argv: Sequence[str] | None = None) -> int:
    """Export the grid; return the exit status."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("--output", type=Path, default=OUTPUT)
    args = parser.parse_args(argv)
    _bootstrap_django()
    # The project's LOGGING replaces basicConfig; keep progress on the terminal.
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s: %(message)s"))
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    rows = grid_rows()
    if not rows:
        logger.error("No grid point has a country: is the grid in this database?")
        return 1
    write(rows, args.output)
    logger.info("Wrote %d points to %s", len(rows), args.output)
    return 0


if __name__ == "__main__":
    sys.exit(main())
