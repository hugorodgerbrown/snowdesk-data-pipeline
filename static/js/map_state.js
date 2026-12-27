/*
 * static/js/map_state.js — the map's shared state, and the one named
 * channel to it.
 *
 * SNOW-610, step 4. This is the file every other map module depends on,
 * so it loads FIRST of them all.
 *
 * `window.snowdeskMapState` (SNOW-610 step 0, PR #589) is the reason the
 * split was possible at all. Every declaration below is a top-level
 * `let`/`const` in a CLASSIC script: that puts it in the global LEXICAL
 * scope — readable from any later classic script as a bare identifier —
 * but NOT on `window`. The distinction is invisible until you rely on the
 * wrong half of it, which is precisely how `map_layer_sync_status.js` read
 * `window.MAP` for its entire life and always got `undefined`.
 *
 * So there are two routes to this state, and which one to use is not a
 * matter of taste:
 *
 *   - Modules INSIDE the split (map.js and its map_*.js siblings) read the
 *     bare identifiers. They are all classic scripts loaded after this one,
 *     so the bindings are simply in scope.
 *   - Modules OUTSIDE it use `window.snowdeskMapState`, which is greppable
 *     and cannot silently yield `undefined`.
 *
 * FROZEN SURFACE, MUTABLE VALUES. `Object.freeze` stops anything replacing
 * or adding an accessor; the accessors themselves read and write the live
 * bindings. A frozen plain-data object would have published the boot-time
 * nulls forever — `map` is null until the style loads.
 */

// Module-scope handles shared between this file's IIFEs (main init,
// season scrubber, timelapse). Populated by the main IIFE; sibling
// IIFEs read MAP / FEATURE_BY_REGION_ID once the user triggers them.
let MAP = null;
const FEATURE_BY_ID = {};
const FEATURE_BY_REGION_ID = {};

// SNOW-236: Country visibility state — which countries are currently shown.
// Populated by the main IIFE from localStorage + the country-toggle
// buttons; read by the scrubber IIFE for country-aware effective-last
// computation (deriveEffectiveTodayKey).
const COUNTRY_STATE = { ch: true, fr: false, at: false, it: false };

// SNOW-660: ``BOOT_DATE_KEY`` (SNOW-236's clamped min(today, seasonEnd))
// used to live here so the scrubber could snap to it. Nothing computes or
// reads it any more: an empty querystring means no day has been asked for,
// and the map paints nothing rather than a date it chose itself. The one
// answer to "which day" is map.js's ``currentDisplayedDate``, seeded from
// ``?d=``; there is deliberately no shared fallback for a chosen day to be
// silently substituted from.

