/*
 * tests/js/_load_map_bundle.js — boot the split map.js under jsdom.
 *
 * SNOW-610 split static/js/map.js into thirteen classic scripts. In the
 * browser they share ONE global lexical scope, so `map_basemap_downloads.js`
 * reads `MAP` and `COUNTRY_STATE` — declared in `map_state.js` — as bare
 * identifiers. That is the whole load-order contract map.html encodes.
 *
 * `await import()` cannot reproduce it. Vitest evaluates each file as an ES
 * module, and a top-level `let`/`const` in an ES module is MODULE-scoped:
 * every cross-file bare identifier would be a ReferenceError, even though
 * the same files work perfectly when the browser loads them as classic
 * scripts. The tests were not wrong to import map.js before the split —
 * back then every reference was intra-file, so module scope was invisible.
 *
 * So this reads the files and evaluates them together in one function
 * scope, which is the closest faithful model of the browser's shared
 * lexical scope: cross-file bare identifiers resolve, `window.X = …`
 * assignments still escape to the global, and each call gets a fresh scope
 * so a suite can re-boot per test without "Identifier already declared"
 * (which is exactly what indirect `eval` into the real global scope would
 * have hit on the second `beforeEach`).
 *
 * Order is not cosmetic — it is map.html's order, and the reason the
 * declaration files come before map.js is that map.js's boot IIFE runs at
 * parse time and would otherwise read a binding still in its temporal dead
 * zone.
 *
 * SNOW-647: this list and the template's script tags have to agree, and
 * `tests/map/test_map_script_order.py` now enforces that rather than
 * asking. It renders the homepage, filters the scripts down to the entries
 * below, and fails if the two sequences differ — in either direction, and
 * including a new map module tagged in the template but never added here.
 * So adding a module means editing exactly two places, and forgetting one
 * of them is a red test rather than a map that silently stops booting.
 */

import { readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const STATIC_JS = path.resolve(
  path.dirname(fileURLToPath(import.meta.url)),
  '../../static/js',
);

/*
 * SNOW-656: the `*_core.js` modules `map.js` reads AT PARSE TIME, evaluated
 * ahead of the bundle exactly as map.html loads them ahead of it.
 *
 * Most cores are reached from a call site — `choropleth_core.js` from
 * `installRegionsLayers`, `search_core.js` from the search box — so a suite
 * that never exercises that path boots fine without them, and the ones that
 * do import them explicitly. `layer_visibility_core.js` is different:
 * `map.js`'s boot IIFE resolves the Bulletins preference through it while
 * seeding `overlayState`, so a bundle booted without it throws before any
 * test has run. That is a property of the bundle, not of any one suite, so
 * it belongs here rather than in an import every future suite has to
 * remember.
 *
 * `hatch_core.js` is here for the near-miss version of the same reason. It
 * IS reached from a call site — `installRegionsLayers`, which registers the
 * downloaded-overlay hatch image before adding the layer that names it —
 * but that call site is on the path of every suite that fires the `load`
 * handler, which is most of them, and the failure it produces without this
 * (`hatchPixels` of undefined, thrown from inside a MapLibre event handler)
 * names nothing a reader could act on.
 *
 * Deliberately declared BEFORE the bundle array below: SNOW-647's
 * `tests/map/test_map_script_order.py` parses that array out of this
 * file's text by splitting on its export statement, so anything above it is
 * invisible to that check — which is right, since these are not bundle
 * members and map.html loads them outside the bundle's contiguous run.
 * (That same parse is why this paragraph paraphrases the export rather than
 * quoting it: a second occurrence of the literal it splits on lands the
 * parse in the wrong half of the file and yields nothing.)
 */
const PARSE_TIME_CORES = [
  'layer_visibility_core.js',
  'hatch_core.js',
  // SNOW-1529: the same reason as hatch_core.js — installRegionsLayers
  // registers the sub-level dot images before the layer that names them.
  'dot_core.js',
  // SNOW-860: not a parse-time read — `map_basemap_downloads.js` reaches
  // `window.pwaBasemapAreas` from inside its own functions, never at load.
  // It is here for the other reason this list exists: it is a property of
  // the BUNDLE rather than of any one suite. Every read of what this device
  // has downloaded now goes through this module (`basemapDownloadedAreas`,
  // `_readCustomAreas`, `_readBaseLayers` all delegate), so a bundle booted
  // without it answers "nothing downloaded" to every such call — which no
  // suite would be asserting on purpose.
  'basemap_downloaded_areas.js',
  // SNOW-1308: not a parse-time read — `evictBasemapAreas` delegates to
  // `window.pwaBasemapAreaRemoval` at call time. Here for the same reason
  // as the line above: a bundle booted without it removes nothing, which
  // no suite would be asserting on purpose.
  'basemap_area_removal.js',
  // SNOW-898: not a parse-time read either — `map.js` reaches
  // `pwaCountryLoadCore` from inside `ensureCountryLoaded`. It is here for
  // the other reason this list exists: that function is on the `load` path
  // of every suite that fires the map's load handler, which is most of them,
  // and without this the failure is `planCountryFeeds of undefined` thrown
  // from inside a MapLibre event handler — which names nothing a reader
  // could act on.
  'country_load_core.js',
  // SNOW-737: `map.js`'s boot IIFE resolves the stored camera through
  // `pwaViewportCore.restore` while building the MapLibre constructor
  // options, so a bundle booted without it throws before any test has run —
  // the same reason `layer_visibility_core.js` is here.
  'map_viewport_core.js',
  // SNOW-1212: `map.js` reads ROUTE_SLOPE_MINZOOM off the shared route
  // drawing at parse time, and builds its route layers from it.
  'route_drawing_core.js',
  // SNOW-1731: not a parse-time read — `map.js` reaches `pwaMapLinesCore`
  // whenever the routes overlay installs or a line is selected. Here
  // because that overlay is on by default, so its install is on the `load`
  // path of every eligible suite.
  'map_lines_core.js',
  // SNOW-1290: not a parse-time read — `map.js` reaches
  // `pwaCommunityReportsCore` when it fetches and installs the "On the
  // ground" layer. Here because that layer is on by default, so the fetch
  // is on the `load` path of every suite that fires the load handler.
  'community_reports_core.js',
  // The legend's first tier. Not a parse-time read — `map_legend.js`
  // reaches `pwaMapLegendCore` only once the card is open — but a bundle
  // booted without it would answer every open with an untouched card.
  'map_legend_core.js',
  // SNOW-1449: `map.js`'s boot IIFE reads the view (flat or 3-D) through
  // `pwaMapViewCore` for the boot basemap and camera. It tolerates the
  // core's absence, but a bundle booted without it would boot every
  // stored pitch tilted, which is not the page's behaviour.
  'map_view_core.js',
  // SNOW-1521: not a parse-time read — `map.js`'s search box reaches
  // `pwaSearchResultTileCore` once per result row. Here because the tile
  // was map.js's own until then, so every suite that types into the search
  // box would otherwise throw `resultTile of undefined` from inside an
  // input handler, which names nothing a reader could act on.
  'search_result_tile_core.js',
  // SNOW-1531: `map.js`'s boot attaches the map's error handler from
  // `pwaMapSpriteNotice` at parse time.
  'map_sprite_notice.js',
  // SNOW-1542: not a parse-time read — `map.js` reaches
  // `pwaRouteUploadCore` from its load handler's deep-link read and from a
  // pending route's Save. Here because that read is on the `load` path of
  // every suite, and a bundle booted without it would offer no Save on a
  // shared route, which no suite would be asserting on purpose.
  'route_upload_core.js',
  // SNOW-1744: not a parse-time read — `map.js` reaches
  // `pwaMapAddressCore` when a region, resort or weather point is
  // selected. Here because a bundle booted without it falls back to the
  // old address writes, which no suite would be asserting on purpose.
  'map_address_core.js',
];

/** map.html's script order for the map bundle. */
export const MAP_BUNDLE = [
  // Declarations — must precede map.js.
  'map_state.js',
  'map_basemap_downloads.js',
  'map_shared.js',
  // The boot IIFE.
  'map.js',
  // Surfaces, in the order they held inside the single file.
  'map_scrubber.js',
  'map_legend.js',
  'map_timelapse.js',
  'map_basemap_picker.js',
  'map_region_download.js',
  'map_custom_download.js',
  'map_geolocate.js',
  'map_season_ribbon.js',
  // SNOW-801: the region + date panel. After `map_season_ribbon.js`, which owns
  // the #region-readout chip it hangs off.
  'map_region_panel.js',
  // SNOW-792: the map's date picker. After `map_scrubber.js`, which owns the
  // `snowdesk:scrub-to` listener it dispatches into.
  'map_calendar.js',
];

/**
 * Evaluate the map bundle in one shared scope.
 *
 * Call it where a suite used to `await import('../../static/js/map.js')`,
 * AFTER the `*_core.js` modules it depends on (those are real modules and
 * publish themselves on `window`, so they keep their own `import`).
 *
 * @param {string[]} files Filenames under static/js, in load order.
 * @returns {void}
 */
export function loadMapBundle(files = MAP_BUNDLE) {
  const source = PARSE_TIME_CORES.concat(files)
    .map((name) => `//# ${name}\n${readFileSync(path.join(STATIC_JS, name), 'utf8')}`)
    .join('\n;\n');
  // eslint-disable-next-line no-new-func
  new Function(source)();
}
