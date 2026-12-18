---
name: 2026-12-front-detection
description: Front detection study (SNOW-1675) — freezing-level rules vs the 850 hPa method against charted Alpine fronts; definitions, go/no-go
status: draft
last-reviewed: 2026-12-18
---

# Can simple rules find fronts over the Alps? (SNOW-1675)

**Verdict:** pending.

A one-off study. It checks two rule sets against the warm, cold and
occluded fronts drawn on analysed weather charts over the Alps last winter,
and gives a go or no-go for each kind of front. Its result tunes the front
detection SNOW-1676 ships as a shadow run
(`apps/weather/services/front_detection.py`). Nothing in the product
changes.

The code is `scripts/front_study/`; it runs outside Django. The commands
are under [Method](#method).

## Definitions

This section is the authority for the rules. `scripts/front_study/rules.py`
repeats it in its docstring, and every figure named here sits in its one
`PARAMS` dict. Values are the starting values; the ones `score.py
--calibrate` may change are marked *calibratable*.

### Steps and missing data

- Rules run at 00, 06, 12 and 18 UTC (`STEP_HOURS` = 6), on every step of
  a window, ends included.
- A point and step with any input its rule set needs missing is **not
  evaluated**. A window's coverage, per rule set, is the share of its
  point-steps that were evaluated.
- Neighbours are `grid_areas.neighbours()` (points within `NEIGHBOUR_KM`,
  20 km). Areas are `grid_areas.connected_areas()` over the **whole grid**:
  no country split, so an area across a border is one area.

### Freezing-level rules

Per point and step `t`, reading the freezing level `FL` and the 700 hPa wind
direction (where it blows from):

- **Cold:** `FL(t) − FL(t−6h) ≤ COLD_FL_DROP_M` (−400 m, *calibratable*),
  the wind at `t` is in `COLD_SECTOR` (247.5°–337.5°), and it has **veered**
  since `t−6h`.
- **Warm:** `FL(t) − FL(t−24h) ≥ WARM_FL_RISE_M` (+500 m, *calibratable*),
  the wind is in `WARM_SECTOR` (157.5°–247.5°), it has **backed** since
  `t−6h`, and the rain share of the 6 hours to `t` is higher than that of
  the 6 hours before.
  - Rain share is `1 − 0.1 · snowfall_cm / precipitation_mm` over the 6
    hours, and is undefined below `RAIN_MIN_MM` (0.2 mm) of precipitation.
    An undefined share on either side fails the comparison, so a warm
    front arriving after a dry spell does not pass this condition.
- **Occluded** (a first-pass reading of the draft rule, *calibratable*):
  over the five steps `t−24h, t−18h, t−12h, t−6h, t`, some step `p` strictly
  between the first and the last has risen by `OCC_RISE_MIN_M` to
  `OCC_RISE_MAX_M` (100–300 m) from an earlier one of the five steps, and
  `FL(t) − FL(p) ≤ OCC_FALL_M` (a fall of at least 300 m,
  *calibratable*); and the wind has veered by at least `OCC_VEER_DEG` (30°)
  since `t−6h`.
- A sector holds its lower edge and not its upper one (247.5° is in the
  cold sector, 337.5° is not), so the two never overlap.
- The turn is the signed shortest angle from the wind at `t−6h` to the
  wind at `t`: positive (clockwise) is veering, negative is backing, zero
  is neither.
- Inputs: `FL` at the five steps; the wind direction at `t` and `t−6h`;
  hourly precipitation and snowfall for the 12 hours to `t`.
- The points meeting one kind's rule form connected areas; an area of
  `MIN_POINTS` (10, *calibratable*) or more is one detection.

### 850 hPa method

The mock-up's method, as SNOW-1676 ships it, with the leading edge as the
scope defines it:

- ΔT850 is each point's 6-hour change in the 850 hPa temperature. Inputs:
  the temperature at `t` and `t−6h`.
- The change is smoothed `SMOOTHING_PASSES` times (1; 1 to 3,
  *calibratable*). Each pass replaces a point's value with the mean of its
  own and its neighbours' values; a neighbour with no value is left out.
- The ±1.6 °C "contour" is the connected areas of points whose smoothed
  change is `T850_DELTA_C` (+1.6 °C, *calibratable*) or more (**warm**), or
  `−T850_DELTA_C` or less (**cold**). It is found with `connected_areas()`,
  not by interpolation. An area of `T850_MIN_POINTS` (10, *calibratable*)
  or more is one detection.
- The **leading edge** is the members whose projection onto the area's
  mean wind-towards vector is at or above the `LEADING_PERCENTILE` (75th)
  percentile of the members' projections (linear interpolation between
  ranks). The mean wind is the speed-weighted vector mean of the members'
  700 hPa winds; towards is its direction plus 180°. Positions are
  projected on a flat plane at the area's mean latitude. An area whose
  winds are missing or cancel keeps every member as its edge.
- The sign gives the kind. This method does not classify occluded fronts
  (Hugo, Q1/Q5): it is judged on warm and cold fronts only.

### Passages

The same rules for both methods, per method and kind (`passages.py`):

- **Merging:** detections no more than `MERGE_HOURS` (12) apart join one
  passage when they share a point or have any two members that are
  neighbours. Joins chain; a gap of more than 12 hours starts a new
  passage.
- **Event time:** the step whose detections hold the most member points;
  a tie goes to the earliest step.