// SNOW-615: the localStorage keys the map persists its chrome state under,
// at module scope so each has exactly one owner.
//
// `OVERLAY_STORAGE_KEY` was declared three times — once in the main IIFE,
// once in `basemapPickerInit`, and (as a bare literal) in the since-removed
// auto-zoom toggle — with the picker's copy silently dropping the two
// explanatory comments the main one carries. Three literal copies of a key
// that the
// reader and the writer must agree on is drift waiting to happen: a typo
// in one is not a crash, it is a setting that no longer persists.
const OVERLAY_STORAGE_KEY = {
  l1: 'snowdesk.map.overlay.l1',
  l2: 'snowdesk.map.overlay.l2',
  // SNOW-656: 'l4' NARROWED. It used to mean "the micro-region boundary AND
  // the bulletin data painted onto it" — one key driving regions-fill,
  // regions-line, regions-label and bulletin-groupings-line together. It now
  // means the boundary and its label ALONE (the "Micro regions" row); the
  // choropleth and the dissolved bulletin boundary moved to 'bulletins'
  // below. The key name is unchanged because the DOM contract
  // (data-overlay-key="l4"), the sync-status resource and the country-scoped
  // tier list all key off it and none of them changed meaning.
  l4: 'snowdesk.map.overlay.l4',
  // SNOW-656: the "Bulletins" row — regions-fill (the danger choropleth) and
  // bulletin-groupings-line. Unlike the micro-region geography these are
  // DATE-BOUND. They were mutually exclusive with the downloads panel's
  // "Display on the map" — both paint the same polygons — until SNOW-663
  // made the download squares a hatch the danger colour reads through; the
  // two overlays are independent now, and nothing suppresses this one but
  // staff resort-edit mode. This key stores the user's PREFERENCE only; a
  // suppression sits on top of it, unpersisted — see
  // static/js/layer_visibility_core.js.
  //
  // A device that has never seen this key seeds it from 'l4' exactly once
  // (seedFromLegacy), so an existing 'l4=false' comes back with both rows
  // off rather than silently acquiring a choropleth the user switched off.
  bulletins: 'snowdesk.map.overlay.bulletins',
  // SNOW-414: eligible-only — the toggle only exists in the DOM (and this
  // key is only ever read/written) when data-favourites-eligible="true".
  favourites: 'snowdesk.map.overlay.favourites',
  // SNOW-419: flag-gated only — the toggle exists in the DOM (and this key
  // is only ever read/written) when data-community-reports-eligible="true".
  community_reports: 'snowdesk.map.overlay.community_reports',
  // SNOW-761: the map's Weather overlay row. Ungated like community reports
  // — the feed is public, filtered server-side by Location.objects.public()
  // — so this key is read and written for every visitor. Defaults OFF: a
  // condition symbol at every station is a second layer of information over
  // the danger ratings someone opened the map to read.
  weather: 'snowdesk.map.overlay.weather',
  // SAC's ski tours and their summits, the two parts of the "SAC ski touring"
  // layer (SNOW-1285). Both default ON, unlike every other opt-in overlay
  // here: they are what a reader planning a tour wants under the map, and
  // Hugo judged the lines uncrowded on a phone (28 Oct 2026). Eligible only
  // behind the route_drawing flag for now (data-ski-routes-eligible). The
  // tours keep the key the swisstopo raster's switch had, so a reader who
  // switched that off keeps the tours off.
  ski_tours: 'snowdesk.map.overlay.ski_routes',
  ski_summits: 'snowdesk.map.overlay.ski_summits',
  // SNOW-1384: FOEN's wildlife rest zones, drawn from z11 by
  // static/js/rest_zones.js, which owns the switch (window.pwaRestZones).
  // Eligible only behind the route_drawing flag, as the ski-touring parts
  // are. Defaults OFF: polygons over whole hillsides are a second layer of
  // colour over the danger ratings someone opened the map to read.
  rest_zones: 'snowdesk.map.overlay.rest_zones',
  // The layers menu's "Display downloaded areas" row (SNOW-904; the
  // downloads panel's own switch before that). PERSISTED — this reverses
  // SNOW-645's "session-scoped inspection mode", which is what Hugo
  // reported as a bug: four identical switches on four identical panels,
  // three of which survive a reload and one of which silently forgets. A
  // view setting the user set deliberately is a preference.
  //
  // SNOW-857 made it a TRI-state, and it is the only key in this table that
  // is: 'true'/'false' are the user's own answer, and ABSENT means
  // untouched, which derives to "on while offline". It is therefore read
  // with ``readStorage``, never ``readBoolStorage``, and nothing may write
  // it on a seeding path — see map.js's ``downloadedOverlayShouldPaint``.
  //
  // A NEW key name, not SNOW-570's 'snowdesk.map.overlay.downloaded'. That
  // one is still on disk on any device that used the layers-menu row this
  // control replaced, holding a value written for a control that no longer
  // exists — reading it back now would switch the overlay on at boot for a
  // user whose last actual instruction was given to something else. The
  // dead key is left unread and unwritten; nothing clears it, since
  // localStorage has no cost to leaving a stale key alone.
  downloads: 'snowdesk.map.overlay.downloads',
  // SNOW-687: eligible-only, like favourites — the switch lives in the
  // routes panel and this key is only ever read/written when
  // data-routes-eligible="true" (an authenticated user; SNOW-724 retired
  // the ``routes`` flag that used to AND with it). Defaults ON since
  // SNOW-1731 (every line on one map); it was opt-in until then, because a
  // GPX track is visually far heavier than a pin. A stored "off" stays off.
  routes: 'snowdesk.map.overlay.routes',
  // SNOW-1742: the layers menu's "Your season" row, in Conditions: the
  // reader's recordings, drawn on the date row's day alone. Not ``season``,
  // which names the season scrubber and ribbon. Read and written only when
  // #map carries data-trip-lines-url (signed in). Defaults ON; a stored
  // "off" stays off, and neither this switch nor Routes writes the other.
  your_season: 'snowdesk.map.overlay.your_season',
  // SNOW-1185: the Boundaries section's "Show unsupported regions" row —
  // the micro regions no provider has ever rated (``covered === false`` on
  // regions.geojson). Defaults OFF: an outline over ground nobody forecasts
  // reads as coverage the map does not have.
  unsupported: 'snowdesk.map.overlay.unsupported',
  // SNOW-1073 removed ``slope`` ('snowdesk.map.overlay.slope'), the switch
  // for swisstopo's slope raster. The slope layer is the terrain filter's
  // slope mode now, and a stored ``slope=true`` is deliberately IGNORED
  // rather than migrated: carrying it over would silently switch on a
  // filter that needs the class tiles. The stale key is left alone.
  //
  // SNOW-978: the terrain filter's on/off. Gated on
  // settings.TERRAIN_CLASS_TILE_URL — read and written only when #map
  // carries data-terrain-filter-eligible="true". Defaults OFF: it paints
  // whole tracts of ground, not features, and a visitor who opened the map
  // to read danger ratings did not ask for a second full-screen colour
  // scheme under them. The filter itself (mode, aspects, slope, elevation)
  // is a separate JSON blob under TERRAIN_FILTER_STORAGE_KEY below; this key
  // is only the switch.
  terrain_filter: 'snowdesk.map.overlay.terrain_filter',
  // The Avalanche bulletins page's "Sync with map terrain" row (SNOW-1377;
  // "Highlight problem terrain" before): every region's steep ground
  // painted by its own bulletin, from z12. Gated as the terrain filter is
  // (the same class tiles). Defaults ON since SNOW-1377 — map.js reads it
  // with a default of true. Until 2026-10-23 this was the terrain filter's third
  // colour, "By bulletin"; map.js carries a stored filter in that mode
  // over to this key once (see migrateBulletinMode there).
  problem_terrain: 'snowdesk.map.overlay.problem_terrain',
};

// No ``l3`` entry above: the bulletin-boundary layer has no toggle and no
// persisted state of its own — see OVERLAY_VISIBILITY_GOVERNOR, which since
// SNOW-656 points it at ``bulletins`` rather than ``l4``.

