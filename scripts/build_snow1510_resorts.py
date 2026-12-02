"""Build SNOW-1510's French, Austrian and Italian resort rows and approval page.

scripts/build_snow1510_resorts.py — the rows, and the page Hugo approves
them on. The page's HTML lives in ``scripts/data/snow1510/page_template.html``.

A one-off build. It reads three inputs kept beside it in
``scripts/data/snow1510/``:

* ``at-it-fr-core-shortlist.csv`` — the 124-row core shortlist (15 Nov 2026),
  named after WePowder villages;
* ``at-it-fr-resorts.csv`` — the full 953-row list it was cut from;
* ``most-mentioned-resorts.csv`` — 171 resorts counted across 32 "best
  resorts" web lists (2 Dec 2026).

It renames shortlist rows to the resort name people use (``RENAME``), merges
two villages of one resort into one row (``MERGE``), adds every French,
Austrian or Italian resort named by three or more lists that the shortlist
misses, checks each pin falls inside its MicroRegion (from the EAWS
fixtures), then:

* appends the new rows to ``apps/regions/data/resorts.tsv`` (``--write``),
  replacing any rows an earlier run added (they carry the SNOW-1510 note);
* writes ``docs/research/2026-12-snow-1510-resort-list.html``, the approval
  page, which embeds every new row's uuid.

Run with ``uv run python scripts/build_snow1510_resorts.py`` (dry run: prints
the rows) or ``--write``. Uuids are uuid5 over the resort name and country,
so a re-run reproduces them.
"""

from __future__ import annotations

import argparse
import csv
import html
import json
import logging
import sys
import uuid
from dataclasses import dataclass
from pathlib import Path

from shapely.geometry import Point, shape

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "scripts" / "data" / "snow1510"
SHEET = ROOT / "apps" / "regions" / "data" / "resorts.tsv"
TEMPLATE = DATA / "page_template.html"
PAGE = ROOT / "docs" / "research" / "2026-12-snow-1510-resort-list.html"
FIXTURES = ROOT / "apps" / "regions" / "fixtures"
NAMESPACE = uuid.UUID("5e8b1510-0000-4000-8000-000000001510")
NOTE_PREFIX = "SNOW-1510"
MIN_MENTIONS = 3

# Shortlist name → the name people use, and an optional second name.
RENAME: dict[str, tuple[str, str]] = {
    "Tignes Le Lac": ("Tignes", ""),
    "Arc 1800": ("Les Arcs", ""),
    "Plagne Centre": ("La Plagne", ""),
    "Courchevel 1850": ("Courchevel", ""),
    "Chantemerle": ("Serre Chevalier", ""),
    "Saint Gervais les Bains": ("Saint-Gervais", "Saint-Gervais-les-Bains"),
    "Sainte-Foy en Tarentaise": ("Sainte-Foy-Tarentaise", ""),
    "Puy Saint Vincent 1600": ("Puy-Saint-Vincent", ""),
    "Vars les Claux": ("Vars", ""),
    "Risoul 1850": ("Risoul", ""),
    "St. Anton am Arlberg": ("St. Anton", "St. Anton am Arlberg"),
    "St. Christoph am Arlberg": ("St. Christoph", "St. Christoph am Arlberg"),
    "Lech am Arlberg": ("Lech", "Lech am Arlberg"),
    "Neustift": ("Neustift im Stubaital", ""),
    "Schladming am Dachstein": ("Schladming", ""),
    "Sonnenalpe Nassfeld": ("Nassfeld", ""),
    "Breuil-Cervinia": ("Cervinia", "Breuil-Cervinia"),
    "Gressoney-La-Trinité": ("Gressoney", "Gressoney-La-Trinité"),
    "Alagna - Valsesia": ("Alagna", "Alagna Valsesia"),
    "Pila 1800": ("Pila", ""),
    "Sestrière": ("Sestriere", ""),
    "Sulden (Solda)": ("Solda", "Sulden"),
    "Kurzras (Maso Corto)": ("Maso Corto", "Kurzras"),
    "Selva (Wolkenstein)": ("Selva", "Wolkenstein"),
    "Ortisei (St. Ulrich)": ("Ortisei", "St. Ulrich"),
    "Corvara (Kurfar)": ("Corvara", "Kurfar"),
    "Sexten (Sesto)": ("Sesto", "Sexten"),
}
# Shortlist rows folded into another row's resort (pinned at that row).
MERGE: dict[str, str] = {"Arc 2000": "Arc 1800"}


@dataclass
class Row:
    """One new resort row, as it goes into the sheet and onto the page."""

    country: str
    name: str
    name_alt: str
    region_id: str
    region_name: str
    latitude: float
    longitude: float
    tier: str
    source: str

    @property
    def uuid(self) -> str:
        """Return the row's stable uuid (uuid5 over country and name)."""
        return str(uuid.uuid5(NAMESPACE, f"{self.country}:{self.name}"))


