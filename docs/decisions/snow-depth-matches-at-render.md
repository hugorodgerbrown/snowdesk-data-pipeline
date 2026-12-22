---
name: snow-depth-matches-at-render
description: Resort snow depth from SLF stations (SnowStation, fetch_snow_depths, resort_snow_depths); 12 km height-range match at render
status: current
last-reviewed: 2026-12-22
---

# A resort's snow depth is matched to SLF's stations at render

## Decision

The resort page shows the snow depth measured at up to two of SLF's
stations near a Swiss resort (SNOW-1725). The stations and their latest
depth are stored, one `SnowStation` row each, refreshed hourly by
`fetch_snow_depths`. Which stations a resort shows is **computed when the
page renders**, by `resort_snow_depths` in
`apps/weather/services/snow_depth.py`, and never stored.

The match (Hugo, 22 Dec 2026):

1. Only stations that measure snow on the ground: automatic flat-field and
   slope stations (`SNOW_FLAT`, `SNOW_SLOPE`) and observers' study plots.
   Ridge wind and snow-drift stations (`WIND`, `FLOWCAPT`) are stored, for
   SNOW-1726, and never shown.
2. Within 12 km of the resort's pin.
3. Inside the resort's height range: from 200 m below its base to 50 m
   above its top. A resort with only its top recorded takes the 1,000 m
   below its top as its range, with no 200 m margin under it.
4. A depth measured in the last 36 hours.
5. The resort's heights (base, or the fallback, to top) are split at
   their midpoint, and the nearest station in each half
   is shown, the lower first.

Switzerland only: SLF measures only there.

## Why

- **At render, not stored.** About 300 stations, a bounding-box query and
  a handful of distances: there is nothing worth caching, and a stored
  match would go stale whenever a resort's pin or heights are edited.
- **Two stations, one per half.** A village station often reads 0 cm while
  the slopes above hold 80 (Engelberg 0, Titlisboden 85 on 22 Dec 2026),
  so a single reading misleads. The nearest station overall is usually the
  village one; one per half shows both.
- **Measured, not modelled.** SLF's snow maps are modelled and have no
  public feed or licence for reuse; the stations are public, need no key,
  and are CC BY 4.0.
- **Below the weather.** Depth is the result of the whole season and
  changes slowly; new snow is in the weather panel (Hugo, round 3 mockup).

## Consequences

- The card credits SLF with a link, as CC BY 4.0 asks.
- 36 of 157 pinned Swiss resorts (Jura, Prealps) have no station in range
  and show no card.
- Staging has no scheduler, so the v2 `snow-stations` feed copies
  production's rows (`apply_snow_station`).
- A station is not a Location. SNOW-1726 links each Swiss depth station
  to a weather point
  ([why](slf-stations-are-swiss-weather-points.md)).
