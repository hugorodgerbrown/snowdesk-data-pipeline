---
name: boundaries-follow-the-basemap
description: EAWS boundary outlines follow the active basemap, not the Bulletins rows (BASEMAP_COUNTRIES, data-basemap-countries, boundaryCountryCodes)
status: current
last-reviewed: 2026-12-03
---

# The boundary outlines follow the basemap, not the Bulletins rows

**Decision.** The layers menu's provider rows (SLF, Météo-France, ALBINA —
under **Bulletins** when this was written, under **Conditions** since
SNOW-904) filter bulletin **data** only — `regions-fill`, the danger
choropleth, and `bulletin-groupings-line`, the per-provider boundary. The
six **Boundaries** layers — `regions-line`, `regions-label`,
`sub-regions-line`, `sub-regions-label`, `major-regions-line`,
`major-regions-label` — are scoped by the **active basemap's** country
coverage instead.

That coverage is declared once, server-side, in
`settings.BASEMAP_COUNTRIES` (`config/settings/base.py`): `swisstopo_winter`
and `swisstopo_light` draw CH, `ign_plan` FR, `basemap_at` AT. (OpenFreeMap
drew all four until SNOW-1615 retired it as a map choice.) It reaches the client on the picker row as
`data-basemap-countries`, and `boundaryCountryCodes()` (`static/js/map.js`)
reads it off the row carrying `aria-checked="true"`.

**Why.** Two reasons, and the second is the one that decides it.

The rows had stopped meaning what they filtered. They were SNOW-172's
**country** toggles; SNOW-658 relabelled them as bulletin **providers**
without narrowing what `applyCountryFilters` applied them to. So unticking
every provider fed the deliberate always-false expression to all seven
region layers at once, and the map drew nothing at all — Major, Minor and
Micro still ticked, no outlines anywhere. The help copy had already made
the split: a provider row "takes its bulletins off the map", while
Boundaries are "outlines of the European avalanche regions".

A country scope is still worth having, and it belongs to the basemap
because **the basemap is what runs out at the border**. `swisstopo`,
`ign_plan` and `basemap_at` render blank outside their own country, so an
outline drawn past it delineates ground no tile covers. Binding the two
together makes the outlines describe exactly the map underneath them.
Per-basemap extent is already a modelled concept here — `BASE_LAYER_BANDS`
sizes the offline base layer the same way
([the-base-layer-band-follows-the-basemap-extent](the-base-layer-band-follows-the-basemap-extent.md)).

**Consequences.**

- **Italy is reachable only through the Winter map past the border.** There
  is no Italian basemap — South Tyrol and Trentino publish raster WMTS
  only — so the Italian outlines are drawn on the Winter map, which carries
  on across the Alps as restyled OpenStreetMap (below). Until SNOW-1615 they
  were drawn on OpenFreeMap's global style too. The
  Italian *bulletins* are unaffected: ALBINA's choropleth paints on any
  basemap, because the fill is never scoped by the basemap.
- **A missing or unrecognised `data-basemap-countries` falls back to all
  four codes**, in `map.js` and in `map_layer_sync_status.js` alike. The
  safe direction is drawing outlines nobody asked for; the unsafe one is
  the blank map this ruling exists to fix.
- **A new basemap must declare its coverage.** `BASEMAP_COUNTRIES` is
  validated at import exactly as `BASEMAP` is — a missing key, or a code
  outside `MAP_COUNTRY_CODES`, fails the boot rather than silently drawing
  no outlines.