// SNOW-897: overlay key -> the MapLibre layer ids that overlay controls.
//
// ONE table. There were two, with near-identical names and identical shape:
// ``OVERLAY_LAYER_IDS_MAIN`` in map.js and ``OVERLAY_LAYER_IDS`` in
// map_basemap_picker.js. Five entries (l1, l2, resorts, slope, weather) were
// duplicated verbatim between them, four existed only in map.js and one only
// in the picker — so the pair was neither a clean partition nor a clean copy,
// and establishing which it was meant reading roughly sixty lines of comment
// across two files. Every reader had to redo that, and the answer was not
// visible from either site. Nothing would have noticed the duplicated five
// drifting apart.
//
// Both consumers only ever LOOK KEYS UP; neither enumerates the table. So one
// table serves both, and each simply resolves the keys it drives: map.js the
// panel-driven overlays plus the tiers, the picker the menu rows. A key
// visible to a consumer that never asks for it costs nothing.
//
// ``regions-fill`` is deliberately in NO entry, and adding it would be a bug
// rather than a tidy-up. It is the only overlay layer driven by OPACITY
// rather than visibility, because it is the map's hit-test target and
// ``queryRenderedFeatures`` returns nothing from a layer at
// ``visibility: none``. It goes through ``applyBulletinsVisibility`` in
// map.js, which is its single writer.
// ``tests/js/test_overlay_layer_registry.js`` asserts that.
//
// Order within a group is load-bearing in one place: map.js's
// ``panelOverlayPainted`` answers for a whole group from element [0], so the
// first id must be the layer the user actually sees.
const OVERLAY_LAYERS = Object.freeze({
  l1: ['major-regions-line', 'major-regions-label'],
  l2: ['sub-regions-line', 'sub-regions-label'],
  // SNOW-323: a line layer only — groupings carry no user-facing name to
  // label. No storage key either (see the note above this table).
  l3: ['bulletin-groupings-line'],
  // The micro-region GEOGRAPHY: the boundary and its label, and NOT the
  // choropleth painted onto it (SNOW-656). Driven by the picker's row.
  // SNOW-1196: plus the dashed ring of the regions no provider rates.
  l4: ['regions-line', 'regions-label', 'regions-line-unsupported'],
  favourites: ['favourites-pin', 'favourites-label'],
  // SNOW-1290: the pin is a circle with its family glyph over it, a halo
  // under a live one and its age beside it.
  community_reports: [
    'community-reports-clusters',
    'community-reports-cluster-count',
    'community-reports-halo',
    'community-reports-point',
    'community-reports-glyph',
    'community-reports-age',
  ],
  // SNOW-761: one symbol layer, not a pin+label pair — the condition glyph
  // is an inline `image` section inside `text-field`.
  weather: ['weather-point'],
  // SNOW-1285: SAC's tours, and the summits and huts they go to, drawn by
  // static/js/ski_tours.js from z9. Two parts, each its own switch: the
  // tours (a way up and a way down, each its own layer, SNOW-1306) and the
  // summits, which are labels.
  ski_tours: ['ski-tours-line', 'ski-tours-line-down'],
  ski_summits: ['ski-tours-summit', 'ski-tours-summit-label'],
  // SNOW-1384: the rest zones' fill first, the layer a reader sees.
  rest_zones: ['rest-zones-fill', 'rest-zones-line'],
  // SNOW-687: the coloured line FIRST and the casing second — deliberately
  // the inverse of the order installRoutesLayer adds them in, where the
  // casing has to be added first to paint underneath. (SNOW-764's
  // 'routes-line-pending' went with SNOW-1218: a pending share is drawn by
  // the same layers as an owned route.)
  // SNOW-910's two slope layers join on the same terms and after the flat
  // line: they are the same overlay, so the switch has to reach them, but
  // the roundel ring is still painted from the flat line's colour because
  // a sampled route has no single colour to take one from.
  // Later layers are APPENDED rather than prepended for the reason the
  // whole group is ordered this way: ``panelOverlayPainted`` answers from
  // element [0], and the roundel's colour comes from the flat line
  // deliberately.
  // SNOW-1017 swapped SNOW-910's two slope layers for the three leg
  // layers and the two transition-marker layers, appended on the same
  // terms, so element [0] is still the flat line.
  // SNOW-1019's route-cursor dot appends on those terms once more: a
  // mark on a route the reader has switched off would be a mark on
  // nothing. SNOW-1052 removed the two selection-stretch layers.
  // SNOW-1145's three cursor-segment layers append on the same terms, and
  // SNOW-1354's ring round the segment after them.
  // SNOW-1019 also took the fall-line arrows' 'routes-fall-lines' and
  // SNOW-964's two passage layers off the map, and out of this list: the
  // line carries no terrain marks.
  // SNOW-994's lift line, pylon and station rings append on the same terms: a
  // hidden route must not leave its lift rides on the map.
  routes: [
    'routes-line', 'routes-line-casing', 'routes-endpoints',
    'routes-leg-casing', 'routes-leg-climb', 'routes-leg-descent',
    'routes-slope-line', 'routes-slope-unknown',
    'routes-lift', 'routes-lift-pylons', 'routes-lift-stations',
    'routes-risk',
    'routes-transitions', 'routes-transition-labels',
    'routes-cursor-segment-casing',
    'routes-cursor-segment-halo',
    'routes-cursor-segment',
    'routes-cursor-ring-casing',
    'routes-cursor-ring',
    'routes-cursor-point-halo',
    'routes-cursor-point',
    // SNOW-1731: every trip's line at rest is part of the overlay too: its
    // switch shows and hides every line.
    // SNOW-1742: the planned line and its casing only. A recording draws
    // on its own day, under Your season below.
    'trip-lines-planned-casing', 'trip-lines-planned',
  ],
  // SNOW-1742: the reader's recordings, the date row's day alone (map.js
  // filters them by day; map_lines_core.js `tripLineFilters`). The
  // recorded line first: ``panelOverlayPainted`` answers from it.
  your_season: ['trip-lines-recorded', 'trip-lines-recorded-casing', 'trip-lines-lift'],
  // SNOW-978: one raster layer, painted on the device from class tiles —
  // in either mode, so SNOW-1073's slope layer is this entry too.
  terrain_filter: ['terrain-filter-raster'],
  // The problem-terrain layer, above the choropleth. Its row goes to
  // window.pwaBulletinTerrain, which shows and hides it.
  problem_terrain: ['bulletin-terrain-raster'],
});

