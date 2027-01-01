---
name: tour-forecasts-prefer-a-point-at-tour-height
description: MCP find_trip_options forecast point — nearest point in the 2,000–3,000 m band within 10 km of a tour's start, else nearest (nearest_forecasts band, preferred_candidate)
status: current
last-reviewed: 2027-01-01
---

# A tour's forecast prefers a point at tour height

## Decision

SNOW-1793, 2027-01-01. In the public MCP's `find_trip_options`, each
option's forecast comes from the nearest public forecast point whose height
is between 2,000 and 3,000 m and which lies within 10 km of the option's
start. With no such point, it comes from the nearest point at any height,
as before. The answer names the point and its height
(`forecast.point`, `forecast.point_elevation_m`, and "forecast at Mont Fort,
2,750 m" in the option's line).

* The rule lives in `apps.weather.services.nearest`:
  `preferred_candidate`, reached through `nearest_forecasts(…, band=…,
  band_radius_km=…)`. `ForecastCandidate` carries `elevation_m` from the
  same single scan, so the band costs no query. A point with no height is
  never in the band. Both ends of the band count.
* The band and radius are `trip_tools.FORECAST_BAND_M` and
  `FORECAST_BAND_RADIUS_KM`.
* Only the MCP tour shortlist passes a band. Trip pages, the Plan page, the
  map, alerts and resorts keep the nearest point by distance
  ([snowdesk-decides-where-a-forecast-is-fetched](snowdesk-decides-where-a-forecast-is-fetched.md),
  point 4).

## Why

The 1 Jan 2027 tour of the MCP found Tête de la Payanne, which climbs
1,384 m, quoting the Verbier village forecast (0 °C, 9 cm), while tours
higher up quoted Mont Fort. The nearest point by distance is usually the
village at the foot of the tour, which says little about the ground the
tour crosses.

2,000–3,000 m is where most skiing happens (Hugo, 2026-12-29: "most skiing is
between 2-3000m, if there is a choice to be made, pick one in that range"),
and the band SNOW-1786 places each Swiss resort's Mid point in
([resort-weather-points-are-spaced-by-vertical](resort-weather-points-are-spaced-by-vertical.md)).
10 km keeps the point in the same valley system as the start; past that, a
nearer point at the wrong height is the better guess.

The pages keep distance alone because they show a sentence naming the point,
its height and its distance, and the reader judges. A chat answer is read
as the forecast for the tour, so the choice has to be better made.

## Alternatives considered

* **The tour's summit height.** SAC tours carry it, saved routes only
  sometimes; a band is one rule for both.
* **Interpolating between points by height.** More accurate in principle,
  but it reports a forecast nobody fetched and no point can be named.
