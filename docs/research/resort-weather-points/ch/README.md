# Switzerland — resort weather points (SNOW-1786)

How the Mid and Top points loaded by SNOW-1786 (PR #2172) were picked for the
curated Swiss resorts. The loaded result is in
`apps/locations/data/locations.tsv`, `apps/locations/data/resort_locations.tsv`
and `apps/regions/data/resorts.tsv`; the rule is in
`docs/decisions/resort-weather-points-are-spaced-by-vertical.md`.

## Sources

All public `api3.geo.admin.ch` endpoints, no key needed:

- **swissTLM3D lift lines**, layer `ch.swisstopo.swisstlm3d-uebrigerverkehr`
  (identify): every lift, drag lifts included, with both ends.
- **Federal public-transport stop register**, `ch.bav.haltestellen-oev`:
  names of cable car, gondola, chair and funicular stations.
- **swissNAMES3D** point names, for peaks and places.
- **swissALTI3D heights**, `rest/services/height` (LV95).

## How we got there

| Step | Board | What it showed |
|---|---|---|
| 1 | `boards/1-ten-resorts-mid-summit.jpg` | A first 10 well-known resorts, from the stop register |
| 2 | `boards/2-ten-resorts-laax-fixed.jpg` | Laax's top corrected to the Vorab Glacier (3,017 m). The stop register misses drag lifts, so tops came from swissTLM3D from here on |
| 3 | `boards/3-all-resorts-overview.jpg` | Every curated Swiss resort on one map |
| 4 | `boards/4-resorts-page-1.jpg` … `page-8` | Each resort close up, flagged ones first |
| 5 | `boards/5-resort-pins-to-move.jpg` | Eight pins far from the lifts; Hugo chose to move all 8 |
| 6 | `boards/6-pin-rules-a-vs-b.jpg` | Rule A (one point per height band) against rule B; Hugo chose B |

## Files

| File | What it is |
|---|---|
| `src/fetch.py` | First pass: named lift stations near each of the 10 resorts (steps 1–2). |
| `src/run.py` | First pass over every curated resort; its tile cache, height lookup and lift fetch are imported by the later scripts. |
| `src/pins.py` | Proposed pins for resorts with none, from swissNAMES3D. |
| `src/select.py` | Ski area as lifts joined within 700 m, the lift chain from the village, Top and Mid picks. |
| `src/post.py` | Applies the approved 10-resort picks and adds pin checks. |
| `src/fix.py` | Hand fixes after review (Flumserberg's top to Leist; small resorts keep their pins). |
| `src/rules.py`, `src/ruleb.py` | Rule A against rule B, then rule B applied. |
| `src/board.py`, `src/board2.py`, `src/shoot.js` | The boards (swisstopo grey basemap), screenshotted with Playwright. |
| `src/build_sheets.py` | Writes the three repo sheets from the final picks. |
| `data/lifts.json` | Every swissTLM3D lift line the scripts read (2,646), with its name, kind, out-of-service flag and geometry. |
| `data/stations.json` | The lift stations (stop register) and swissNAMES3D points the scripts read. |
| `data/heights.json` | Every swissALTI3D height looked up, keyed `easting,northing` (LV95). |
| `data/hubs.json` | Lift stations found per resort in step 1. |
| `data/pins.json` | Proposed new pins. |
| `data/final.json` | Final picks per resort, with flags and the heights used. |
| `data/all-resorts-proposed-points.csv` | The same, one row per resort. |

The input sheet is `../fr-it-at/resorts.tsv` (main `9753aeb75`), which holds
every country.

## Caveats

- The scripts are the one-off scratch work as run (paths under `/tmp/wp`,
  `/tmp/wp2`), not maintained code. They read a 112 MB response cache, which
  is not committed; `data/lifts.json`, `stations.json` and `heights.json` are
  its contents with duplicates and unused bus, train and boat stops removed.
- Boards are reduced JPEG copies of the 2× PNGs Hugo reviewed.

Data: © swisstopo, © Federal Office of Transport (opentransportdata.swiss),
used under their open terms of use.