// SNOW-658: the layers menu lists BULLETIN PROVIDERS, not countries — SLF
// (CH), MétéoFrance (FR), ALBINA (AT, IT) — because that is what a row
// actually switches on: one provider's bulletins. ALBINA publishes for both
// Austria and Italy, so its single row drives TWO country codes.
//
// Nothing below the menu changed shape for that. ``countryState``, the
// per-code localStorage keys and ``applyCountryFilters``'s country filter are
// all still per-code, and one row now simply writes two of them. Which is why
// this mapping is a ROUTING table, declared once here and read by every
// consumer, rather than a new "albina" pseudo-country threaded through the
// filter code.
//
// A key absent from this table maps to the single code in its own suffix, so
// ``country.ch`` needs no entry.
const COUNTRY_GROUPS = {
  'country.albina': ['at', 'it'],
};

/**
 * The country codes a layers-menu overlay key switches.
 *
 * @param {string} overlayKey - e.g. ``'country.albina'`` or ``'country.ch'``.
 * @returns {string[]} One or more lowercase country codes.
 */
function countryCodesFor(overlayKey) {
  return COUNTRY_GROUPS[overlayKey] || [overlayKey.slice('country.'.length)];
}

/**
 * The layers-menu overlay key that owns a country code — the inverse of
 * ``countryCodesFor``. Used to find the row to paint (or revert) for a code
 * the map itself is working with.
 *
 * @param {string} code - a lowercase country code, e.g. ``'it'``.
 * @returns {string} The overlay key, e.g. ``'country.albina'``.
 */
function overlayKeyForCountry(code) {
  for (const [key, codes] of Object.entries(COUNTRY_GROUPS)) {
    if (codes.includes(code)) return key;
  }
  return `country.${code}`;
}

// SNOW-872: the map's OPENING VIEW — what a device with no stored
// preference gets. Server-configured (settings.MAP_DEFAULT_PROVIDERS /
// _BOUNDARY / _OPACITY_STEP), rendered onto `#map` by _map_embed.html, and
// read back here.
//
// One owner, for the reason SNOW-615 gave OVERLAY_STORAGE_KEY one: the same
// three literals used to be written out four times — map.js's boot IIFE, the
// re-seed in its `styledata` handler after a basemap swap,
// map_season_ribbon.js, and the template's aria-checked attributes — and a
// copy missed is not a crash, it is an opening view that quietly reverts on
// the next basemap swap.
//
// EVERY ATTRIBUTE IS OPTIONAL, and absence falls back to the literal that
// shipped before this. That is a requirement rather than politeness: around
// forty fixtures across tests/js hand-write a `#map` root and will never
// carry these, and trip_map.js drives two map roots of its own (#trip-map,
// #trip-meeting-picker) that know nothing about layers.
//
// Read fresh on each call rather than memoised. It is called about three
// times at boot, so there is nothing to save, and a cached value would go
// stale across the bundle re-boots tests/js performs between suites.
/**
 * The server-configured defaults for a first visit.
 *
 * @returns {{overlays: Set<string>, boundary: string, opacityStep: (number|undefined)}}
 *   `overlays` holds layers-menu overlay keys (`country.ch`, …) — the
 *   overlay-key → country-code routing stays in `COUNTRY_GROUPS` above and
 *   is resolved through `countryCodesFor` / `overlayKeyForCountry`, never
 *   restated. `boundary` is an EAWS tier key, or `''` for no boundary.
 *   `opacityStep` is `undefined` when unset, which is what
 *   `pwaLayerVisibilityCore.seedFromLegacy` reads as "use your own default".
 */
function mapDefaults() {
  const el = document.getElementById('map');
  const ds = (el && el.dataset) || {};
  // `undefined` rather than falsy throughout: an EMPTY attribute is a
  // configuration — no provider on, no boundary drawn — and `||` would read
  // an operator's deliberate blank as "not set" and put SLF back.
  const overlays = ds.defaultOverlays === undefined ? 'country.ch' : ds.defaultOverlays;
  return {
    overlays: new Set(overlays.split(/\s+/).filter(Boolean)),
    boundary: ds.defaultBoundary === undefined ? 'l4' : ds.defaultBoundary,
    opacityStep: ds.defaultOpacityStep === undefined ? undefined : Number(ds.defaultOpacityStep),
  };
}

