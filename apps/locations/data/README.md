# Curated location sheets

Two tab-separated exports, reconciled into `Location` and `ResortLocation`
by `import_locations` (dry-run by default; `--commit` to apply), and the
place-candidate file (below):

| File | One row per | Keyed by |
|---|---|---|
| `locations.tsv` | a place | `uuid` |
| `resort_locations.tsv` | a resort-to-location link | `(resort_uuid, location_uuid)` |

`resort_name` and `location_name` in the links sheet are **informational
only** — they make the file readable and are never matched on.

## Why two sheets, and neither on the resort sheet

Flattening locations into resort columns (`top_name`, `top_lat`, `top_lon`)
would cap how many a resort can have and force Mont Fort to be repeated once
per resort — the duplication the model exists to remove. The links need their
own file rather than a multi-value cell for the same reason: a cell holding
`verbier:TOP;nendaz:TOP;…` is nested data in a flat medium and cannot be
sorted, filtered or diffed.

## There is no elevation column

Elevation is always derived, never supplied (`docs/locations.md`).
`fill_location_elevations` resolves it from the coordinate via Open-Meteo
(SNOW-732); `import_locations` writes every other field and leaves it null.

**That makes the elevation a check on the coordinate.** Run
`fill_location_elevations --report` after adding a row: it compares the
resolved height against the figure in the row's `note` and prints the
disagreements over 60 m. A location whose resolved height is nowhere near
the expected figure has been mis-pinned — catch it here rather than on the
resort page.

## Coverage

Swiss resorts' Mid and Top points, under the rule in
[`docs/decisions/resort-weather-points-are-spaced-by-vertical.md`](../../../docs/decisions/resort-weather-points-are-spaced-by-vertical.md)
(SNOW-1786): 141 lift stations from swisstopo's swissTLM3D lift lines, 43
of them Mids, linked to 125 resorts. A station several resorts reach is one
row with several links. Each row's `note` records the height it was picked
on (`ele=NNNN m`, swissALTI3D) and the resort point's height for each
resort it serves (`Nendaz (resort 1250 m)`);
`tests/locations/test_location_sheets.py` checks the rule against them.
Beside them are four `VILLAGE` rows (the `BASE` points of Verbier, Thyon,
Silvaplana and Sils-Maria), Mont Fort and the Schilthorn.

**These sheets do not mirror production in full.** Production also holds
points placed in the editor (Verbier's Ruinettes, Mürren's Birg) and the
SLF station points `link_snow_station_locations` makes. So load them with
`import_locations --mode add --commit`, which only creates what the
database lacks. A bare `--commit` would also delete every curated row the
sheets do not list.

The 84 OpenStreetMap `PEAK` rows the sheet held before SNOW-1786 were never
loaded and are gone: they were mountain summits (Zermatt's Wellenkuppe, for
one), not where anyone skis from. The lesson they taught stands: a point is
placed from a source, never from memory, and checked with
`fill_location_elevations --report` before it is committed. Mont Fort, pinned
from memory in the first tranche, resolved at 2302 m against an expected
3328 m.

## `place_candidates.tsv` — the bulk village import (SNOW-1609)

One row per Alpine ski village that may become a listed place, built by
`build_place_candidates` from OpenStreetMap (Overpass) and the GeoNames
dumps, and loaded into the `PlaceCandidate` review queue by
`import_place_candidates`. **Never edit it by hand**: rebuild it, and review
the diff.

| Column | Holds |
|---|---|
| `osm_id` | The OSM element, `node/123` — the upsert key |
| `name` | The OSM `name` tag |
| `latitude`, `longitude` | The OSM point, 7 decimals |
| `settlement` | `TOWN`, `VILLAGE` or `HAMLET` |
| `alt_names` | Other names, `|`-separated: OSM `alt_name` / `name:*` and the GeoNames place of the same name within about 1 km |
| `nearest_lift_name`, `nearest_lift_m` | The nearest aerialway station within 10 km, or both empty |
| `qualified_by` | Why it is a candidate: "lift within 340 m", "ski area within 1200 m", "inside a ski area", "station within 120 m" |

**The file currently holds its header row only**, so the import is a no-op.
Overpass reset the connection from the cloud session that first built it
(see `docs/environment-network-allowlist.md`); rebuild it from a machine that
reaches `overpass-api.de` with
`uv run python manage.py build_place_candidates --commit`. Why it is a
committed file:
[`docs/decisions/place-candidates-are-a-committed-file-reviewed-in-batches.md`](../../../docs/decisions/place-candidates-are-a-committed-file-reviewed-in-batches.md).
