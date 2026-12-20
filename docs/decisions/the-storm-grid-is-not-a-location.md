---
name: the-storm-grid-is-not-a-location
description: Why a storm GridPoint is its own model, not a Location — axiom A1 narrowed; ForecastRecord for either; GridHourly and its copy to staging
status: current
last-reviewed: 2026-12-20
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
  leaves the grid its 1.1 weighted calls a point a day (1.3 since
  SNOW-1691, below).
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

**Addendum, SNOW-1691: the latest hours.** Each grid point now also keeps
its latest usable run hour by hour, as one `GridHourly` row (`grid_point`
unique, `forecast_on`, and `hours`, a column-oriented JSON of `time` in
ISO UTC and one list per `GridHour` variable). The request adds the
temperature at 850 hPa (about 1,500 m) and the humidity at 700 hPa (about
3,000 m), so it asks 13 variables and weighs 1.3 calls a point: about
1,001 a day over the grid, about 156 a minute at the half-second spacing.
The Previous Runs request is built from `GRID_DAILY_VARIABLES`, the
original eleven, so the backfill's requests and weights are unchanged.

- **One row per point, replaced, not pruned.** `record_grid_hours` runs in
  `fetch_grid_point_task`'s one transaction, beside `record_grid_forecast`,
  so a failed write leaves neither. Only one run's hours are ever held;
  older runs keep only their daily `ForecastRecord`s. There is no prune.
- **Freshness.** The held row is locked with `select_for_update()` and
  compared before writing. An older `forecast_on` never replaces a newer
  one; the same `forecast_on` replaces it. A first insert relies on the
  unique `grid_point`: one that loses a race raises `IntegrityError` in a
  savepoint and is retried once as the locked compare.
- **Partial replies.** A reply is complete when it holds every hour of the
  run's `GRID_FORECAST_DAYS` days (168). A partial reply never replaces a
  complete week, whatever its run, and the held row keeps its own
  `forecast_on`. With no row, or a partial one held, a same-or-newer
  partial reply is stored. An empty reply writes nothing. The daily
  records are unchanged.
- **Fed to staging since SNOW-1702** (below). As first shipped the v2
  data feed's contract sent grid points, grid records and storm
  candidates, not these hours, and staff read them only in the admin
  (`GridHourlyAdmin`, read-only).

**Update, SNOW-1702: the hours reach staging.** The staff weather page's
timeline (SNOW-1693), wind (SNOW-1695), warming wash (SNOW-1696), front
symbols and rain rings (SNOW-1697) all read `GridHourly`, so staging, fed
no hours, only ever showed the day view. `pull_reference_data` now copies
production's rows through the v2 feed `grid-hourly`, after
`grid-forecasts`, windowed by run day:

- **Trimmed to what the page reads.** An item carries the point as
  `[latitude, longitude]`, its `forecast_on`, and `hours` holding only
  `contract.GRID_HOURLY_COLUMNS`: `time`, `snowfall`, `precipitation`,
  `temperature_850hpa`, `freezing_level_height`, `wind_speed_700hpa` and
  `wind_direction_700hpa`. The client stores only those too. A page holds
  at most `FEED_GRID_HOURLY_MAX_LIMIT` rows (50), since a row is a week of
  hours.
- **The newer run wins.** A point holds one row, so an item is matched on
  its point alone and its run day is a value: the same or a newer run
  writes, an older run leaves the row as it is, as on production.
- **Coverage is reported, not enforced.** After the pull the command
  prints and tallies how many points hold the latest complete run's hours
  (`grid_hours_rows`) and how many more the timeline's `COMPLETE_SHARE`
  needs (`grid_hours_shortfall`). A shortfall alone does not fail the run.

Staging still fetches nothing and runs no detector.
