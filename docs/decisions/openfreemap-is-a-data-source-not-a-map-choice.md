---
name: openfreemap-is-a-data-source-not-a-map-choice
description: OpenFreeMap retired as a basemap choice (openfreemap_liberty, FALLBACK_BASEMAP_KEY Winter map, BEYOND_OSM_BYTES_PER_TILE)
status: current
last-reviewed: 2026-12-03
---

# OpenFreeMap is a data source, not a map choice

**Decision.** SNOW-1615 (Hugo, 3 Dec 2026). OpenFreeMap is no longer a map
in the layers menu. `openfreemap_liberty` leaves `BASEMAP_STYLES`,
`BASEMAP_COUNTRIES` (`config/settings/base.py`) and `_BASEMAP_LABELS`
(`apps/map/views.py`). The picker offers the Winter map, IGN (FR) and
basemap.at (AT). OpenFreeMap's OpenMapTiles vectors stay where they earn
their keep: they draw the Winter map past the Swiss border
([the-winter-map-beyond-switzerland-is-restyled-osm.md](the-winter-map-beyond-switzerland-is-restyled-osm.md)).
So `OPENFREEMAP_STYLE_URL`, `OPENFREEMAP_ORIGIN`, its CSP entry and the lift
TileJSON all stay.

The `map_beyond_switzerland` flag goes in the same change. The Winter map is
drawn past the border for every reader, and the map's client gates on
`data-osm-style-url` rather than a flag attribute. The
`map_beyond_switzerland_contours` switch stays.

**Why.** Since the Winter map carried on across the Alps (SNOW-1460) it
covered everything OpenFreeMap did, in the winter style, with our relief and
contours. Two maps of the same ground in one menu was a choice with no
reason to make it, and the second one drew no ski runs.

**Consequences.**

- **A stored choice falls back.** A device with `openfreemap_liberty` in
  `localStorage["snowdesk.map.basemap"]` matches no catalogue entry, so the
  map opens on the default. Nothing is migrated and nothing is cleaned up.
- **Old downloads are left alone.** An area saved on OpenFreeMap keeps its
  bucket and its record and draws offline as before. The CSS identity token
  (`--color-basemap-openfreemap-liberty`), the download manager's and the
  offline audit's labels stay so such a record still reads right. Sync adds
  nothing to an area wholly outside Switzerland (`_basemapsToAdd` in
  `static/js/map_basemap_downloads.js`), so it does not re-download those
  areas on the Winter map. `beyondMapMissing` keeps reading a legacy
  OpenFreeMap entry by its key (`LEGACY_OPENFREEMAP_KEY`).
- **The fallback is the Winter map.** `FALLBACK_BASEMAP_KEY` in
  `static/js/basemap_download_core.js` is `swisstopo_winter`. A download over
  ground the map on screen does not cover (IGN (FR) over Italy, say) saves
  the Winter map with its part past the border
  ([winter-downloads-past-the-border-save-the-osm-and-dem-tiles.md](winter-downloads-past-the-border-save-the-osm-and-dem-tiles.md)).
  The OSM tile in that part is priced at `BEYOND_OSM_BYTES_PER_TILE` (50 KB,
  OpenFreeMap's measured figure), so the estimate past the border did not
  move when the fallback did.
- **A Swiss region saved on the Winter map zooms out to z4 offline**, on the
  Winter map's z0–9 base layer band
  ([the-base-layer-band-follows-the-basemap-extent.md](the-base-layer-band-follows-the-basemap-extent.md)).
- **`BASEMAP=openfreemap_liberty` fails the boot.** The setting is validated
  against `BASEMAP_STYLES` at import, so an environment still carrying it
  must drop it before this deploys.
- **The flag's rows go on deploy.** `sync_waffle_flags --commit` deletes the
  `map_beyond_switzerland` row and its `GRP_FLAG_MAP_BEYOND_SWITZERLAND`
  group. The home page reads one flag fewer (8 to 7 queries) and the map
  page too (14 to 13).
- **Out of scope:** the Swiss gap on the IGN and basemap.at maps is SNOW-1617.