def _read(name: str) -> list[dict[str, str]]:
    """Read one input CSV from the data folder.

    Args:
        name: The file name inside ``scripts/data/snow1510``.

    Returns:
        Its rows as dicts, values stripped.

    """
    with (DATA / name).open(encoding="utf-8") as fh:
        return [
            {k: (v or "").strip() for k, v in r.items()} for r in csv.DictReader(fh)
        ]


def build_rows() -> list[Row]:
    """Build the new resort rows from the three inputs.

    Returns:
        The rows, ordered by country then name.

    """
    core = _read("at-it-fr-core-shortlist.csv")
    full = {(r["country"], r["name"]): r for r in _read("at-it-fr-resorts.csv")}
    rows: list[Row] = []
    for r in core:
        if r["name"] in MERGE:
            continue
        name, alt = RENAME.get(r["name"], (r["name"], ""))
        merged = [k for k, v in MERGE.items() if v == r["name"]]
        source = "core shortlist" + (
            f" (WePowder: {r['name']}{', ' + ', '.join(merged) if merged else ''})"
            if name != r["name"] or merged
            else ""
        )
        rows.append(
            Row(
                r["country"],
                name,
                alt,
                r["region_id"],
                r["region_name"],
                float(r["lat"]),
                float(r["lon"]),
                "CORE",
                source,
            )
        )
    have = {(r.country, r.name) for r in rows}
    for m in _read("most-mentioned-resorts.csv"):
        if m["country"] not in {"FR", "AT", "IT"} or int(m["mentions"]) < MIN_MENTIONS:
            continue
        if m["status"] == "core shortlist" or (m["country"], m["name"]) in have:
            continue
        ref = full.get((m["country"], m["our_name"] or m["name"]))
        if ref is None:
            raise SystemExit(f"No coordinates for {m['name']} ({m['country']})")
        rows.append(
            Row(
                m["country"],
                m["name"],
                "",
                ref["region_id"],
                ref["region_name"],
                float(ref["lat"]),
                float(ref["lon"]),
                "STANDARD",
                f"web lists: {m['mentions']} mentions",
            )
        )
    rows.sort(key=lambda r: (r.country, r.name))
    return rows


def region_shapes() -> dict[str, object]:
    """Load every FR/AT/IT MicroRegion boundary from the EAWS fixtures.

    Returns:
        Region id → shapely geometry.

    """
    shapes: dict[str, object] = {}
    for country in ("FR", "AT", "IT"):
        for obj in json.loads((FIXTURES / f"eaws_{country}.json").read_text()):
            if obj["model"] != "regions.microregion":
                continue
            fields = obj["fields"]
            if fields.get("boundary"):
                shapes[fields["region_id"]] = shape(fields["boundary"])
    return shapes


def check_regions(rows: list[Row]) -> list[str]:
    """Return a problem line for each row whose pin is outside its region.

    Args:
        rows: The rows to check.

    Returns:
        One line per problem; empty when every pin is inside.

    """
    shapes = region_shapes()
    problems = []
    for r in rows:
        geom = shapes.get(r.region_id)
        if geom is None:
            problems.append(f"{r.name}: unknown region {r.region_id}")
        elif not geom.buffer(0.002).contains(Point(r.longitude, r.latitude)):
            inside = [
                k
                for k, g in shapes.items()
                if g.contains(Point(r.longitude, r.latitude))
            ]
            problems.append(f"{r.name}: outside {r.region_id}; inside {inside}")
    return problems


def refine_regions(rows: list[Row]) -> None:
    """Move a row named after a parent region to the child its pin falls in.

    The ALBINA fixtures hold both a parent (``AT-07-17``) and its children
    (``AT-07-17-01``). Bulletins are filed under the children, so a resort
    on the parent would show none.

    Args:
        rows: The rows to refine, changed in place.

    """
    shapes = region_shapes()
    names = _region_names()
    for r in rows:
        pt = Point(r.longitude, r.latitude)
        kids = [k for k in shapes if k.startswith(r.region_id + "-")]
        if not kids:
            continue
        inside = [k for k in kids if shapes[k].contains(pt)] or [
            min(kids, key=lambda k: shapes[k].distance(pt))  # type: ignore[attr-defined]
        ]
        logger.info("%s: %s -> %s", r.name, r.region_id, inside[0])
        r.region_id, r.region_name = inside[0], names[inside[0]]


def _region_names() -> dict[str, str]:
    """Return region id → native name for every FR/AT/IT MicroRegion.

    Returns:
        The names, from the EAWS fixtures.

    """
    out: dict[str, str] = {}
    for country in ("FR", "AT", "IT"):
        for obj in json.loads((FIXTURES / f"eaws_{country}.json").read_text()):
            if obj["model"] == "regions.microregion":
                f = obj["fields"]
                out[f["region_id"]] = f.get("name") or f.get("name_native") or ""
    return out