const BASEMAP_STORAGE_KEY = 'snowdesk.map.basemap';
// SNOW-978: the terrain filter's criteria — aspects, slope range and
// elevation band — as ONE JSON blob, for the same reason the viewport is
// one: the parts only mean something together. Parsed and serialised by
// ``self.pwaTerrainFilterCore`` (terrain_filter_core.js), which falls back
// to the defaults for anything it cannot read. SNOW-1073 added ``mode``
// ('match' or 'slope'); a blob stored before it has none and reads as
// 'match', the filter it always was.
const TERRAIN_FILTER_STORAGE_KEY = 'snowdesk.map.terrain_filter';
// SNOW-1749: whether the bulletin sets the filter's aspects and heights in
// the reader's place. Beside the blob above and never in it, so switching
// sync off finds their own settings as they left them.
const TERRAIN_SYNC_STORAGE_KEY = 'snowdesk.map.terrain_filter.sync';
// SNOW-1728: the slope the Swiss risk colours are rated by, 'point' for the
// slope under the point; anything else, or nothing, is the default, the
// steepest ground within 40 m. And whether ground that is itself under 30°
// is coloured, 'false' for not. The map, the location sheet and the route
// marks all follow both, through ``window.pwaRiskSlope`` (map.js).
const RISK_SLOPE_STORAGE_KEY = 'snowdesk.map.risk_slope';
const RISK_GENTLE_STORAGE_KEY = 'snowdesk.map.risk_gentle';
// SNOW-737: where the visitor last left the camera. ONE key holding a JSON
// blob of all five numbers, deliberately unlike the boolean-per-key shape
// above: a centre, a zoom, a bearing and a pitch are only meaningful
// together, and five independent keys make a half-written camera — a
// longitude from this session beside a zoom from the last — representable.
// Read and validated through `window.pwaViewportCore` (map_viewport_core.js),
// which rejects a camera the current build's limits no longer allow rather
// than letting MapLibre clamp it silently.
const VIEWPORT_STORAGE_KEY = 'snowdesk.map.viewport';

