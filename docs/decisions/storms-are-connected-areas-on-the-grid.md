---
name: storms-are-connected-areas-on-the-grid
description: StormCandidate.countries, detect_storms on the whole grid — connected areas, STORM_AREA_POINTS, no cold front, --last-runs rebuild
status: current
last-reviewed: 2026-12-18
---

# Storms are connected areas on the whole grid

SNOW-1694. Amends
[`storm-candidates-are-detected-on-the-grid-and-linked-through-resorts`](storm-candidates-are-detected-on-the-grid-and-linked-through-resorts.md),
whose confirmation, persistence, resort count and reconcile still hold.

**Decision.** `detect_storms` looks for storms on the whole storm grid at
once, not country by country. A day is **stormy** when at least one
connected area of `STORM_AREA_POINTS` (40) neighbouring grid points is
forecast `STORM_POINT_SNOW_CM` (10 cm) or more. A storm that crosses a
border is one `StormCandidate`: it lists every country it covers in
`countries`, and has one resort count.

## The rules

- Two grid points are **neighbours** when they lie within `NEIGHBOUR_KM`
  (20 km) of each other (`apps/weather/services/grid_areas.py`). The grid
  has one sample per 10 km square, anywhere in it, so points in squares
  that touch are usually neighbours and an empty square between them breaks
  the link. Neighbours are found with a spatial bucket, never by comparing
  every pair.
- A day's significant points form **connected areas**. The day is stormy
  when one or more areas each have `STORM_AREA_POINTS` points or more. Two
  disconnected groups of 20 do not add up to 40.
- Only points in qualifying areas are the day's significant points. An
  isolated snowy point never adds a country, a wind or a freezing level.
- Two separate qualifying areas on the same day are **one storm**, listing
  every country in both. Consecutive stormy days are one window, as before.
- **The whole grid, explicitly.** Every `GridPoint` takes part, a point
  with no country included: it links areas and counts in `points_total`.
  A blank country is left out of `countries`.
- `grid_share` is the largest area's share of all grid points.
- The **pattern** comes from the steering wind alone. The cold-front rule
  (a freezing-level drop of 800 m or more) is gone; fronts come from
  SNOW-1676. The drop is still stored, for that ticket.
- **Resorts** are counted across every country the grid covers, so a
  border storm has one "N of M"; M is every resort with a point.

## Why

A share of one country's points depends on the country's size and on where
the border falls, not on the storm: the same snowy area could pass the bar
in a small country and miss it in a large one, and a storm across a border
was found once per country, with a resort count each. The question is how
big the snowy area is, not what share of one country it covers. Forty points of a 10 km grid
is about 4,000 km², a starting value to tune against the shadow run.

## The key and the rebuild

A run's candidates are keyed by (`forecast_on`, `first_day`). The old rows
were keyed by country, and two of them could share both dates, so the
migration deletes every candidate first: they are staff-only shadow data.
After the deploy, `detect_storms --last-runs 7 --commit` rebuilds the last
week, oldest first, because `apply_persistence()` reads the previous run's
candidates. Re-running it changes nothing (upsert on the key).

Staging deploys before production. While production still serves country
rows, `pull_reference_data` skips any `storm-candidates` item without
`countries`, for both the upsert and the reconcile, and counts it as
`skipped` ([data feed](../data-feed.md)).

## Not done

- **No per-area storms.** Two areas on one day are one storm, so a run has
  at most one candidate per first day. Splitting them would need a key the
  forecast does not keep stable from run to run.
- **No tuning yet.** `STORM_AREA_POINTS` and `NEIGHBOUR_KM` are starting
  values; the shadow run decides them.