def write_sheet(rows: list[Row]) -> None:
    """Append the rows to the resort sheet, replacing an earlier run's rows.

    Args:
        rows: The rows to write.

    """
    with SHEET.open(encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh, delimiter="\t")
        fieldnames = list(reader.fieldnames or [])
        kept = [r for r in reader if not r.get("notes", "").startswith(NOTE_PREFIX)]
    if "curated" not in fieldnames:
        fieldnames.append("curated")
    out = kept + [
        {
            "uuid": r.uuid,
            "name": r.name,
            "kind": "RESORT",
            "tier": r.tier,
            "region": r.region_id,
            "latitude": f"{r.latitude}",
            "longitude": f"{r.longitude}",
            "name_alt": r.name_alt,
            "notes": f"{NOTE_PREFIX}: {r.source}",
            "geocode_source": "IMPORT",
            "needs_review": "true",
            "curated": "false",
        }
        for r in rows
    ]
    with SHEET.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(
            fh, fieldnames=fieldnames, delimiter="\t", lineterminator="\n", restval=""
        )
        writer.writeheader()
        writer.writerows(out)


def _rounded(geo: dict) -> dict:
    """Round a GeoJSON geometry's coordinates to 3 decimals to keep the page small.

    Args:
        geo: A Polygon or MultiPolygon mapping.

    Returns:
        The same geometry with rounded coordinates.

    """

    def ring(r: object) -> list:
        return [[round(p[0], 3), round(p[1], 3)] for p in r]  # type: ignore[attr-defined]

    if geo["type"] == "Polygon":
        return {"type": "Polygon", "coordinates": [ring(r) for r in geo["coordinates"]]}
    return {
        "type": "MultiPolygon",
        "coordinates": [[ring(r) for r in p] for p in geo["coordinates"]],
    }


def _near(geom: object, rows: list[Row]) -> bool:
    """Whether a region lies near the pins (keeps the Pyrenees and Corsica off).

    Args:
        geom: A region's shapely geometry.
        rows: The rows whose pins set the frame.

    Returns:
        True when the region's centre is within half a degree of the pins' box.

    """
    c = geom.centroid  # type: ignore[attr-defined]
    return (
        min(r.longitude for r in rows) - 0.5
        <= c.x
        <= max(r.longitude for r in rows) + 0.5
        and min(r.latitude for r in rows) - 0.5
        <= c.y
        <= max(r.latitude for r in rows) + 0.5
    )


def _alt(name_alt: str) -> str:
    """Return the table's "· other name" suffix, or nothing.

    Args:
        name_alt: The row's other name, possibly empty.

    Returns:
        An escaped HTML fragment.

    """
    return f" <span class=alt>· {html.escape(name_alt)}</span>" if name_alt else ""


def write_page(rows: list[Row]) -> None:
    """Write the approval page: a table of every row and a map of the pins.

    Args:
        rows: The rows to show.

    """
    shapes = region_shapes()
    used = {r.region_id for r in rows}
    outlines = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"used": rid in used},
                "geometry": _rounded(geom.simplify(0.004).__geo_interface__),
            }
            for rid, geom in sorted(shapes.items())
            if _near(geom, rows)
        ],
    }
    pins = [
        {"name": r.name, "lat": r.latitude, "lon": r.longitude, "country": r.country}
        for r in rows
    ]
    names = {"FR": "France", "AT": "Austria", "IT": "Italy"}
    body = "\n".join(
        f'<tr data-uuid="{r.uuid}"><td>{html.escape(r.name)}'
        f"{_alt(r.name_alt)}</td>"
        f"<td>{names[r.country]}</td><td>{html.escape(r.region_name)} "
        f"<span class=alt>{r.region_id}</span></td><td>{r.tier.title()}</td>"
        f"<td>{html.escape(r.source)}</td></tr>"
        for r in rows
    )
    counts = {c: sum(1 for r in rows if r.country == c) for c in names}
    PAGE.parent.mkdir(parents=True, exist_ok=True)
    PAGE.write_text(
        TEMPLATE.read_text(encoding="utf-8")
        .replace("{{COUNT}}", str(len(rows)))
        .replace("{{SPLIT}}", ", ".join(f"{counts[c]} in {names[c]}" for c in names))
        .replace("{{ROWS}}", body)
        .replace("{{PINS}}", json.dumps(pins, ensure_ascii=False))
        .replace("{{OUTLINES}}", json.dumps(outlines)),
        encoding="utf-8",
    )


def main() -> None:
    """Build the rows, check them, and write the sheet and page if asked."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="write sheet and page")
    args = parser.parse_args()
    rows = build_rows()
    refine_regions(rows)
    problems = check_regions(rows)
    for r in rows:
        logger.info("%s  %-28s %-12s %s", r.country, r.name, r.region_id, r.source)
    logger.info("%d rows", len(rows))
    for p in problems:
        logger.warning("REGION: %s", p)
    if problems:
        sys.exit(1)
    if args.write:
        write_sheet(rows)
        write_page(rows)
        logger.info("Wrote %s and %s", SHEET, PAGE)


if __name__ == "__main__":
    main()