- **Side:** every climate band (`climate_bands`) holding at least
  `SIDE_SHARE` (25%) of the placing members at the event step. The placing
  members are the leading edge for the 850 hPa method and every member for
  the freezing-level rules. A point with no band is left out of the share.
  - The Inner Alps count as either side.
  - A reference marked `both` is found if the passage is on either side.

### Scoring

- **Matching** is one-to-one, within each window, method and kind
  (`score.py`). A detected passage belongs to the window holding its event
  time.
  - A candidate pair has the same kind, an acceptable side, and
    `|Δt| ≤ MATCH_HOURS` (6 h). Exactly 6 hours is a hit.
  - Pairs are taken greedily by smallest `|Δt|`; ties go to the earlier
    reference, then the lower detection id.
  - A detection left unmatched inside a window is a **false alarm**, so a
    duplicate counts once as a false alarm. Detections outside every
    window are ignored.
  - A reference left unmatched is a **miss**.
- **Coverage:** a window below `COVERAGE_MIN` (95%) for a rule set is
  **unscored** for it: its false alarms are not counted and its passages
  are listed as unscored, never as misses. A kind with any unscored
  passage shows **no verdict**, and `score.py` exits non-zero.
- **Verdict** per method and kind, in integers: `hits·10 ≥ passages·7`
  and `false_alarms·2 ≤ hits` (Hugo, Q1). A method is a go when any kind
  it is judged on is a go; a go for cold fronts only is a go (Hugo, Q4).
- **Winner** (Hugo, Q7): of the methods that are a go, the higher hit rate
  over cold and warm fronts pooled (the kinds both are judged on). A tie
  goes to the smaller mean `|Δt|`; a full tie to the freezing-level rules,
  which the 850 hPa method must beat.
- **Föhn:** results per kind are also split by the reference's `foehn`
  flag, and false alarms by whether their event's UTC date is in the
  window's `foehn_dates`. For information only; the verdict uses every
  passage.
- **Calibration** sweeps `rules.SWEEP` per method over the calibrate
  windows only, and keeps the set with the most kinds passing the bar,
  then the most hits, then (a tie) the fewest false alarms, then the
  smallest total `|Δt|`, then the first in sweep order. It writes
  `data/params.json`; the evaluate windows are then scored once with those
  figures frozen.

## Method

1. **Grid.** `export_points.py` wrote every storm-grid point with a
   country, its micro-region and climate band, to `data/grid_points.csv`
   (run date and point count: pending).
2. **Windows and reference.** Observation windows were chosen and split
   into calibrate and evaluate **before** any detector output was seen
   (`data/windows.csv`). Every front over the Alps inside a window is
   listed in `data/passages.csv` with its time, kind, side, Föhn flag and
   chart.
3. **Fetch.** `fetch.py` fetched every point's hours for each window into
   `scripts/front_study/.cache/` (gitignored).
4. **Calibrate.** `score.py --calibrate` tuned the figures on the
   calibrate windows and wrote `data/params.json`.
5. **Evaluate.** `score.py` scored the evaluate windows once.

```bash
uv run python scripts/front_study/export_points.py   # needs a DB with the grid
uv run python scripts/front_study/fetch.py           # resumable; cached per point
uv run python scripts/front_study/score.py --calibrate
uv run python scripts/front_study/score.py
uv run pytest tests/scripts/front_study/
```

### Relation to SNOW-1676

SNOW-1676's `apps/weather/services/front_detection.py` (compared at
`f82af18`, SNOW-1676 #1984) imports `django.conf.settings` and the weather
models at module level, so it cannot run without Django. `rules.py`
therefore **mirrors** the 850 hPa definitions rather than importing them.
`tests/scripts/front_study/test_rules.py` runs SNOW-1676's pure helpers
(`temperature_changes`, `smooth`) beside `rules.py`'s on one fixture, in
a Django-enabled test, and checks the change, 1 to 3 smoothing passes and
the ±1.6 °C split agree.

The two differ by design in two places:

- **Leading edge.** SNOW-1676 drops a point whose downwind neighbour
  (within 45° of the 700 hPa wind's movement) is of the same kind; the
  study keeps members at or above the 75th percentile along the area's
  mean wind-towards vector, as the agreed scope defines it.
- **Area size.** SNOW-1676 counts `FRONT_AREA_POINTS` (4) on the
  leading-edge areas; the study counts `T850_MIN_POINTS` (10) on the
  contour areas.

If the study is a go for the 850 hPa method, the follow-up to SNOW-1676
should carry the leading edge and the figures it settles on.

## Data sources

- **Model hours:** Open-Meteo's historical-forecast API,
  `historical-forecast-api.open-meteo.com/v1/forecast` (the host the
  ingest backfill uses), `GRID_HOURLY_VARIABLES` in UTC from 2 days
  before each window to its end. A rule variable that came back entirely
  null at the probe point is taken from the ERA5 archive,
  `archive-api.open-meteo.com/v1/archive`; `.cache/manifest.json` records
  each variable's source (pending: which, if any, came from ERA5).
- **Reference charts:** DWD or Met Office analysed surface charts,
  whichever is readable, recorded per passage (`chart_source`,
  `chart_url`).
- **Föhn:** the chart commentary, or the MeteoSwiss or GeoSphere day
  summary for the passage's UTC date (`foehn_source`), set while curating,
  before any run.
- **Climate bands:** `apps/weather/services/climate_bands.py`.

## Reference passages

Pending.

## Results

Pending.

### Calibrate windows

Pending.

### Evaluate windows

Pending.

### 850 hPa temperature against the freezing level, and Föhn days

Pending.

## Verdict

Pending.