// SNOW-620: the strings this file writes into the DOM itself, server-
// translated into the template _map_embed.html renders and read back here.
// makemessages does not scan JavaScript, so a literal written below would
// ship as English to every locale. The literals here are the English
// fallback — see static/js/i18n_strings.js.
//
// Module scope rather than per-IIFE: several separate IIFEs read these.
//
// SNOW-895: 'bulletin-link' and 'no-bulletin' were here for map.js's region
// popup, which relabelled its own bulletin link as the scrubber moved. That
// popup is gone, and so are they. The same two sentences are still rendered
// SERVER-side by public/_region_tooltip.html, which is what the region panel
// shows — the client-side copies had no reader left.
const MAP_STRINGS = self.pwaStrings.read('map-strings-template', {
  'season-unavailable': 'Bulletins unavailable',
  'timelapse-play': 'Play timelapse',
  'timelapse-play-reverse': 'Play timelapse in reverse',
  'timelapse-stop': 'Stop timelapse',
  'timelapse-stop-reverse': 'Stop reverse timelapse',
  // SNOW-632: the custom-area framing overlay's CTA readout and top
  // banner. 'frame-up-to' and 'frame-over-ceiling' replace two literals
  // that used to be assembled in JS — at the time, bin/i18n-lint could
  // not see a literal assigned to a variable before being rendered, so
  // these were moved here by hand rather than because the check demanded
  // it. SNOW-645 closed that gap (the check now follows one hop of
  // indirection), so the same class of string is caught automatically
  // now. 'frame-readout-busy' deliberately has no literal '%' in the
  // msgid — the caller appends it to the interpolated `pct` value itself,
  // so there is nothing here for a translation to get wrong.
  'frame-up-to': 'Up to %(mb)s MB',
  // SNOW-1072: the readout's second line, shown when the download includes
  // terrain data. SNOW-1453: the '-3d' line where the frame pins the 3D
  // view's elevation tiles too (the 3D basemap), as 'download-idle-terrain'.
  'frame-terrain-up-to': 'Terrain data: up to %(mb)s MB more',
  'frame-terrain-up-to-3d': 'Terrain and 3D data: up to %(mb)s MB more',
  'frame-over-ceiling': 'Area too large to download (over %(mb)s MB)',
  'frame-readout-busy': '%(pct)s · %(mb)s',
  'frame-readout-done': '%(mb)s downloaded',
  'frame-budget-banner': '%(used)s / %(budget)s downloaded',
  'action-close': 'Close',
  // SNOW-697: the search dropdown's row-type words. Visually hidden — a
  // sighted user reads the type off the pin glyph and the secondary line,
  // so these exist for screen readers, which have neither. Needed the
  // moment resorts became rows again: two rows that both say "Verbier"
  // and both name a region are indistinguishable read aloud.
  'search-type-region': 'Region',
  'search-type-resort': 'Resort',
  // SNOW-1173: the dropdown's group headings and a resort row's region line.
  'search-group-resorts': 'Resorts',
  'search-group-regions': 'Regions',
  'search-group-pinned': 'Pinned regions',
  'search-group-pinned-resorts': 'Pinned resorts',
  'search-resort-in': 'in %(region)s',
  // SNOW-1480: the region-less report popup's word for the reader's own
  // report, as its row in the region panel says it.
  'report-mine': 'You',
  // SNOW-1264: a dropped pin's row — its screen-reader type word, its
  // group heading, and the label for a pin the user has not named.
  'search-type-pin': 'Pin',
  'search-group-pinned-places': 'Pinned places',
  'search-pin-unnamed': 'Unnamed pin',
  // SNOW-1294: an SAC summit or hut row.
  'search-type-summit': 'Summit',
  'search-type-hut': 'Hut',
  'search-group-summits': 'Summits and huts',
  'search-summit-altitude': '%(value)s m',
  'search-summit-tours-one': '1 SAC tour',
  'search-summit-tours-other': '%(count)s SAC tours',
  // SNOW-1608: a listed place's row — its kind word and its group.
  'search-type-place': 'Village',
  'search-group-places': 'Places',
  // SNOW-658 removed 'custom-control-idle'/'custom-control-done' — the
  // custom-area roundel's two labels for a state it no longer has (see
  // map_custom_download.js's header). Its label is server-rendered now,
  // and the one thing that varies is composed onto it by
  // map_roundel_overlay_state.js from its own strings template.
  // SNOW-635: an unrenamed custom area's default display name, filled in
  // by basemapDownloadedAreas() itself — see that function's own comment.
  'default-custom-name': 'Custom area %(n)s',
  // SNOW-856: the shared z0-9 base layer's display name in the Manage
  // downloads sheet — the zoomed-out map every area under a basemap
  // reads once the camera passes a download's z10 floor.
  'base-layer-name': 'Overview map',
  // SNOW-642: #region-readout's empty state — see updateReadout below.
  'no-region': 'No region selected',
  // SNOW-645: the per-region download roundel's own labels
  // (map_region_download.js's `setState`) — see that file's own comment
  // and _map_embed.html's map-strings-template for why these moved here.
  'download-no-region-unavailable': "Basemap download isn't available for this region",
  'download-no-region-select': 'Select a region to download its basemap',
  'download-idle': "Download this region's basemap — up to %(mb)s MB",
  // SNOW-1072: the same, on a device that includes terrain data. SNOW-1453:
  // the '-3d' label where the figure carries the 3D view's elevation tiles
  // too, which a download on the 3D basemap pins.
  'download-idle-terrain':
    "Download this region's basemap — up to %(mb)s MB, plus up to %(terrain)s MB of terrain data",
  'download-idle-terrain-3d':
    "Download this region's basemap — up to %(mb)s MB, plus up to %(terrain)s MB of terrain and 3D data",
  'download-busy': "Downloading this region's basemap — %(pct)s",
  // SNOW-924: a downloaded area now carries the bulletins and weather
  // inside its boundary, and those go stale where the tiles never do — so
  // the roundel became the way to UPDATE a download rather than the mark
  // of a finished one, and both labels name the tap. 'download-partial' is
  // the run where the tile half landed and the content half did not: the
  // map still draws, which is the question an amber roundel raises.
  'download-done':
    'This region is available offline — tap to update its bulletins and weather',
  'download-partial':
    "This region's map is available offline but its bulletins are not up to date — tap to update",
  // SNOW-1139: the same two, when the bulletins the area holds are from an
  // earlier day than today — the record's `contentAt`, dated.
  'download-done-dated':
    'This region is available offline, with bulletins from %(date)s — tap to update its bulletins and weather',
  'download-partial-dated':
    "This region's map is available offline but its bulletins are from %(date)s — tap to update",
  'download-error': "This region's basemap download failed — tap to try again",
  // SNOW-844: the tiles are here and the documents needed to draw them are
  // not. The label says what the tap does, because the state is unfamiliar
  // and the remedy is four small documents rather than a re-download.
  'download-incomplete':
    "This region's basemap is missing part of itself — tap to finish it",
  'download-disabled': "This region's basemap is too large to download",
  'download-offline': 'Basemap download unavailable while offline',
  'download-other-basemap':
    "This region's basemap is downloaded for %(basemap)s — tap to replace it with this basemap",
  'download-other-basemap-unnamed':
    "This region's basemap is downloaded for another basemap — tap to replace it with this basemap",
  // SNOW-871: the body of the "this replaces the copy you already have"
  // confirm (`confirmBasemapReplace`, map_basemap_downloads.js). The title
  // asks the question and is server-rendered in the banner itself; this
  // line is the SPECIFICS — which basemap's copy, of what, and how big —
  // so the user is answering about something identifiable rather than
  // about "an earlier download". Two variants, for the same reason
  // 'download-other-basemap' has two: a pre-SNOW-645 record can carry no
  // basemap key that anything on the device can name, and an empty name
  // must never be interpolated into the named string.
  'download-replace-body': 'Your %(basemap)s copy of %(region)s (%(size)s)',
  'download-replace-body-unnamed': 'Your earlier copy of %(region)s (%(size)s)',
  // Hugo, 12 Nov 2026: the confirm raised instead of the replace one when a
  // Sync would add the Swiss map to the copy already held
  // (`confirmSyncInstead`, map_basemap_downloads.js). Placeholder copy.
  'download-sync-instead-title': 'You already have %(region)s. Sync it to add the Swiss map?',
  'download-sync-instead-body': 'Nothing you have saved is removed.',
  // SNOW-749: the roundel's ninth state. Downloading is gated on an
  // account, and the control stays
  // VISIBLE and tappable while the visitor is signed out — a hidden
  // control reads as a missing feature. Tapping it goes to sign-in, so
  // the label has to promise that and nothing more.
  'download-signin': "Sign in to download this region's basemap",
  // SNOW-660: #map-date-ribbon's empty state. A cold boot no longer paints
  // a day nobody asked for, so the ribbon says which day is showing —
  // including when the honest answer is "none yet".
  'map-date-none': 'No date selected',
  // SNOW-764: the shared-route popup's Save control — its label and its
  // three outcomes. No 'route-shared-with-you' qualifier: both labels
  // below already say the route is somebody else's being offered, so the
  // line only repeated them. The pending PANEL ROW keeps its own prefix,
  // because a row sits in a list beside owned ones and a popup does not.
  //
  // The at-cap line names the remedy, because the remedy is the only thing
  // that distinguishes it from the generic failure — a user at the cap who
  // is only told "that couldn't be saved" will retry the identical action.
  'route-save': 'Save route',
  'route-save-signin': 'Sign in to save this route',
  // SNOW-1230: the example route's line in the rail, where a pending
  // share's Save would sit — the example is never saved to an account.
  'route-example-note': 'Example route · conditions from %(date)s, not today',
  'route-save-failed': "That couldn't be saved. Try again.",
  'route-save-limit': "You've reached your saved-route limit. Delete one to save this.",
  // SNOW-1562/1568: a carried-over track with times is saved as a trip.
  'tour-save': 'Save trip',
  // SNOW-1733: the Save on a line opened from its own link.
  'line-save': 'Save a copy',
  'line-save-signin': 'Sign in to save a copy',
});