- **A cold open on the global basemap loads four countries, not one.**
  The boundary tiers are per-country server-side (`/api/regions.geojson`
  and friends **require** a `?country=`), and geometry that was never
  fetched draws no outline however the filter reads — so boot walks the
  union of the enabled providers' countries and the basemap's, and a
  `snowdesk:basemap-changed` listener loads whatever a swap newly needs.
  This costs three extra countries' geometry, all of it off the critical
  path (which stays CH-L4 + ratings + resorts), publicly cacheable, and in
  Cache Storage, which is what makes the outlines readable offline. **Since
  SNOW-957 the season ratings are not part of it.** A country loaded only
  for its outline (`boundaryOnly` to `planCountryFeeds`) skips its ratings
  (~40 KB each), because they back a fill that never paints for it. The
  toggle that later switches its row on fetches them through
  `loadCountryRatings`, whatever the load did, so a switch made while the
  outline load is still in flight is painted too. Because no neighbour's
  merge now raises the first `snowdesk:country-ratings-loaded` at boot,
  `getSeasonRatings` raises it for `ch` once Switzerland's season lands,
  which is what the between-seasons note and the tour offer wait for.
  (SNOW-1431 removed the between-seasons note; the tour offer still waits
  for the event.) The
  cost is that a row switched on for the first
  time while offline has no season to paint until the device is back
  online, unless an area download already saved the day's ratings.
- **A country can now be loaded before its provider row is switched on**,
  so the ratings need a memo of their own. `ensureCountryLoaded`
  short-circuits on `loadedCountries` and its choropleth paint is part of
  the load it skips, so the toggle that reveals the country calls
  `loadCountryRatings` for that paint. Every switch-on needs the paint;
  none after the first needs the payload, so the feed is kept per country
  in `COUNTRY_RATINGS` and a row switched off and on again repaints from
  it. `loadedCountries` cannot serve as that guard — it is set by the
  boundary load, before any provider row claims the country. The merge
  into the shared season cache is tracked separately again
  (`mergedRatings`), because that cache does not exist yet when boot loads
  the outlined countries and the merge has to be retried on a later call
  rather than skipped for the session.
- **The layer explainer's Swiss capture still reads Swiss.**
  `?layers=exploded` forces the initial basemap to `swisstopo_winter`
  (`initialBasemapKey` in `map.js`), whose coverage is CH, so the outlines
  are Swiss by construction whatever basemap the visitor prefers.
  `focusSwitzerland` therefore no longer governs the L1 / L2 / L4 sheets —
  it turns CH's *fill* and grouping boundary back on, and nothing more. A
  future change to what the explainer opens on has to move the basemap,
  not `countryState`.
- **The `l1` / `l2` / `l4` sync dots probe the basemap's countries.** They
  report whether a tier is available offline, and the tier is only fetched
  for the countries it is drawn for. `map_layer_sync_status.js` listens for
  `snowdesk:basemap-changed` for the same reason: without it a swap leaves
  a green dot over geometry that was never fetched.

## In Terrain mode

Terrain (SNOW-1394) draws the boundaries but not the day. There the region
fill is only the tap target and `regions-level-label` carries the bare name,
so both follow the basemap's filter rather than the providers'. A region whose
outline is drawn is then named and tappable, whichever bulletin providers are
on. The edge band stays bulletin data. Leaving Terrain puts the provider
filter back (`applyCountryFilters` in `static/js/map.js`).

## Past the border on the winter map (SNOW-1460)

The swisstopo winter map no longer stops at the border: OpenStreetMap, restyled in the winter style, carries it on across
the Alps ([why](the-winter-map-beyond-switzerland-is-restyled-osm.md)).

Until 23 Nov 2026 the outlines did not follow it: `BASEMAP_COUNTRIES` still
said CH, so on the winter map the French and Italian regions painted their
danger fill but drew no border. The `map_beyond_switzerland` flag had gone
to everyone by then, and that is the bug this section now rules on. The flag
was removed in SNOW-1615.

The picker row carries two coverages. `data-basemap-countries` stays the
style's national coverage, from `BASEMAP_COUNTRIES`, because the offline
downloads read it to choose which basemap saves an area, and they cannot yet
save the map past the border. `data-boundary-countries` is the ground drawn
on screen: `_basemaps_for_picker` (`apps/map/views.py`) widens it to every
code in `MAP_COUNTRY_CODES` for `swisstopo_winter`, and leaves it equal to
the national coverage for every other basemap. `boundaryCountryCodes` in
`map.js` and the `l1` / `l2` / `l4` sync dots read `data-boundary-countries`
first and fall back to `data-basemap-countries`. Until SNOW-1615 the widening
was per reader, behind the flag; it is now for everyone.
