---
name: slf-stations-are-swiss-weather-points
description: SLF snow stations as Swiss weather points: SnowStation.location, owns_location, location_active, link_snow_station_locations
status: current
last-reviewed: 2026-12-22
---

# SLF's snow stations are our Swiss weather points

## Decision

Every Swiss SLF station that measures snow on the ground, and has reported
a depth in the last 14 days, is a weather point (SNOW-1726). Ridge wind
and snow-drift stations (`WIND`, `FLOWCAPT`) never are.

- **A curated resort point within 1 km and 100 m takes the station** (Hugo,
  22 Dec 2026). A resort point is the pin or one of the `ResortLocation`
  points of a curated resort that is not retired. Its forecast is fetched at the station's
  coordinate and height; its own coordinate, name and pin stay as they are,
  and no second point is drawn. Pairs are taken nearest first, one station
  to a point and one point to a station.
- **Any other station gets a point of its own**, a named `Location` at the
  station, named as SLF names it. The station owns it
  (`SnowStation.owns_location`).
- **Ownership is stored, never inferred.** Only a point the station owns is
  moved, renamed or re-heighted to follow it, and never while a resort
  link, a resort pin or a region reaches it. A shared resort point is never
  rewritten: when it stops matching, the station is relinked or unlinked.
- **A silent station keeps its own point, inactive**
  (`SnowStation.location_active=False`), and takes it up again when it
  reports. A shared resort point is let go instead.
- **Region centroids and listed places never match.**
- **On the map, a region centroid gives way** where every region it is the
  centre of holds an active station point with weather for the day.

`SnowStation.location` holds the link; `link_snow_station_locations`
makes it. `Location.forecast_point()` and `SourceLocation.forecast_point()`
say where a forecast is fetched. How the points fit together is in
[`docs/weather-surfaces.md`](../weather-surfaces.md#where-each-forecast-point-comes-from).

## Why

- **The measured snow and the forecast at one named place.** A station
  reports the snow on the ground and SLF names the spot. When the forecast
  is fetched there too, the two describe the same place.
- **SLF's points sit high, ours low.** Our resort points are mostly villages
  and lift stations; SLF's automatic stations stand on the mountain. Verbier
  has stations at Les Ruinettes and Lac des Vaux and none at Mont Fort. The
  stations fill heights our points miss.
- **Move the forecast, not the pin.** A resort's pin and its Base / Mid /
  Top are where readers expect them, and the sheet owns them. Moving them
  to a station a few hundred metres away would fight the sheet, so only
  the forecast moves. 1 km and 100 m keep the move small enough that the
  forecast still describes the point.
- **Centroids stay.** A centroid stands for its region, and the region's
  alerts read it. Matching it to a station would move a region's forecast
  to one hillside. It is hidden on the map only where a station already
  gives a better point.

- **Store ownership; do not infer it.** An earlier draft took any linked
  point that was no longer a match candidate to be the station's own, and
  moved and renamed it. A resort point that became a centroid, lost its
  height or lost its resort link would have been rewritten to the
  station's name and spot. A flag set only on what the command made
  cannot mistake a curated point for the station's.
- **Keep a silent station's point.** Study plots fall silent every summer.
  Keeping the point, inactive, brings the same row back in the winter,
  with its id, uuid and favourites, where matching a dormant point back by
  name and distance could take the wrong one.

## Consequences

- About 230 more points are fetched four times a day: one Open-Meteo
  request each.
- A station that stops qualifying lets a shared resort point go, which is
  forecast at its own spot again. Its own point stays linked but inactive:
  it leaves `public()`, `fetched()` and the weather service, yet stays out
  of `places()` and `orphaned()` and safe from `import_locations`, and is
  taken up again when the station reports once more.
- Every reader of the link that decides a forecast or a public point
  (`_CURATED`, `_FETCHED`, `forecast_point()`, the mirror, the map) reads
  only an active link.
- The weather service learns the station's point through
  `forecast_latitude`, `forecast_longitude` and `forecast_elevation_m` on
  `SourceLocation`. The served places feed keeps the place's own
  coordinate, so clients draw the point where it is.
- Staging copies the links: the `snow-stations` feed names each station's
  point by its `source_uuid`, with `owns_location` and `location_active`,
  and the `locations` feed is pulled first. An item with no `location`
  member leaves the link alone; an explicit null unlinks. An inactive
  point is not public, so the `locations` feed tombstones it and staging
  leaves that station unlinked (and logs it) until the station reports
  again.
- A station's own point that a resort point later takes over is released,
  not deleted: it stays as an unreferenced named `Location`, which
  `import_locations` in delete mode removes.
- `import_locations` never deletes a point a station references, active or
  not, as it never deletes a listed place.
- `link_snow_station_locations` runs by hand and as a deploy step, not on
  a schedule. A station that falls silent keeps its link until the next
  run.
