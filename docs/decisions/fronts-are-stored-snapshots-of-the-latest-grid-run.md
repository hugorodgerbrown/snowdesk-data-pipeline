---
name: fronts-are-stored-snapshots-of-the-latest-grid-run
description: Front, FrontRun, detect_fronts — 850 hPa change, FRONT_* settings, leading edge, 6-hour snapshots, approximate storm link, feeds
status: current
last-reviewed: 2026-12-20
---

# Fronts are stored snapshots of the latest grid run

SNOW-1676, step 5 of SNOW-1689. Builds on
[`storms-are-connected-areas-on-the-grid`](storms-are-connected-areas-on-the-grid.md),
whose neighbours and connected areas it reuses.

**Decision.** Once a day `detect_fronts --commit` finds the warm and cold
fronts in the storm grid's latest run, hour by hour, on the whole grid and
every day of the forecast, stormy or not. Each front is stored as one
`Front` row per 6-hour snapshot, with the hours it covers, the countries it
crosses, the direction it moves in and the grid points along its leading
edge. Nothing is tracked from one snapshot to the next. Staff see fronts in
the admin and the `fronts` ops tool; nothing reaches a user.

## The rules

The method is the 850 hPa mock-up's, shipped before the SNOW-1675 study so
the study has a shadow run to tune (Hugo, 18 Dec 2026). The figures are
settings, changed without a code change: `FRONT_DELTA_C` (1.6 °C),
`FRONT_SMOOTHING` (1 pass), `FRONT_AREA_POINTS` (4) and `FRONT_STEP_HOURS`
(6). `detect_fronts --delta` and `--area-points` override them for one run.

- **Run.** Only `GridHourly` rows whose `forecast_on` is the run are read;
  a point still holding an older run takes no part.
- **Change.** A snapshot ending at hour `t` (a whole number of steps after
  the run's midnight UTC) compares each point's 850 hPa temperature at `t`
  with `t − FRONT_STEP_HOURS`. A point lacking either has no change and is
  dropped; a snapshot with no change left is skipped.
- **Smoothing.** Each pass replaces a point's change with the mean of its
  own and its `grid_areas.neighbours`' changes. A neighbour with no change
  is left out; a point with none stays missing and is never filled in.
- **Kind.** A point is warm when its smoothed change is `FRONT_DELTA_C` or
  more, cold when it is `−FRONT_DELTA_C` or less. Warm and cold points are
  grouped apart: the other kind neither links two groups nor suppresses a
  point.
- **Leading edge.** Within one kind, a point is dropped when its downwind
  neighbour is a point of that kind. The 700 hPa wind is a FROM direction,
  so the air moves towards `(from + 180) mod 360`. The downwind neighbour
  is the neighbour whose bearing is within 45° of that, the closest in
  angle, then the nearest, then the lowest (lat, lon). A point with no
  wind, a calm one or no such neighbour is kept.
- **Front.** Each connected area of `FRONT_AREA_POINTS` or more
  leading-edge points is one front snapshot. Its direction is the
  speed-weighted vector mean of its points' winds
  (`forecast_record._wind_direction`, as for a storm's steering wind) plus
  180°; None when the winds are missing or cancel.
- **Occluded fronts** are off (`FRONT_OCCLUDED_ENABLED = False`) until the
  study gives a rule. Turning the setting on finds none yet and logs a
  warning.

## Why snapshots, not tracks

`GridHourly` keeps only each point's latest run (SNOW-1691), so a past run
cannot be rebuilt and history starts the day this shipped. Within one run,
following a front from one 6-hour snapshot to the next would need a
matching rule the mock-up does not have; Hugo accepted one row per
snapshot instead. A snapshot is keyed by (run, `valid_to`, kind, anchor),
the anchor being its smallest `[lat, lon]`. Areas of one kind at one time
are disjoint, so their anchors differ, and two separate fronts of one kind
stay two rows. The same key drives the unique constraint, the run's
rewrite in `reconcile_fronts` (`update_or_create`, then delete the run's
other rows, in one transaction) and the data feed's reconcile. Points
travel as coordinates, never as grid point pks, which differ between
environments.

## The storm link is approximate

A front and a storm match when both come from the same run, the front's
`valid_to` UTC date falls within the storm's `first_day`..`last_day`, and
they share a country (Hugo, Q2). There is no foreign key. One pair of
functions, `storms_for_front` and `fronts_for_storm` in
`apps/weather/services/front_detection.py`, defines it; the admin, the
`fronts` ops tool and `storm_candidates`' fronts summary all call them and
label the link "approximate: same run, same day, shared country". A front
outside the storm detector's one-to-four-day window is still stored; it
just matches no storm.

## Staging copies production's

Staging runs no scheduler and has no `GridHourly` to read. The v2 feeds
`front-runs` and `fronts` carry production's markers and fronts, windowed
by run day. `detect_fronts --commit` writes a `FrontRun` marker for every
run, one with no front included, because the feeds have no run list of
their own. `pull_reference_data` reconciles only after reading both feeds
to the end without error, and only the runs `front-runs` listed:

- a run marked with no front loses its stale fronts;
- an absent feed, or a `FeedError` partway through, deletes nothing (the
  unread feed is named and the run exits non-zero, as for any feed);
- a run with no marker is left untouched.

## Consequences

- `detect_fronts` runs at 07:10 UTC behind `schedule_detect_fronts`, after
  the 05:30 grid fetch and the 07:00 `detect_storms`. A run with no hours
  raises `RunMissing`: the command exits non-zero and writes nothing, so
  the stored fronts stay.
- The weather page, the storm page and the day badges show no fronts.
  The weather page drew them, marked Beta, from 18 to 20 Dec 2026, with a
  warm/cold wash of the same 6-hour change on the timeline (SNOW-1696).
  Hugo took both off on 20 Dec 2026: the front study (SNOW-1675,
  `docs/research/2026-12-front-detection/`) found the 6-hour 850 hPa change
  mostly follows the day/night cycle, so neither told staff about fronts.
  The model, the job, the admin, the `fronts` ops tool and the feeds stay,
  so a better rule (the study suggests a 24-hour change) can be tested on
  stored runs.
