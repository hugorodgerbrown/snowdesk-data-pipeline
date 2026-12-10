---
name: the-storm-grid-is-not-a-location
description: Why a storm GridPoint is its own model, not a Location — narrows axiom A1; ForecastRecord for either; staging regenerates the grid
status: current
last-reviewed: 2026-12-10
---

# The storm grid is not a Location

SNOW-1641. Narrows
[`location-is-the-primitive`](location-is-the-primitive.md) and the
ontology's axiom A1.

**Decision.** The storm grid — about a thousand points of mountain terrain
at 2,000–2,500 m, roughly one per 10 km square across France, Switzerland,
Austria and Italy — is its own model, `apps.weather.models.GridPoint`
(latitude, longitude, `elevation_m`, `country`). A grid point is not a
`Location` and reaches none. Axiom A1 now reads: a Location is the
primitive for every place people go, name or save; a `GridPoint` is a
weather sampling point nobody visits.

A `ForecastRecord` belongs to exactly one of a `Location` or a
`GridPoint` (a check constraint), with one record per owner, run and day.
Only a grid record carries the wind at 700 hPa (about 3,000 m) and 250 hPa
(about 9,000 m). The grid writes no `Weather`, `SourceLocation` or
`SourceWeather` row.

**Why not a Location.** A `Location` is a place a person can reach in the
product, and everything around it assumes so:

- `Location.objects.public()` feeds the map's weather layer, the v2 data
  feed and the offline download; a thousand anonymous mountainsides would
  appear on all three.
- `mirror_reference_locations` would copy each into the weather service as
  a station and `fetch_weather` would fetch it four times a day, at 2.4
  weighted calls each, where the grid needs one fetch a day at 1.1.
- Orphan pruning (`prune_orphan_locations`) deletes an anonymous location
  nothing curated or saved points to, which is every grid point.
- Staging copies only curated locations (`CURATED_LOCATION_IDS` in
  `bin/sync-staging-data`), and a grid point is not curated.

Each of these would need an exception for "a location that is not a
place". A model of its own needs none, and nothing user-facing reads it.

**Country.** Each point carries the ISO code of the avalanche region it
falls in (`regions_for_points`, then the region's major region), so a
storm can later be counted per country. A point outside every region we
hold is still collected, with no country.

**Staging.** `weather_gridpoint` is not copied by
`bin/sync-staging-data`: it references no table the script truncates, so it
sits in neither list. Each environment runs `generate_storm_grid --commit`
once, which enqueues one `generate_grid_row_task` per latitude row of
squares (AGENTS.md command rule 7): on production the `Deploy-Step:` on the
SNOW-1641 commit, or the ops MCP server's `run_command`, since the command
only enqueues and is `mcp_runnable`; on staging from a shell after `main`
deploys, because staging's `run_command` refuses and its row tasks run
inline. Grid records live in
`weather_forecastrecord`, which the script already clears and never copies.

**Update, SNOW-1657.** Staging now gets production's grid, its live grid
records and its storm candidates from `pull_reference_data`, through the v2
feeds `grid-points`, `grid-forecasts` and `storm-candidates`, so the staff
storm page shows production's runs. Staging still runs neither
`fetch_storm_grid` nor `detect_storms`: it has no scheduler. A place's own
records are still never served.

**Consequences.**

- `fetch_storm_grid --commit` runs daily at 05:30 UTC and enqueues one
  `fetch_grid_point_task` per point on the shared `open-meteo` slot and
  breaker; `backfill_weather`'s budget (`sweep_budget(…, grid_points=…)`)
  leaves the grid its 1.1 weighted calls a point a day.
- `prune_forecast_records` already deletes by run date across every
  record, so grid records are kept a year like the resort history. Since
  SNOW-1646 only live records are: a grid point's backfilled history from
  `backfill_forecast_history` is kept for good
  ([why](backfilled-forecast-records-are-marked-and-kept.md)).
- Readers of resort history (`forecast_history`, `resort_count_points`)
  filter by location, so grid records never enter a resort count.
- The first production run should confirm `best_match` returns 700 and
  250 hPa winds across the grid; if not, `GRID_FORECAST_MODEL` becomes
  `icon_seamless`.
- Storm detection on the grid (SNOW-1642) reads these records; nothing
  else does yet.
