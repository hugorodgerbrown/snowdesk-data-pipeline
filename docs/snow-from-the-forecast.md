---
name: snow-from-the-forecast
description: Snowfall, rain, freezing level and snow line from Open-Meteo — 7:1 ratio (SNOW_CM_PER_MM), rain_mm, snow line = freezing level − 300 m
status: current
last-reviewed: 2026-12-18
---

# Snow from the forecast

What Snowdesk takes from Open-Meteo, and the rules it applies to turn that
into snow, rain and a snow line. Read this before changing how any surface
decides whether a day is snowy or wet, or before comparing our forecast with
anyone else's.

```text
 height
   │
   │   ── freezing level (0 °C) ──────────  forecast: freezing_level_height
   │         wet snow and rain mixed
   │   ── snow line  ≈ freezing level − 300 m   derived; scoring only
   │         snow settles
   │
   │   ▲ grid point, 2,000–2,500 m              where the storm grid reads
   └──────────────────────────────────────
```

## The rules

| Rule | Value | Who sets it | Where it lives |
|------|-------|-------------|----------------|
| Snow to water | 7:1 by depth: 0.7 cm of snow per mm of water | Open-Meteo, fixed | `SNOW_CM_PER_MM` in `apps/weather/services/day_strips.py` |
| Rain | Each hour's precipitation less the water its snowfall accounts for, never below zero | Snowdesk | `_rain_mm` in `apps/weather/services/forecast_record.py` |
| A snow block or day | Snow when its snowfall's water is at least half the precipitation | Snowdesk | `day_strips.py` (`is_snow`) |
| A rainy point (storm story) | 1 mm or more of rain, and the day's lowest freezing level above the point | Snowdesk | `RAIN_MM` and `summarise_day` in `apps/weather_site/services/story.py` |
| Snow line | Freezing level minus 300 m | Snowdesk, scoring only | The WePowder parity method; no code |

### 7:1 snow to water

Open-Meteo's `snowfall` is in cm and `precipitation` in mm of water. Its
documentation gives the conversion as "7 cm snow = 10 mm precipitation water
equivalent", a fixed ratio whatever the temperature. (The same page also says
"divide by 7", which contradicts its own example; the example is right.) We
store Open-Meteo's `snowfall` unchanged and apply no ratio of our own when
ingesting. `SNOW_CM_PER_MM = 0.7` exists only to go the other way: to work
out how much of an hour's water fell as snow.

Real new snow runs from about 5:1 when wet to 20:1 or more when cold and
dry. A fixed 7:1 under-forecasts depth in a cold northern storm and
over-forecasts it in a wet southern one. Checked once against a station:
Weissfluhjoch measured 11 mm of water as 7 cm of new snow (6.4:1) in the
13 December 2026 storm, so 7:1 was not the cause of that storm's depth miss.

Which hours are snow and which are rain is the weather model's own split,
not ours: Open-Meteo reports snowfall and precipitation separately, and we
read the difference as rain.

### Freezing level

`freezing_level_height` is the height of the 0 °C level above sea level, in
metres, hourly. Open-Meteo has no daily figure, so we keep the day's lowest
and highest hour (`freezing_level_min_m`, `freezing_level_max_m` on
`ForecastRecord`; the location fetch derives its daily figure from the
hours too). Users see the freezing level itself on the weather sheet's day
strips, and staff see it in the storm story. No surface shows a snow line.

### Snow line

Snow usually settles some way below the freezing level, because falling
snow takes time to melt. The rule of thumb is about 300 m below. Snowdesk
uses it in one place only: scoring our forecast against WePowder's
PowderAlerts, where a WePowder snow line is compared with our freezing level
minus 300 m, within ±300 m.

The rule fails in heavy precipitation. Melting snow cools the air beneath
it, so the snow line can fall 600–1,000 m below the freezing level. In the
PA#6 storm (18 December 2026) WePowder put the snow line at 800–1,300 m in
Piemonte and Aosta and reported snow to the valley floor at Macugnaga,
where our freezing level was 1,600–1,800 m. Nothing in the product relies on
the snow line yet, so changing the rule changes only the score.

## Where the numbers are read

- **Locations** (resorts and places) are fetched with their own `elevation`,
  so Open-Meteo downscales the forecast to that height rather than the model
  cell's mean terrain (`fetch_forecast` in `apps/ingest/sources/open_meteo.py`).
- **The storm grid** reads one point per 10 km square, on mountain terrain at
  2,000–2,500 m, from the `best_match` model (`GRID_FORECAST_MODEL`). Its
  snowfall is snowfall at that height, not in the valley.
- The two rain rules disagree on purpose: the day strips and forecast record
  split one point's water by the model's snowfall; the storm story's rain
  share also asks whether the freezing level was above the point, so wet
  snow falling at a point below the freezing level is not counted as rain.
  Neither uses a snow line.

## See also

- [`docs/weather-surfaces.md`](weather-surfaces.md) — the weather sheet and day strips.
- [`docs/decisions/the-storm-grid-is-not-a-location.md`](decisions/the-storm-grid-is-not-a-location.md)
  — the storm grid and its forecast records.
- Open-Meteo forecast API documentation, hourly variables:
  <https://open-meteo.com/en/docs>.
