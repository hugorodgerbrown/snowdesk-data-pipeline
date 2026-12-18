---
name: storm-candidates-are-detected-on-the-grid-and-linked-through-resorts
description: StormCandidate, detect_storms — steering-wind patterns, two-run confirmation, N of M resorts, same-run reconcile (areas: SNOW-1694)
status: current
last-reviewed: 2026-12-18
---

# Storm candidates are detected on the grid and linked through resorts

SNOW-1642. Builds on
[`the-storm-grid-is-not-a-location`](the-storm-grid-is-not-a-location.md)
and [`backfilled-forecast-records-are-marked-and-kept`](backfilled-forecast-records-are-marked-and-kept.md).

> **Amended by SNOW-1694**
> ([`storms-are-connected-areas-on-the-grid`](storms-are-connected-areas-on-the-grid.md)).
> Storms are found on the whole grid as connected areas of
> `STORM_AREA_POINTS` neighbouring points, not as a share of each country's
> points; a storm lists every country it covers and is keyed by (run, first
> day); the cold-front pattern is gone; resorts are counted across every
> grid country. Where this record says "per country", "breadth share" or
> "cold front", read that record instead. Confirmation, persistence and
> the same-run reconcile below are unchanged.

**Decision.** Each morning at 07:00 UTC, `detect_storms --commit` reads the
storm grid's live run for the UTC day (`ForecastRecord`, `source=LIVE`,
leads 0–4) and records, per country, each storm it finds as a
`StormCandidate`. It is a shadow run: staff see the candidates in the admin
and through the `storm_candidates` ops tool, and nothing is sent to anyone.
The alerts are SNOW-1644.

## The rules

- A grid point is **significant** on a day when its new snow is at least
  `STORM_POINT_SNOW_CM` (10 cm). A day is **stormy** in a country when the
  significant points are at least `STORM_BREADTH_SHARE` (30%) of all the
  country's grid points. A point with no country is never read.
- Storms are looked for at leads 1–4. Consecutive stormy days are one
  window. Lead 0, the run day, is read only as the freezing-level baseline.
- The **steering wind** is the speed-weighted vector mean of the 700 hPa
  wind over every significant point on every day of the window: the same
  maths as a record's own daily direction (`_wind_direction`).
- The **freezing-level drop** is the median lowest freezing level of the
  window's significant points on the day before the window, less the
  lowest of the window's daily medians over the same points. No baseline
  means no drop.
- The **pattern**: a drop of 800 m or more is a cold front, whatever the
  wind; otherwise the steering wind decides — 292.5°–22.5° Nordstau,
  247.5°–292.5° Westlage, 157.5°–247.5° Südstau, anything else other. Each
  sector is half-open.

The three thresholds are settings (python-decouple), changed without a code
change once the shadow run has shown how often 30% fires. The command's
`--breadth`, `--point-threshold` and `--threshold` override them for one run.

## Why the grid finds the storm and the resorts count it

The grid samples mountain terrain evenly, about one point per 10 km square,
so its share says how wide a storm is without weighting it towards wherever
resorts cluster. The resort count answers the question a reader asks — how
many places I might ski get 20 cm — and is counted exactly as
`forecast_history` counts it: ski resorts in the country, each at its one
point (`resort_count_points`: its Mid, else the resort itself, its Base or
pin), at `STORM_RESORT_SNOW_CM` (20 cm) on any one day of the window. M is
the resorts that have a point. The avalanche regions named are the regions
of the resorts counted, never a region centre.

## Confirmation and the previous run

A candidate is **confirmed** once two daily runs in a row have found it.
Its previous run is the day before, strictly: a run that finds nothing
leaves no row, so "the latest run with candidates" could skip a quiet day
and join two separate storms. A window carries on the previous run's
candidate whose days overlap it; no pattern match is asked for, because a
storm's label can change as the forecast sharpens. When two windows have
merged, it carries on the one sharing the most days, then the one seen
more often, then the earlier. `continues` points at it and `runs_seen` is
its count plus one.

## Each run reconciles its own

A run can be repeated the same day, by hand or by a later schedule, and a
refined forecast can split, merge or move a window. So each run and country
is reconciled as a whole, in one transaction: each window is written by
`update_or_create` on (country, run, first day) and every other candidate
of that run in that country is deleted. A later candidate whose predecessor
was deleted keeps its `runs_seen` and loses the link (`on_delete=SET_NULL`).
A dry run touches nothing and says what it would write and remove.

A run with no grid records at all is left alone: it has not landed, and an
empty forecast is not a clear sky. The command exits non-zero for it so the
worker log shows it; before `generate_storm_grid` has made the grid there
is nothing to do and it exits cleanly.

## Not done

- **No backfilled run.** A backfilled record has no freezing level and no
  700 hPa wind at leads 1–6, and its run is not a fetch day, so detection
  reads live records only.
- **No task per row.** One aggregated pass over about 740 points × 5 days
  takes seconds; the command is `mcp_runnable` and exempt from
  `iterate_rows`, as `forecast_history` is.
- **No region on the grid.** A `GridPoint` stores its country, not a
  `MicroRegion`; the regions come from the resorts.

## Staging (SNOW-1657)

Staging copies production's candidates rather than detecting its own:
`pull_reference_data` reads the v2 `storm-candidates` feed, windowed by run
day, and once the feed is read to the end removes any candidate for a run it
served that production no longer has. `continues` is not sent; a pulled
copy reads `runs_seen` instead.