// basemap.at ships an ESRI ArcGIS VectorTileServer style whose vector source
// uses a relative ``tile/{z}/{y}/{x}.pbf`` path that MapLibre cannot resolve
// (it throws "Failed to construct 'Request': Failed to parse URL from tile/…"),
// so nothing paints. Such styles must be fetched and their sources rewritten to
// absolute tile URLs before ``setStyle`` sees them. IGN and swisstopo publish
// MapLibre-native styles that load straight from their URL, so this only kicks
// in for the keys listed here.
const ESRI_BASEMAP_KEYS = new Set(['basemap_at']);

// Resolve a basemap (key, url) to a value ``setStyle``/the Map constructor
// accepts. Native basemaps pass through as the URL string. ESRI basemaps are
// fetched and each vector source's relative ``url`` is swapped for an absolute
// ``tiles`` template following the ArcGIS VectorTileServer convention
// (``<service>/tile/{z}/{y}/{x}.pbf``). Returns a Promise in the ESRI case.
async function resolveBasemapStyle(key, url) {
  if (!ESRI_BASEMAP_KEYS.has(key)) return url;
  const style = await (await fetch(url)).json();
  for (const src of Object.values(style.sources || {})) {
    if (src && src.type === 'vector' && src.url && !src.tiles) {
      src.tiles = [src.url.replace(/\/?$/, '/') + 'tile/{z}/{y}/{x}.pbf'];
      delete src.url;
    }
  }
  return style;
}

// SNOW-483: build the inline fallback style swapped in when the native
// basemap style JSON can't be fetched (offline — the SW deliberately treats
// the third-party style URL as network-only). An empty ``sources``/``layers``
// pair plus a single background layer is enough to make MapLibre fire
// ``load`` so the existing overlay-install path runs against the SW-cached
// regions GeoJSON + ratings — a plain coloured map beats a blank one.
// ``background-color`` is read from the ``--color-bg`` design token at
// runtime because MapLibre paint properties can't reference CSS ``@theme``
// tokens directly (see the favourites ``icon-color`` comment above); the
// literal hex fallback matters because the e2e environment doesn't compile
// CSS, so the token can resolve to an empty string there.
//
// ``glyphs`` must be declared even though nothing will resolve it offline:
// the overlay install path adds symbol layers with a ``text-field`` (region
// labels), and MapLibre's style validator rejects any ``text-field`` layer
// on a style with no ``glyphs`` template — the layer is silently dropped and
// every subsequent read of it (e.g. ``getFilter``) throws. A same-origin
// placeholder satisfies the validator; the label glyphs then simply 404
// while degraded, the same harmless failure mode SNOW-478 already accepts
// for a basemap whose glyph server doesn't serve a requested font.
function buildFallbackStyle() {
  // SNOW-1334: read off the map surface, not <html>, so the fallback
  // ground is light in dark mode like everything else on the map.
  const surface = document.querySelector('.map-surface-light') || document.documentElement;
  const bg = getComputedStyle(surface)
    .getPropertyValue('--color-bg')
    .trim() || '#f2f0ec';
  return {
    version: 8,
    name: 'snowdesk-offline-fallback',
    glyphs: `${window.location.origin}/static/fonts/{fontstack}/{range}.pbf`,
    sources: {},
    layers: [
      { id: 'snowdesk-offline-fallback-bg', type: 'background', paint: { 'background-color': bg } },
    ],
  };
}

