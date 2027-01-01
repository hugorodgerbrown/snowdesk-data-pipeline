---
name: resort-weather-points-are-spaced-by-vertical
description: Resort weather points (resort point, Mid, Top) — vertical-spacing rule, swisstopo lift stations, import_resorts --mode pins, SNOW-1786
status: current
last-reviewed: 2027-01-01
---

# A resort's weather points are spaced by vertical

**Decision.** A Swiss resort gets up to three forecast points, picked from
its lift stations by one rule (SNOW-1786, Hugo, 1 January 2027):

- **The resort point, always.** It is the resort's pin, `Resort.location`,
  where the lifts start. No `BASE` `ResortLocation` is added for it:
  `_resort_forecast_points` already lets the pin stand in for Base, so a
  `BASE` row beside the pin would be a second point fetched at the same
  place. Four resorts keep the curated `BASE` villages they had before the
  rule (Verbier, Thyon, Silvaplana, Sils-Maria); for the last three the
  village is the resort point, and they get no pin.
- **Top (`TOP`, kind `PEAK`)** is the highest lift top in the resort's
  connected lifts, if it sits at least **500 m above the resort point**.
  Lifts are searched only up to the resort sheet's `top_elevation_m` plus
  100 m, which keeps a linked neighbouring area's lifts out.
- **Mid (`MID`, kind `MID`)** is a lift station between **2,000 and
  3,000 m**, at least **300 m from both** the resort point and the Top.
  Where several qualify, it is the one on the main lift line from the
  village nearest halfway up.

A point several resorts reach is one `Location` with several links (Mont
Fort, Eggishorn, Diavolezza, Vorab, Corvatsch and others).

**Why vertical, not bands.** The alternative Hugo weighed was one point per
height band: below 2,000 m, 2,000–3,000 m and above 3,000 m. It places
points by where a threshold happens to fall rather than by how much
mountain lies between them, so two points can sit a few hundred metres
apart in height and forecast the same weather, while a tall resort below
3,000 m loses its top. Spacing by vertical gives a point only where it
reads differently from the one below it, which is what a forecast is for.
It gave 43 resorts
three points, 82 two and 64 one, about 170 new points or roughly 20,000
Open-Meteo calls a month. The band rule gave 12, 94 and 83.

**Why lift stations.** A summit no lift reaches (Zermatt's Wellenkuppe,
among the 84 OpenStreetMap peaks the locations sheet held until SNOW-1786)
is not where anyone skis from. The stations come from swisstopo open data:
the swissTLM3D lift lines (`ch.swisstopo.swisstlm3d-uebrigerverkehr`,
which include drag lifts and give both ends), the federal transport stop
register (`ch.bav.haltestellen-oev`) for station names, and the swissALTI3D
terrain model for heights. Each row's `note` records the height it was
picked on (`ele=NNNN m`) and each resort's point height, so
`tests/locations/test_location_sheets.py` checks the rule on every row and
`fill_location_elevations --report` checks the coordinate.
The boards, scripts and source data behind the picks are in
[research/resort-weather-points](../research/resort-weather-points/README.md).

**Consequences.**

- A resort added later follows the same rule, with the same test.
- The storm count and powder alert read Mid, else the resort itself; Top
  is shown on the resort page but not counted
  ([weather-surfaces.md](../weather-surfaces.md)).
- Verbier and Mürren keep the points they had (Ruinettes, Mont Fort; Birg,
  Schilthorn), which predate the rule.
