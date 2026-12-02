---
name: a-place-is-listed-before-it-is-curated
description: Listed place (Location.listed, VILLAGE) is public, not fetched — public/fetched/places(), place tools, saved place, noindex
status: current
last-reviewed: 2026-12-01
---

# A place is listed before it is curated

SNOW-1608.

## Decision

**A place is a named `Location` of kind `VILLAGE` with `listed` set, that
no resort, resort link or region centroid reaches.** Staff list one with the
ops tool `create_place`; search finds it, the map flies to it and opens its
sheet, and a reader can save it. It promises its point, its region's bulletin
and a forecast borrowed from the nearest curated point — nothing of its own.

**Visibility and fetching split.** `Location.objects.public()` — what any
public surface may show — is the curated rows *and* the listed ones.
`fetched()` is the curated rows alone, and every caller that means "has its
own weather" reads it: `fetch_weather`, the ingest weather walk
(`SourceLocation.fetched`), the backfills, the map's weather layer and the
nearest-forecast candidates. `active()` is `fetched()`. `places()` is the
listed rows nothing curates.

**Curating a place adopts the row.** `create_resort` with `place` passes the
row to `set_resort_pin(place=…)`, which takes it as the pin by identity, at
its own point. It is then inside the curated set: fetched, out of
`places()`, and every surface — search, the sheet, a saver's Saved › Places —
shows the resort. `listed` stays set as provenance. The adopted row is the
resort's current pin from then on: a later write at the same coordinate —
every admin and map-editor save calls `set_resort_pin` — keeps it. Moving
the pin re-anchors, as for any named row: the place row stays where it
was and, pinned by nothing, is a listed place again (its savers with it);
`remove_place` takes it off the list if it should not be. The place row
is locked while it is adopted, so two resorts cannot both take it.

**Removing a place clears `listed` and nothing else.** `remove_place`
refuses a place a resort now pins (that is `retire_resort`'s job). The row is
kept, so a reader who saved it keeps it as an ordinary pin, with its name and
point.

**A saved place is the place's own row.** `save_place` creates a favourite
whose `location` is the listed row — not a minted copy — so a saver sees
whatever the place becomes. One reader saves it once (a partial-unique
constraint on `(user, location)`).

## Why

- **A village is worth finding before anyone has curated it.** The resort
  list is 213 curated rows, each with curated facts and its own weather. A
  place takes a coordinate and a name, so the map can find a village long
  before anyone has curated it.
- **A place must not cost a weather request.** Only Snowdesk decides where a
  forecast is fetched
  ([why](snowdesk-decides-where-a-forecast-is-fetched.md)). Every listed
  village fetched for itself would grow the Open-Meteo bill with each one
  listed, for points that mostly sit near a fetched one. So the fetch set is named
  (`fetched()`) apart from the visible set (`public()`), and the place
  borrows, as a saved pin does.
- **`listed` is explicit rather than inferred.** A named, uncurated row
  could be a leftover; a flag says staff meant it to be public, and the
  orphan sweep never collects one.
- **Adopting the row keeps one identity.** A saver's favourite, the place's
  short id and its URL all survive the place becoming a resort.
- **A place's page is noindex.** It is a borrowed forecast with a name on
  it, nothing of its own, and would compete with the region's bulletin and
  the nearby resort's page in a search engine.

## Consequences

- A place's country is its region's (`MicroRegion → SubRegion →
  MajorRegion.country`), read through `Location.place_country`; there is no
  country column.
- The weather service holds a place as reference data with
  `fetched=False`; `listed` travels in the location document and in the v1
  data feed, so staging rebuilds places from production.
- Places are not on the weather layer, the `/resorts/` page or a region's
  resort list: none of those reads `places()`.
- The bulk import of villages is SNOW-1609: a committed file of candidates
  from OpenStreetMap and GeoNames, reviewed in batches of about fifty a
  region and listed through the same helper as `create_place`, with the
  place's `osm_id` and `alt_names`
  ([why](place-candidates-are-a-committed-file-reviewed-in-batches.md)).