// SNOW-610: the offline basemap-download block that used to sit here —
// pinned-cache helpers, the downloaded-area records, the byte budget and
// its eviction path, the failure toasts, the on-map progress grid and the
// `runPinnedDownload` delegator — now lives in
// static/js/map_basemap_downloads.js, which loads immediately before this
// file. Its declarations are still reachable here as bare identifiers:
// classic scripts share one global lexical scope.

// True while timelapse playback is running. Set directly by timelapseInit()'s
// start() and stop() functions; after each mutation those functions also
// dispatch ``snowdesk:timelapse-state`` so the main IIFE can call
// clearTooltip(). The main IIFE reads IS_PLAYING to suppress a region or
// resort selection change from a tap on the map while a timelapse is
// running (map.js's click handler and its resort-hit branch).
let IS_PLAYING = false;

// Resolved by the main IIFE once the MapLibre style has loaded and the
// regions source has been added. Sibling IIFEs that need to call
// setFeatureState during boot (e.g. the scrubber on /map/?d=...) await
// this before painting; user-triggered IIFEs (timelapse) don't need to,
// since the user can't click before the map is up.
let resolveMapReady = null;
const MAP_READY_PROMISE = new Promise((r) => { resolveMapReady = r; });

// SNOW-1450: the pitch a link's own camera (`?at=`) asked for, when it
// asked for a tilt; null otherwise. map.js sets it at boot, before it
// strips `at` from the address bar, so map_view_3d.js can still tell a
// linked tilt (kept as it boots into 3-D) from a stored or default one
// (eased to the opening tilt).
let LINKED_PITCH = null;

// SNOW-610: the one explicit channel to this file's shared state.
//
// Every declaration above is a top-level `let`/`const` in a CLASSIC script.
// That puts it in the global LEXICAL scope — another classic script can read
// it as a bare identifier — but NOT on `window`. The distinction is invisible
// until you rely on the wrong half of it: `map_layer_sync_status.js` read
// `window.MAP` for its entire life and always got `undefined` (finding M1),
// while `favourites.js` and `map_edit_resorts.js` reach the same handle
// successfully through `typeof MAP !== 'undefined' ? MAP : null` — an idiom
// that works, reads like defensive noise, and is impossible to grep for.
//
// So the state gets one named, greppable owner. Consumers use this; the 86
// internal references in this file keep using the bare identifiers, because
// rewriting them would be a large diff with no reader benefit — the
// declarations are right here.
//
// `map_edit_resorts.js` is also deliberately left on the bare identifier: it
// reaches `MAP` at ~30 sites, is staff-only (`edit_mode`), and has no unit
// coverage, so a mechanical rewrite there would be churn carrying real
// regression risk and no reader benefit. The two consumers converted are the
// ones where it pays: `map_layer_sync_status.js`, which had the actual M1
// bug, and `favourites.js`, which needed one line changed.
//
// FROZEN SURFACE, MUTABLE VALUES. `Object.freeze` stops anything replacing or
// adding an accessor; the accessors themselves still read and write the live
// bindings. A frozen plain-data object would have been wrong — `map` is null
// until the style loads, and the whole point is that late writers can set it.
//
// Splitting this file (SNOW-610) needs this to exist FIRST. The review's plan
// puts the state promotion in step 2, after extracting the basemap-download
// block — but that block is where `MAP`, `FEATURE_BY_ID` and `COUNTRY_STATE`
// are declared, so extracting it first would
// take the state out of the file that still needs it and leave the remaining
// IIFEs reading bare identifiers that no longer exist.
window.snowdeskMapState = Object.freeze({
  /** @returns {maplibregl.Map|null} The map, or null before the style loads. */
  get map() {
    return MAP;
  },
  set map(value) {
    MAP = value;
  },

  /** @returns {Promise<void>} Resolves once the regions source is added. */
  get ready() {
    return MAP_READY_PROMISE;
  },

  /** @returns {Object} MapLibre feature id → feature, by region id. */
  get featureById() {
    return FEATURE_BY_ID;
  },
  /** @returns {Object} EAWS region id → feature. */
  get featureByRegionId() {
    return FEATURE_BY_REGION_ID;
  },

  /** @returns {Object} Country code → whether its regions are shown. */
  get countryState() {
    return COUNTRY_STATE;
  },

  /** @returns {boolean} Whether timelapse playback is running. */
  get isPlaying() {
    return IS_PLAYING;
  },
  set isPlaying(value) {
    IS_PLAYING = value;
  },

  /** @returns {Object} SNOW-897: overlay key → its MapLibre layer ids. */
  get overlayLayers() {
    return OVERLAY_LAYERS;
  },

  /**
   * SNOW-897: overlay key → the localStorage key persisting its switch.
   *
   * Published alongside ``overlayLayers`` so the pairing between the two is
   * checkable: a key with a switch but no layers is a control wired to
   * nothing, which is exactly the class of bug one merged table makes
   * findable and two separate ones hid.
   *
   * @returns {Object}
   */
  get overlayStorageKey() {
    return OVERLAY_STORAGE_KEY;
  },

  /**
   * SNOW-1450: the pitch the boot camera's `?at=` asked for, when above 0.
   *
   * Read by map_view_3d.js's boot, which keeps it rather than easing to
   * the opening tilt; `at` has left the address bar by then.
   *
   * @returns {number|null}
   */
  get linkedPitch() {
    return LINKED_PITCH;
  },
  set linkedPitch(value) {
    LINKED_PITCH = value;
  },
});
