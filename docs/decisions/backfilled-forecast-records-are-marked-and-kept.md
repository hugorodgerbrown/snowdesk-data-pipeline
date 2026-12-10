---
name: backfilled-forecast-records-are-marked-and-kept
description: ForecastRecord.source backfill — backfill_forecast_history from Open-Meteo Previous Runs, never pruned; OPEN_METEO_DAILY_CALLS
status: current
last-reviewed: 2026-12-10
---

# Backfilled forecast records are marked and kept

SNOW-1646. Amends [`the-storm-grid-is-not-a-location`](the-storm-grid-is-not-a-location.md)
and [`weather-backfill-sweeps-newest-fortnight-first`](weather-backfill-sweeps-newest-fortnight-first.md).

**Decision.** `ForecastRecord` gains `source`: `LIVE` for a record a fetch
wrote, `BACKFILL` for one `backfill_forecast_history` bought from
Open-Meteo's Previous Runs API. The backfill fills three windows for every
storm-grid point and every active location — 1 Dec–30 Apr 2024-25,
1 Dec–30 Apr 2025-26 and 1 Nov–8 Dec 2026, each ending the day before the
owner's first live record — at leads 1 to 6 and the day itself (lead 0).

- A backfilled record's run is `forecast_on = observed_on − lead`. A
  `_previous_dayN` value is the run N × 24 hours earlier, stitched hour by
  hour; a live record's run is the day of its last fetch instead.
- Every scalar is summarised from the hours by `summarise_hours`, snowfall
  included. Locations keep their local day, grid points their UTC day.
- Leads 1–6 have no freezing level and no 700 or 250 hPa wind: the API
  answers `freezing_level_height_previous_dayN` with nulls and refuses the
  pressure-level variables (probed 10 Dec 2026). Lead 0 carries what the
  live request asks.
- A live record always wins: the backfill inserts only (run, day) pairs the
  owner does not hold, and ignores a conflict.
- `expired()` matches `source=LIVE` only, so `prune_forecast_records` never
  deletes a backfilled record.
- The daily call allowance is a setting, `OPEN_METEO_DAILY_CALLS` (default
  10,000), read by `sweep_budget` and by the backfill's default budget.

## Why

- **Marked, because the two differ.** A backfilled lead is stitched from
  many runs and lacks three fields a live grid record has. A study of lead
  time has to be able to tell them apart, and the admin filters on it.
- **Kept, because it was bought once.** The live year-long retention exists
  to bound a table that grows every day. The backfill is a fixed set of
  about 150,000 weighted calls; pruning it would throw away what cannot be
  cheaply bought again.
- **Its own command, not `backfill_weather`.** That sweep fills
  `SourceWeather` days from the historical forecast host; this writes
  `ForecastRecord` runs from another host, one request per owner per window.
  They share the weighted-call arithmetic and the `open-meteo` slot and
  breaker, nothing else.
- **A setting, because the plan changed.** On the free tier 10,000 a day is
  Open-Meteo's cap. On the "API Standard" plan (1,000,000 a month, no
  daily limit) it is our own pacing: production sets 33,000, a month over
  30 days.

## Consequences

- Each request asks 43 variables for a location (seven at lead 0, six at
  each lead) and 47 for a grid point (eleven at lead 0): 4.3 and 4.7
  weighted calls a fortnight. The three windows cost about 105 calls a
  location and 114.5 a grid point.
- `backfill_forecast_history` is run by hand, through `run_command`, until
  it plans nothing. A unit is done once backfilled day-itself (lead 0)
  records sit on both its first and last day: a unit writes in one
  transaction, so both ends prove a unit covering the whole window ran,
  and a narrower `--floor`/`--until` run does not pass for it.
- Production needs `OPEN_METEO_PREVIOUS_RUNS_BASE_URL` set to the customer
  host (`https://customer-previous-runs-api.open-meteo.com/v1`) and
  `OPEN_METEO_DAILY_CALLS=33000` before the run; the key pairing check
  covers the new host.
