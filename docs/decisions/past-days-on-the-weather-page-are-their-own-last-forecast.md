---
name: past-days-on-the-weather-page-are-their-own-last-forecast
description: Weather page past days — Story.past, shown_days, live lead-0 records, own_day_fronts, timeline offAxis, leaveHours
status: current
last-reviewed: 2026-12-19
---

# Past days on the weather page are their own last forecast (SNOW-1698)

Builds on
[`the-weather-site-is-a-host-routed-app`](the-weather-site-is-a-host-routed-app.md),
[`the-weather-page-summarises-by-climate-band`](the-weather-page-summarises-by-climate-band.md)
and
[`fronts-are-stored-snapshots-of-the-latest-grid-run`](fronts-are-stored-snapshots-of-the-latest-grid-run.md).

**Decision.** The staff weather page shows the three days before the
run's first day, oldest first, ahead of the forecast days. Each past day
is told by **its own last forecast**: the live grid records whose run is
that day (`forecast_on == observed_on`, lead 0). `record_grid_forecast`
writes leads 0 to 6 on every run, and lead 0 covers the whole UTC day,
so no new data is fetched or stored. Each past day's heading carries the
label "What happened, per the model"; each forecast day's carries
"Forecast". Past tabs and table columns are muted.

## Why lead 0, and only live records

- **It is the closest thing to what happened that we hold.** The model's
  run on the day itself has seen the most of that day. We hold no
  observations on the grid, so the label says "per the model", never
  "what happened".
- **Live only.** Backfilled records (`source=BACKFILL`) are bought for
  storm history and carry no freezing level or upper winds at leads 1–6;
  they are never read here. Live records are kept for
  `FORECAST_RECORD_RETENTION_DAYS` (365), far past the three days shown.
- **How a date's forecast changed between runs is still not shown.** One
  number per day, from one run; the forecast-run arrows remain a staff
  tool.

## How it is built

- **One query.** `load_story` widens its records query to the run's rows
  plus the lead-0 rows of the `PAST_DAYS` (3) days before the run
  (`_story_records`). `cached_story`'s key aggregates over the same
  filter, so a refetched past record builds the story afresh at no extra
  query; the key prefix moved to `weather-story:v7`.
- **Too little data is left out, not dry.** A past day is kept only when
  its lead-0 records cover `COMPLETE_SHARE` (90%) of the grid, the rule a
  run's completeness uses. A dropped day has no tab, column or dots.
- **Two point sets.** `Story.points` is the forecast grid, built from the
  run's rows alone, so a point only the past holds adds nothing to a
  forecast day. `Story.past_points` holds each past day's own points; a
  point with no record that day draws no dot rather than a dry one.
- **The run's days are untouched.** `Story.days` stays the run's seven
  days, so the timeline's axis, `hours.py`, `timeline_days` and
  `timeline_last` are unchanged. `Story.past` holds the kept past days and
  `Story.shown_days` both. Week totals and storm attachment read only the
  run's days; band summaries, rain and the prevailing wind read past days
  like any other.
- **No snow alert on a past day.** The storm detector reads leads 1–4, so
  run D never holds a storm on day D; `day_title` gives a past day no
  badge, no storms and no note.
- **Fronts from the day's own run.** `_run_fronts` reads the run's fronts
  and the past runs' in one query. `map_layers.own_day_fronts` keeps a
  past run's snapshot only when its `valid_to` UTC day is its own
  `forecast_on`; its snapshots valid later are the run's to tell, and are
  dropped from the map and the heading alike. `detect_fronts` runs daily,
  so run D holds fronts valid on D; days before 18 Dec 2026 have none.

## The timeline and the map on a past day

Hours are not kept for past days, so the timeline cannot play one.

- **Map.** `storm_map.js` hears the day event storm_days.js dispatches on
  every path to a day. For a day in the layers' `past` list it calls
  `leaveHours`: the map's hourly state is deleted, the hour's dots, rings
  and wash hidden, the day's shown and `showDay` applied (dots, rings,
  fronts and their symbols, outlines). A style reload then has no hour to
  replay. Back on a forecast day the map stays on the whole day until the
  timeline's next scrub or Play.
- **Timeline.** On `storm-days:shown` for a day off its axis,
  `storm_timeline.js` first advances its generation, so a pending Play or
  scrub cannot overwrite the pick, then pauses, drops to daily mode and
  sets `offAxis`: Play and the scrubber are disabled and the label reads
  "Hours are not kept for past days." `offAxis` is separate from the
  failure a 404 records: a run day clears it and turns the controls back
  on, unless the fetch failed. A page opened on a past day
  (`timeline_past`) renders the scrubber disabled with the note.
- **Wind.** `storm_wind.js` treats a past day as no hour: it leaves
  hourly mode and selects the day's noon, which the payload lacks, so the
  canvas clears.

## Not changing

The forecast days, the opening day and the timeline's hours; snow
alerts; "Forecast from" stays a staff tool; no model, migration, task,
command, feed or schedule change.
