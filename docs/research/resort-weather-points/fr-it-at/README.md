# France, Italy and Austria — proposed resort weather points

Rule B (spaced by vertical, chosen for Swiss resorts in SNOW-1786) applied to
the 124 French, Italian and Austrian resorts in the resort sheet. Built on
1 January 2027. Nothing here is loaded; it is the record of how the points
were picked.

## Files

| File | What it is |
|---|---|
| `resorts.tsv` | Input: `apps/regions/data/resorts.tsv` as at main `9753aeb75`. |
| `q.overpass` | Overpass query: every `aerialway` way within 7 km of each FR/IT/AT pin. |
| `lifts.json` | Its answer (overpass-api.de, OSM base 2027-01-01T16:58Z). |
| `qs.overpass` | Overpass query: every `aerialway=station` within 7 km of each pin. |
| `stations.json` | Its answer. |
| `heights.py` | Fetches EU-DEM 25 m heights (OpenTopoData `eudem25m`) for each lift end and pin. |
| `heights.json` | Its answer, keyed `lat,lon` (5 decimals). |
| `rule.py` | Applies the rule and writes the CSV. |
| `fr-it-at-proposed-points.csv` | One row per resort: pin, mid and summit (name, lat, lon, height), flags. |

Re-run from this folder: `python3 heights.py` (skips points already in
`heights.json`), then `python3 rule.py`.

## Method

- **Lifts**: `cable_car gondola mixed_lift chair_lift drag_lift t-bar j-bar
  platter rope_tow`, as `apps.locations.services.place_candidates.LIFT_KINDS`
  less `magic_carpet`; disused lifts dropped. The lower end of each line is its
  bottom.
- **A resort's lifts**: lifts join when any of their ends are within 400 m.
  Start from lifts whose bottom is within 2.5 km of the pin; keep the joined
  lifts with an end within 6 km of the pin.
- **Resort point**: the pin.
- **Summit**: the highest lift top, if it is 500 m or more above the pin. No
  `top_elevation_m` cap: the sheet has none for these resorts.
- **Mid**: a lift end between 2,000 and 3,000 m, at least 300 m from both the
  pin and the summit; of several, the one nearest halfway between them.
- **Names**: the nearest named OSM station within 200 m, else the lift's name
  with "(top)" or "(bottom)".
- **Flags**: pin over 1.5 km from the nearest lift bottom, pin more than 150 m
  below the lowest lift, summit over 3,500 m.

## Result

| | 3 points | 2 points | 1 point |
|---|---|---|---|
| France (43) | 29 | 14 | 0 |
| Italy (36) | 24 | 12 | 0 |
| Austria (45) | 16 | 28 | 1 |

73 mids and 119 summits. Flagged: Chamonix (Aiguille du Midi, 3,707 m),
La Grave (Girose, 3,524 m), Cervinia (summit in Switzerland, 3,775 m),
Innsbruck and Galtür (pin 2 km from the lifts).

Lift and station data © OpenStreetMap contributors, under the Open Database
Licence. Heights: EU-DEM v1.1, Copernicus Land Monitoring Service.

## After review (1 January 2027)

| File | What it is |
|---|---|
| `fr-it-at-reviewed-points.csv` | The proposal after review, as it will be loaded under SNOW-1792. |
| `board.py`, `shoot.js` | Draw the height ladders below from that CSV (paths as run, under `/tmp/fr`), screenshotted with Playwright. |
| `boards/7-france-points.jpg`, `8-italy-points.jpg`, `9-austria-points.jpg` | The boards Hugo reviewed. |

Changes from `fr-it-at-proposed-points.csv`:

- **Four mids dropped** (Kühtai, Avoriaz, La Rosière, Les Saisies). Each had
  a mid but no summit, and rule B keeps a mid only below a summit. Counts
  become France 29 / 11 / 3, Italy 24 / 12 / 0, Austria 16 / 27 / 2
  (three / two / one points).
- **Chamonix**: Hugo chose Brévent (2,525 m) as its summit for this season,
  since the Grands Montets top cable car is not due until winter 2027–28. The
  mid moves from Floria (under 300 m below Brévent) to Planpraz (2,000 m).
  Both coordinates were set by hand; check them against `stations.json` when
  loading.
- **Resolved without a change to the CSV, applied when loading**: Cervinia
  shares Zermatt's Klein Matterhorn point; La Grave keeps Girose; Innsbruck's
  pin moves to the Nordkette valley station and Galtür's to its lift bottom.
