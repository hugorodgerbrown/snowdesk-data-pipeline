/*
 * static/js/map_basemap_downloads.js — offline basemap download machinery.
 *
 * SNOW-610: extracted verbatim from map.js, which had grown to 9,192 lines.
 * This is a move, not a redesign — every function below is unchanged from
 * the block that used to sit between the basemap-style helpers and the
 * shared-state channel.
 *
 * What lives here: everything that answers "what is on this device, how
 * big is it, and what has to go to make room" — the pinned Cache Storage
 * bucket helpers, the `basemap.regions` / `basemap.customAreas` records,
 * the byte-budget planner and its eviction path, the failure toasts, the
 * on-map progress grid, and the thin delegator to
 * `basemap_download_runner.js`.
 *
 * SNOW-860 moved the READER out — `basemapDownloadedAreas`,
 * `pinnedBucketAreaIds` and the two `meta:app` record reads behind them
 * are `static/js/basemap_downloaded_areas.js` now, and the functions of
 * those names left here delegate to it. Everything that WRITES a record,
 * plans an eviction, runs a download or paints on the map stayed. The
 * reason is that /offline/ has to state what "Reset local data"
 * is about to delete, and it must read the same list the Manage downloads
 * sheet does — which it cannot do from this file, whose bare `MAP` /
 * `COUNTRY_STATE` / `RATINGS_URL` reads only resolve on the map page.
 *
 * LOAD ORDER MATTERS. This is a classic script, so its top-level `let` /
 * `const` land in the global lexical scope — readable from map.js as bare
 * identifiers, but NOT as `window.X` (the asymmetry behind SNOW-610's M1).
 * It must load BEFORE map.js, whose main IIFE runs at parse time. Nothing
 * here reads another file's binding at load time: `window.pwaBasemapDownloads`
 * and `PINNED_DOWNLOAD_DEPS` are both objects of arrow values, so every
 * cross-file read (`MAP`, `COUNTRY_STATE`, `RATINGS_URL`) happens when the
 * user triggers a download, long after every file has run.
 */

// SNOW-521: resolve the active basemap's vector-tile URLs — the same
// lookup `computeBasemapTileURLs` used to do before per-region download
// replaced viewport tile enumeration. Reads the *resolved* tile URLs off
// each vector source's runtime instance (`map.getSource(id).tiles`) rather
// than the static style JSON — a TileJSON-backed source only populates
// `tiles` once its tilejson fetch resolves. Returns null for a style with
// no vector sources (the offline fallback style, SNOW-483) or before the
// style has finished loading. `mapDownloadControlInit` substitutes these
// into a region's stored tile-index ranges
// (`pwaBasemapDownloadCore.rangesToTileURLs`) rather than enumerating
// anything itself.
//
// SNOW-843: EVERY vector source, and every URL of each — not the first
// source's first URL, which is what this returned for its whole life. Both
// halves of that were wrong against a real multi-source style, and the
// swisstopo winter style is one:
//
//   - it declares TWO vector sources (`ch.swisstopo.relief.vt` and
//     `ch.swisstopo.base.vt`), and stopping at the first meant a download
//     pinned the relief and never fetched a single base tile — an offline
//     map of hillshade with no roads, labels or features;
//   - each source lists FIVE hosts (`vectortiles0-4.geo.admin.ch`) that
//     MapLibre round-robins between per tile, so four in five of the tiles
//     that WERE pinned sat under a URL the map would never ask for.
//
// The shape is `pwaBasemapDownloadCore.tileSources`' — one array of URL
// templates per source, in style order — and every consumer of it goes
// through that module rather than indexing in here.
//
// The style must be PARSED, not idle: this reads `map.getStyle()` (which
// MapLibre answers as soon as the style document is parsed) instead of
// gating on `map.isStyleLoaded()`. That one is `Style.loaded()`, which is
// also false while ANY source has a tile in flight, so a tap made while
// the map was still drawing — or straight after a region was framed —
// found no basemap and failed the run with "check your connection". The
// weekly offline suite caught it on 9 Nov 2026 and production on 12 Nov.
// A vector source still waiting on its TileJSON is the one thing that is
// genuinely unsettled, and it answers null (not a short list, which would
// save half a basemap).
//
// Only sources the service worker can FETCH are listed. SNOW-1460 splices
// an `osmclip://` source into the winter style, drawn by a page-side
// protocol handler; its templates are not URLs, and listing them sent
// hundreds of unfetchable "tiles" to the worker and left the area
// Incomplete. What that handler reads (OpenFreeMap's tiles) is saved with
// the foreign map when the ground needs one (SNOW-1478).
function activeBasemapTileSources(map) {
  const sources = _fetchableBasemapSources(map);
  if (!sources) return null;
  const tiles = sources.map((source) => source.urls);
  return tiles.length ? tiles : null;
}

/**
 * The live style's basemap vector sources that the service worker can
 * fetch, each with its resolved tile templates and runtime source.
 *
 * @param {object|null} map The live MapLibre map.
 * @returns {Array<{id: string, urls: string[], runtime: object}>|null} Null
 *   while the style is unparsed or a source's TileJSON is still unread.
 */
function _fetchableBasemapSources(map) {
  if (!map || typeof map.getStyle !== 'function') return null;
  let style;
  try {
    style = map.getStyle();
  } catch (_err) {
    return null;
  }
  if (!style || !style.sources) return null;
  const core = self.pwaBasemapDownloadCore;
  const sources = [];
  for (const sourceId of Object.keys(style.sources)) {
    const spec = style.sources[sourceId];
    if (!spec || spec.type !== 'vector') continue;
    const runtime = map.getSource(sourceId);
    const tiles = runtime && Array.isArray(runtime.tiles) ? runtime.tiles : null;
    if (!tiles) {
      // Declared through a TileJSON not read yet: unsettled, not absent.
      if (typeof spec.url === 'string' && spec.url) return null;
      continue;
    }
    const urls = tiles.filter(
      (url) =>
        typeof url === 'string' && url && (!core || core.isFetchableTileTemplate(url)),
    );
    if (urls.length) sources.push({ id: sourceId, urls: urls, runtime: runtime });
  }
  return sources;
}

// SNOW-645: the settings.BASEMAP_STYLES key of the basemap currently
// selected in the picker, read off the checked radio row that map.js:150-159
// sets on boot and map_basemap_picker.js:285-291 maintains on every change.
// Display-only — unlike activeBasemapTileSources above, which reads the
// *rendered* style and is what beforeWarm uses to decide eviction, this
// reads the *picker DOM*, which map_basemap_picker.js updates SYNCHRONOUSLY
// on click, before MapLibre's asynchronous setStyle() has actually loaded
// the new style. So for the moment between those two, this LEADS the
// render rather than lagging it: it already reports the newly-picked key
// while activeBasemapTileSources still resolves the outgoing style's
// template. A download triggered in that narrow window would therefore
// record the new key against tiles that were actually fetched from the
// OLD basemap — display-only is what keeps that mismatch harmless: nothing
// here feeds the eviction decision, which stays template-only. SNOW-868's
// per-basemap zoom band is template-only for the same reason (see
// `resolveBaseLayerPlan`'s `bandKey`); anything else that comes to depend
// on which basemap is on screen has to make that choice consciously.
// Returns null with no menu, or no checked row (nothing has resolved yet).
function activeBasemapKey() {
  const basemapMenu = document.getElementById('basemap-menu');
  if (!basemapMenu) return null;
  const checked = basemapMenu.querySelector(
    '.basemap-menu-item[data-basemap-key][aria-checked="true"]',
  );
  return (checked && checked.dataset.basemapKey) || null;
}

// SNOW-645: lazily built {key: label} map, read off the basemap picker's
// own rendered buttons rather than duplicating apps/public/views.py's
// _BASEMAP_LABELS in JS — that keeps every caller showing the SAME
// server-translated string the popover itself shows, with no new JS
// literal for tox -e i18n-lint to flag. Built once and cached: the
// picker's markup is static for the life of the page, it never re-renders.
// Shared module scope rather than a per-caller copy — the Manage downloads
// sheet (map_downloads_manager.js) and the region roundel's "downloaded
// under another basemap" state (map_region_download.js) both need it, and
// a second implementation would be the same lookup written twice.
let _basemapLabelsByKey = null;

/**
 * The picker's basemap label for `key`, or '' if the picker has no
 * matching row (an unrecognised key, or a picker-invisible one like
 * `swisstopo_light` — see `_BASEMAP_LABELS`'s own docstring).
 *
 * @param {string} key
 * @returns {string}
 */
function basemapLabel(key) {
  if (!_basemapLabelsByKey) {
    _basemapLabelsByKey = {};
    const menu = document.getElementById('basemap-menu');
    if (menu) {
      // Iterates every [data-basemap-key] row and compares dataset.basemapKey
      // — never interpolates a stored key into a CSS selector, which would
      // be an injection risk if a key ever contained selector syntax.
      menu.querySelectorAll('[data-basemap-key]').forEach((btn) => {
        const btnKey = btn.dataset.basemapKey;
        if (btnKey) _basemapLabelsByKey[btnKey] = self.pwaStrings.collapse(btn.textContent);
      });
    }
  }
  // SNOW-1473: the overview past the border is named as the Winter map.
  const core = self.pwaBasemapDownloadCore;
  const named = core && typeof core.pickerBasemapKey === 'function' ? core.pickerBasemapKey(key) : key;
  return _basemapLabelsByKey[named] || '';
}

/**
 * Every basemap key the picker offers, in the order it offers them
 * (SNOW-832).
 *
 * The same source as `basemapLabel` above, and for the same reason:
 * `apps/map/views.py`'s `_BASEMAP_LABELS` is the single definition of
 * both the label AND the order (see `basemap_options`' own docstring —
 * the picker's display order is curated there, not in
 * `settings.BASEMAP_STYLES`), and duplicating the order into JS would be
 * a second list to keep in step with no test able to notice it drifting.
 *
 * The Manage downloads sheet is the caller: it groups its rows by basemap
 * (`basemap_manage_core.js`'s `groupRowsByBasemap`) and lists the groups
 * in the order the picker lists the basemaps, so the panel and the picker
 * read the same way round.
 *
 * NOT cached, unlike `basemapLabel`'s lookup: this is one DOM walk per
 * sheet open rather than one per row, and the cache is what would have to
 * be invalidated if the picker ever became dynamic.
 *
 * @returns {string[]} Empty with no picker in the document — the caller
 *   then falls back to first-appearance order, which is an order, just not
 *   the curated one.
 */
function basemapOrder() {
  const menu = document.getElementById('basemap-menu');
  if (!menu) return [];
  const keys = [];
  // Same iterate-and-compare shape as `basemapLabel`: never interpolates a
  // stored key into a selector.
  menu.querySelectorAll('[data-basemap-key]').forEach((btn) => {
    const key = btn.dataset.basemapKey;
    if (key && keys.indexOf(key) === -1) keys.push(key);
  });
  return keys;
}

// Hex floor for basemapIdentityColour below — the SAME green
// --color-sync-ok resolves to in light mode (src/css/main.css @theme).
// MapLibre paint values can't reference a CSS custom property at all, so
// every consumer of an identity colour (the download progress grid, the
// downloaded-areas overlay) has to read the live value off the document
// instead — this is the floor for the pathological case where even THAT
// comes back empty (no stylesheet loaded at all).
const DOWNLOAD_PROGRESS_COLOUR_FALLBACK = '#16a34a';

// SNOW-645: resolve `key` (a settings.BASEMAP_STYLES key, or null/unknown)
// to its identity colour, in the same three tiers as the CSS
// var(--color-basemap-…, var(--color-sync-ok)) fallback the swatch and
// roundel rules use (src/css/main.css, static/css/map.css) — kept in step
// with that fallback deliberately, since the failure mode (a stale
// output.css build with the token undefined) is identical here:
//   1. --color-basemap-<key, underscores to dashes> off the map surface (.map-surface-light, else the document root)
//      — the exact token those CSS rules read, so every surface (roundel,
//      sheet swatch, progress grid, downloaded-areas overlay) agrees.
//   2. --color-sync-ok — no key (unresolved picker), an unrecognised key,
//      or a stale build where tier 1's token isn't defined.
//   3. DOWNLOAD_PROGRESS_COLOUR_FALLBACK — tier 2 itself came back empty.
//
// @param {string | null} key
// @returns {string} A CSS colour value, never empty.
function basemapIdentityColour(key) {
  // SNOW-1334: off the map surface, where these colours are drawn — its
  // tokens are the light ones in both themes.
  const root = getComputedStyle(document.querySelector('.map-surface-light') || document.documentElement);
  if (key) {
    const value = root.getPropertyValue(`--color-basemap-${key.replace(/_/g, '-')}`).trim();
    if (value) return value;
  }
  return root.getPropertyValue('--color-sync-ok').trim() || DOWNLOAD_PROGRESS_COLOUR_FALLBACK;
}

// SNOW-492: sprite JSON/PNG URLs (1x and 2x) for `map`'s current style, if
// any. MapLibre's `sprite` style property is either a single base URL
// string or (multi-sprite styles) an array of `{id, url}` entries; both
// shapes are handled. Returns [] for a style with no sprite (the offline
// fallback style). Deliberately does not attempt to warm glyph PBFs —
// MapLibre only requests the specific unicode ranges the current labels
// use, and by the time a user reaches for "Cache this area" those ranges
// have almost always already been fetched (and cached, via the existing
// basemap stale-while-revalidate strategy) as a side effect of ordinary
// browsing; enumerating them ourselves would mean re-deriving MapLibre's
// own glyph-range logic for marginal benefit.
//
// SNOW-742: that reasoning still holds — this function still does not
// enumerate glyph ranges, and `activeBasemapGlyphPrefix` below does not
// either. But the conclusion it drew, that ordinary browsing therefore
// leaves the area covered, was wrong. Browsing caches those ranges into
// BASEMAP_CACHE, which is FIFO-trimmed to 600 entries, while pinned
// download buckets are never trimmed — so within a couple of sessions the
// glyphs get evicted and the area decays into geometry with no labels,
// its tiles still perfectly intact. The fix is not to enumerate but to
// PROMOTE: sw.js's `_promoteGlyphs` copies the already-cached entries into
// the pinned bucket at the end of a download, using the prefix below.
function computeBasemapSpriteURLs(map) {
  if (!map) return [];
  const style = map.getStyle && map.getStyle();
  const sprite = style && style.sprite;
  if (!sprite) return [];
  const bases = Array.isArray(sprite) ? sprite.map((s) => s.url) : [sprite];
  const urls = [];
  for (const base of bases) {
    if (typeof base !== 'string') continue;
    urls.push(`${base}.json`, `${base}.png`, `${base}@2x.json`, `${base}@2x.png`);
  }
  return urls;
}

/**
 * SNOW-742: the URL prefix every glyph request for `map`'s current style
 * shares — its `glyphs` template truncated at the first placeholder.
 *
 * A style's `glyphs` looks like
 * `https://tiles.example/fonts/{fontstack}/{range}.pbf`, so everything before
 * `{fontstack}` is a prefix that matches every glyph URL for that style and
 * nothing else. That is all `_promoteGlyphs` (sw.js) needs: it is selecting
 * already-cached entries out of BASEMAP_CACHE, not constructing URLs, so it
 * never has to know which fontstacks or ranges exist.
 *
 * Returns '' when the style has no `glyphs` (the offline fallback style), or
 * when the template has no placeholder at all — a prefix of the whole string
 * would match only an exact URL, and a prefix of '' would match EVERY entry
 * in the passive cache and promote the lot. Both cases mean "promote
 * nothing", which is what the empty string tells the worker.
 *
 * @param {object|null} map
 * @returns {string}
 */
function activeBasemapGlyphPrefix(map) {
  if (!map) return '';
  const style = map.getStyle && map.getStyle();
  const glyphs = style && style.glyphs;
  if (typeof glyphs !== 'string') return '';
  const brace = glyphs.indexOf('{');
  if (brace <= 0) return '';
  return glyphs.slice(0, brace);
}

/**
 * SNOW-843: every TileJSON document the live style's vector sources are
 * declared by — `style.sources[id].url`, absolute.
 *
 * A vector source can name its tiles in two ways: inline (`tiles: [...]`)
 * or by pointing at a TileJSON document (`url: "…/tiles.json"`) that
 * carries the array. swisstopo uses the second form for both its sources,
 * and that document is a HARD dependency of rendering: with it uncached,
 * MapLibre offline cannot learn a single tile URL, so the pinned tiles are
 * unreachable and the basemap is blank however complete the download was.
 *
 * Browsing does cache it — it is served from the style's own (allowlisted)
 * origin, so `_basemapStaleWhileRevalidate` writes it into `BASEMAP_CACHE`
 * — but that cache is FIFO-trimmed to `BASEMAP_CACHE_MAX_ENTRIES` while
 * pinned buckets never are. This is the glyph decay SNOW-742 fixed, one
 * document further up: a couple of browsing sessions evict it and the
 * downloaded area quietly stops rendering. So a download pins it outright
 * rather than relying on the passive copy surviving.
 *
 * @param {object|null} map
 * @returns {string[]} Empty for a style still settling, or one whose
 *   sources all declare their tiles inline (nothing to fetch).
 */
function activeBasemapSourceDocumentURLs(map) {
  // Parsed, not idle — see `activeBasemapTileSources`.
  if (!map || typeof map.getStyle !== 'function') return [];
  const style = map.getStyle();
  if (!style || !style.sources) return [];
  const urls = [];
  for (const sourceId of Object.keys(style.sources)) {
    const source = style.sources[sourceId];
    if (!source || source.type !== 'vector') continue;
    if (typeof source.url !== 'string' || !source.url) continue;
    try {
      urls.push(new URL(source.url, window.location.href).toString());
    } catch (_err) {
      // A mapbox:// or otherwise unresolvable reference is not something
      // this can fetch; MapLibre resolving it is a case this project has
      // never had, and inventing a URL for it would pin a 404.
    }
  }
  return urls;
}

/**
 * SNOW-844: every RENDER dependency of the live style — the documents a
 * pinned area needs in its bucket to draw at all, beyond its tiles.
 *
 * Three things, and they are the three a download already fetches: the
 * active basemap's style document, its sprite JSON+PNG at 1x and 2x
 * (`computeBasemapSpriteURLs`), and the TileJSON each vector source is
 * declared by (`activeBasemapSourceDocumentURLs` — SNOW-843).
 *
 * It exists because those three pushes used to live inside
 * `assembleBasemapDownloadFeedURLs` alone, where only the DOWNLOAD could
 * see them. SNOW-844's probe has to check the same list, and a second copy
 * of it is precisely the drift SNOW-843 was: what the download fetched and
 * what the done-probe checked disagreed, and every surface reported the
 * download's answer. So this is the one definition, and
 * `assembleBasemapDownloadFeedURLs` below now calls it rather than
 * repeating it.
 *
 * SNOW-847: glyph ranges ARE now part of this list, reversing SNOW-844's
 * exclusion. That exclusion was correct for as long as glyphs arrived by
 * PROMOTION out of the passive cache (`sw.js`'s `_promoteGlyphs`): a
 * promoted set is whatever the user's browsing happened to have cached, so
 * checking it reported a failure no repair could ever clear. Now the
 * download FETCHES a fixed set (`glyphURLs`), the same list is checkable by
 * value on both sides, and a missing range is a real, repairable gap —
 * which is the condition SNOW-844's own exclusion note named as what would
 * have to change first.
 *
 * @param {object|null} map The live MapLibre map. Reading it is exactly
 *   why this composer stays here rather than moving into
 *   `basemap_download_core.js`, which is a dependency-free pure IIFE by
 *   contract (its own header).
 * @returns {string[]} Possibly empty — a style still settling yields no
 *   source documents, and a basemap picker that has not resolved yields no
 *   style URL. An empty list is the UNKNOWN case, never "nothing is
 *   missing"; every caller reads it that way.
 */
function activeBasemapRenderDependencyURLs(map) {
  const urls = [];
  const activeBasemap = document.querySelector(
    '#basemap-menu .basemap-menu-item[data-basemap-url][aria-checked="true"]',
  );
  if (activeBasemap && activeBasemap.dataset.basemapUrl) {
    urls.push(activeBasemap.dataset.basemapUrl);
  }
  urls.push(...computeBasemapSpriteURLs(map));
  urls.push(...activeBasemapSourceDocumentURLs(map));
  urls.push(...activeBasemapGlyphURLs(map));
  return urls;
}

/**
 * SNOW-847: every glyph URL the active style's labels can need, from the
 * fixed range set `basemap_download_core.js` documents.
 *
 * Here rather than in the core module for the same reason
 * `activeBasemapRenderDependencyURLs` is: it reads the live map. The
 * enumeration itself is pure and lives in the core, where
 * `tests/js/test_basemap_download_core.js` can reach it.
 *
 * @param {object|null} map The live MapLibre map.
 * @returns {string[]} Empty for a map whose style has not settled, or a
 *   style declaring no `glyphs` template — both read as UNKNOWN by every
 *   caller, never as "no glyphs needed".
 */
function activeBasemapGlyphURLs(map) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !map || typeof map.getStyle !== 'function') return [];
  return core.glyphURLs(map.getStyle());
}

/**
 * SNOW-1728: the steepest-ground-within-40-m tiles this page saves, which
 * the Swiss risk colours are rated by. They ride with the terrain-class
 * tiles, on the same `terrain` flag and in the same lists, whatever the
 * reader's choice of slope, so the choice can change offline. The template
 * is the attribute map.js fetches from, and is there only while
 * `settings.TERRAIN_MSA_TILE_URL` is set.
 *
 * @returns {{template: string, bounds: number[], minZ: number, maxZ: number,
 *   covers: (function(number, number, number): boolean)|null}|null} Null
 *   where the page saves none.
 */
function terrainMsaTiles() {
  const core = self.pwaBasemapDownloadCore;
  const msa = self.pwaTerrainMsaCore;
  const mapEl = document.getElementById('map');
  const template = (mapEl && mapEl.dataset.terrainMsaTileUrl) || '';
  if (!core || !msa || !template || !terrainClassTileTemplate()) return null;
  return {
    template,
    bounds: msa.BOUNDS,
    minZ: msa.MIN_ZOOM,
    maxZ: msa.MAX_ZOOM,
    covers: core.swissTileTest(self.pwaSwisstopoExtent && self.pwaSwisstopoExtent.EXTENT),
  };
}

/**
 * SNOW-1072: the terrain-class tile URLs covering one download blob — the
 * tiles the terrain filter (SNOW-978) paints from.
 *
 * The template comes from `#map`'s `data-terrain-class-tile-url`, the same
 * attribute map.js's filter reads its own fetch template from, so the URL
 * pinned here is the URL the filter will ask for. The view renders it only
 * while `settings.TERRAIN_CLASS_TILE_URL` is set, so an environment with
 * the filter off pins nothing. The coverage rectangle, the outline inside
 * it (`tileInCoverage`, SNOW-1459) and the z12-14 band come from
 * `terrain_filter_core.js`, the one definition the filter itself uses.
 *
 * SNOW-1728: and after them the steepest-ground-within-40-m tiles over the
 * same ground (`terrainMsaTiles`), where the page has them.
 *
 * @param {Object|null} blob The download blob, for its `z` row spans.
 * @returns {string[]} Empty when the filter is not configured, its core
 *   module has not loaded, or the blob carries no ranges.
 */
function activeTerrainClassTileURLs(blob) {
  const core = self.pwaBasemapDownloadCore;
  const terrain = self.pwaTerrainFilterCore;
  const template = terrainClassTileTemplate();
  if (!core || !terrain || !template) return [];
  const urls = core.terrainClassTileURLs(
    template,
    blob,
    terrain.COVERAGE_BOUNDS,
    terrain.MIN_ZOOM,
    terrain.MAX_ZOOM,
    terrain.tileInCoverage,
  );
  const msa = terrainMsaTiles();
  return msa
    ? urls.concat(core.terrainClassTileURLs(msa.template, blob, msa.bounds, msa.minZ, msa.maxZ, msa.covers))
    : urls;
}

/**
 * SNOW-1072: what the terrain-class tiles over one blob cost, in MB — the
 * figure the size readouts state on their own line and the runner adds to
 * its quota and budget pre-flights.
 *
 * @param {Object|null} blob
 * @param {string[]} [keys] SNOW-1478: the maps the download saves
 *   (`downloadBasemapKeys`); elevation is priced where the primary one is
 *   the 3D map. Omitted, the map on screen.
 * @returns {number} 0 when terrain data is unavailable here.
 */
function terrainClassMbForBlob(blob, keys) {
  const core = self.pwaBasemapDownloadCore;
  const terrain = self.pwaTerrainFilterCore;
  if (!core || !terrain || !terrainClassTileTemplate()) return 0;
  const classMb = core.terrainClassMb(
    core.terrainClassTileCount(
      blob,
      terrain.COVERAGE_BOUNDS,
      terrain.MIN_ZOOM,
      terrain.MAX_ZOOM,
      terrain.tileInCoverage,
    ),
  );
  // SNOW-1453: and the elevation tiles, folded into the one terrain figure,
  // where the run would pin them (the 3D basemap). Still swissALTI3D's box
  // (SWISS_BOUNDS): SNOW-1459 widened the class tiles, not 3D's elevation.
  const elevationMb = downloadPinsElevation(keys)
    ? core.elevationMb(core.elevationTileCount(blob, terrain.SWISS_BOUNDS))
    : 0;
  // SNOW-1728: and the steepest-ground-within-40-m tiles.
  const msa = terrainMsaTiles();
  const msaMb = msa
    ? core.terrainMsaMb(core.terrainClassTileCount(blob, msa.bounds, msa.minZ, msa.maxZ, msa.covers))
    : 0;
  return classMb + elevationMb + msaMb;
}

/**
 * SNOW-1072: what the terrain-class tiles over a piece of ground cost, in
 * MB, BEFORE its blob is known — the region roundel's case, whose blob is
 * fetched only once the run's pre-flights have passed.
 *
 * Two upper bounds, and the smaller one wins: the class tiles over the
 * ground's bounding box clipped to the tileset's coverage rectangle and
 * outline (zero for a region outside it; SNOW-1459), and the ground's own
 * tile count (every class tile is one of the download's tiles, so there
 * can never be more). Both over-read, which is the safe direction for an
 * "up to" figure. The elevation half clips to swissALTI3D's box instead.
 *
 * @param {number[]|null} bbox `[west, south, east, north]`.
 * @param {number} [maxTiles] The download's own tile count, when known.
 * @param {string[]} [keys] SNOW-1478: the maps the download saves.
 * @returns {number} 0 when terrain data is unavailable here.
 */
function terrainClassMbForGround(bbox, maxTiles, keys) {
  const core = self.pwaBasemapDownloadCore;
  const terrain = self.pwaTerrainFilterCore;
  if (!core || !terrain || !terrainClassTileTemplate() || !bbox) return 0;
  const clipped = core.intersectBBox(bbox, terrain.COVERAGE_BOUNDS);
  if (!clipped) return 0;
  // The box's tile ranges walked as a blob, so the outline test is the one
  // the download itself applies.
  let count = core.terrainClassTileCount(
    { z: core.tileRangesForBBox(clipped, terrain.MIN_ZOOM, terrain.MAX_ZOOM) },
    null,
    terrain.MIN_ZOOM,
    terrain.MAX_ZOOM,
    terrain.tileInCoverage,
  );
  if (Number.isFinite(maxTiles) && maxTiles >= 0) count = Math.min(count, maxTiles);
  const swiss = core.intersectBBox(bbox, terrain.SWISS_BOUNDS);
  const elevationMb = swiss ? elevationMbForGround(swiss, maxTiles, keys) : 0;
  // SNOW-1728: and the steepest-ground-within-40-m tiles, bounded alike.
  const msa = terrainMsaTiles();
  const msaBox = msa ? core.intersectBBox(bbox, msa.bounds) : null;
  let msaCount = 0;
  if (msa && msaBox) {
    msaCount = core.terrainClassTileCount(
      { z: core.tileRangesForBBox(msaBox, msa.minZ, msa.maxZ) }, null, msa.minZ, msa.maxZ, msa.covers,
    );
    if (Number.isFinite(maxTiles) && maxTiles >= 0) msaCount = Math.min(msaCount, maxTiles);
  }
  return core.terrainClassMb(count) + elevationMb + core.terrainMsaMb(msaCount);
}

/**
 * SNOW-1453: what the elevation tiles over a piece of ground cost, in MB,
 * before its blob is known — `terrainClassMbForGround`'s half for them.
 *
 * The same two upper bounds: the z10-13 tiles over the box (no more than
 * the download's own tile count, since each is one of its cells), plus
 * the z7-9 tiles over the box, which hold every parent.
 *
 * @param {number[]} clipped The ground's box, clipped to swissALTI3D's box
 *   (SWISS_BOUNDS).
 * @param {number} [maxTiles] The download's own tile count, when known.
 * @param {string[]} [keys] SNOW-1478: the maps the download saves.
 * @returns {number} 0 where the page pins no elevation tiles, or the
 *   download's primary map is not the 3D one.
 */
function elevationMbForGround(clipped, maxTiles, keys) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !downloadPinsElevation(keys)) return 0;
  const [bandMin, bandMax] = core.ELEVATION_BAND;
  let band = core.tileCount(core.tileRangesForBBox(clipped, bandMin, bandMax));
  if (Number.isFinite(maxTiles) && maxTiles >= 0) band = Math.min(band, maxTiles);
  const parents = core.tileCount(
    core.tileRangesForBBox(clipped, core.ELEVATION_PARENT_MIN_ZOOM, bandMin - 1),
  );
  return core.elevationMb(band + parents);
}

/**
 * SNOW-1453: the elevation tiles' `{z}/{x}/{y}` template, or `''` where
 * the page has no 3D view (`map_3d_view` off renders no
 * `#map-view-toggle`), so nothing is pinned there. The same attribute the
 * 3D view's loader reads its template from, so a pinned URL is the URL it
 * asks for.
 *
 * @returns {string}
 */
function elevationTileTemplate() {
  const toggle = document.getElementById('map-view-toggle');
  return (toggle && toggle.dataset.demTileUrl) || '';
}

/**
 * SNOW-1453 review: whether a download on `basemapKey` pins elevation
 * tiles here — the page has the 3D view, and the basemap is the one 3D is
 * drawn on (`pwaBasemapDownloadCore.elevationBasemap`). An area on any
 * other basemap could not draw 3D offline, as entering it swaps basemap.
 * The size estimates and the "terrain and 3D data" wording ask the same.
 *
 * @param {string|null|undefined} basemapKey
 * @returns {boolean}
 */
function elevationPinnedOn(basemapKey) {
  const core = self.pwaBasemapDownloadCore;
  return !!elevationTileTemplate() && !!core && typeof core.elevationBasemap === 'function' &&
    core.elevationBasemap(basemapKey);
}

/**
 * SNOW-1453: the elevation tile URLs one download blob implies — the run's
 * list. Empty where the page pins none, or for a run on a basemap other
 * than the 3D one.
 *
 * @param {Object|null} blob The download blob, for its `z` row spans.
 * @param {string|null} [basemapKey] The run's basemap; the active one when
 *   omitted.
 * @returns {string[]}
 */
function activeElevationTileURLs(blob, basemapKey) {
  const core = self.pwaBasemapDownloadCore;
  const terrain = self.pwaTerrainFilterCore;
  const template = elevationTileTemplate();
  if (!core || !terrain || !template) return [];
  if (!elevationPinnedOn(basemapKey === undefined ? activeBasemapKey() : basemapKey)) return [];
  return core.elevationTileURLs(template, blob, terrain.SWISS_BOUNDS);
}

/**
 * SNOW-1453: the elevation tiles ONE recorded area should hold, on its
 * `terrain` flag — `areaTerrainClassTileUrls`'s twin, through the core's
 * `areaElevationTileURLs`.
 *
 * @param {Object|null} record A `basemap.regions` / `basemap.customAreas`
 *   entry, or a Manage downloads row carrying the same fields.
 * @param {string} [template] The template to derive under; today's when
 *   omitted. The prune passes a superseded record's own stamp.
 * @returns {string[]} Empty for an area without terrain data, or a page
 *   that pins no elevation tiles.
 */
function areaElevationTileUrls(record, template) {
  const core = self.pwaBasemapDownloadCore;
  const terrain = self.pwaTerrainFilterCore;
  const dem = template || elevationTileTemplate();
  if (!core || !terrain || !dem) return [];
  return core.areaElevationTileURLs(record, dem, terrain.SWISS_BOUNDS);
}

/**
 * SNOW-1072: the class tileset's `{z}/{x}/{y}` template, or `''` while the
 * terrain filter is not configured for this page.
 *
 * @returns {string}
 */
function terrainClassTileTemplate() {
  const mapEl = document.getElementById('map');
  return (mapEl && mapEl.dataset.terrainClassTileUrl) || '';
}

/**
 * SNOW-1072: whether this page can include terrain data in a download at
 * all — the class tileset is configured and the filter's core has loaded.
 * Every download runs without terrain when it cannot.
 *
 * @returns {boolean}
 */
function terrainDataAvailable() {
  return !!terrainClassTileTemplate() && !!self.pwaTerrainFilterCore;
}

/**
 * SNOW-1072: whether a NEW download includes the terrain-class tiles.
 * Every download includes them wherever terrain data is available, so the
 * terrain filter works offline in any area on this device. There was a
 * "Terrain data" switch for this on the Downloads sheet, off by default;
 * Hugo removed it (4 Nov 2026), so terrain comes with every download.
 * What a download actually included is still recorded per area
 * (`terrain` on its record and its account row). An area downloaded
 * without terrain reads so until a sync adds it (`_addMissingTerrain`,
 * SNOW-1483).
 *
 * @returns {boolean}
 */
function terrainDataPreferred() {
  return terrainDataAvailable();
}

/**
 * SNOW-1072: the terrain-class tiles ONE recorded area should hold, derived
 * from its record rather than read out of it, and gated on the record's own
 * `terrain` flag. (SNOW-692's `areaSlopeTileUrls` did the same for the
 * swisstopo slope raster until SNOW-1073 removed that layer; the class
 * tiles are what the slope layer paints from now.)
 *
 * Derived, not recorded: the list is a pure function of ground the record
 * already describes plus page-level constants (the template, the tileset's
 * rectangle and its zoom band), so recording it would store nothing the
 * probe cannot recompute. What IS recorded is the flag, because it is the
 * user's choice and no probe can recover a choice. An area without it holds
 * no class tiles and is never judged on them; an area with it is
 * `incomplete` until it holds every one.
 *
 * The two area kinds describe their ground differently, which is the only
 * reason this needs to know which it is holding:
 *
 *   - a REGION record carries the run's own `z` row spans, the same shape
 *     `blobFullyCached` is handed at the tile-probe call sites;
 *   - a CUSTOM area carries `bbox` + `band` and no `z` at all, because its
 *     tile set was never server-computed — `buildBlob` is the client-side
 *     twin that produced it in the first place, so it reproduces it here.
 *
 * The consequence of deriving rather than recording: the check asks what
 * TODAY'S code would fetch, not what that run did. If the tileset's
 * rectangle or template changes, every opted-in area re-reads against the
 * new set at once — the areas really would be missing tiles — but it is not
 * the same promise `deps` makes.
 *
 * @param {Object|null} record A `basemap.regions` / `basemap.customAreas`
 *   entry, or a Manage downloads row carrying the same fields.
 * @returns {string[]} Empty for an area without terrain data, an
 *   unconfigured filter, or a record with no ground to rebuild.
 */
function areaTerrainClassTileUrls(record) {
  // SNOW-1138: the rule itself lives in the core
  // (`areaTerrainClassTileURLs`), so the `/offline/` report — which loads
  // no map module — judges an opted-in area on exactly the tiles this
  // does. Only the three page-level inputs are this page's to supply.
  const core = self.pwaBasemapDownloadCore;
  const terrain = self.pwaTerrainFilterCore;
  const template = terrainClassTileTemplate();
  if (!core || !terrain || !template) return [];
  const urls = core.areaTerrainClassTileURLs(
    record,
    template,
    terrain.COVERAGE_BOUNDS,
    terrain.MIN_ZOOM,
    terrain.MAX_ZOOM,
    terrain.tileInCoverage,
  );
  // SNOW-1728: and the steepest-ground-within-40-m tiles, so an area
  // downloaded before them reads incomplete until a sync fetches them.
  const msa = terrainMsaTiles();
  return msa
    ? urls.concat(
        core.areaTerrainClassTileURLs(record, msa.template, msa.bounds, msa.minZ, msa.maxZ, msa.covers),
      )
    : urls;
}

/**
 * SNOW-1483: whether ONE recorded area should hold the terrain-class
 * tiles, whatever its own `terrain` flag says: this page fetches terrain
 * data (`terrainDataAvailable`) and the area's ground meets the tiles'
 * coverage, so a download today would save some. An area for which this
 * is false is never judged on terrain, and lists no Terrain row.
 *
 * @param {Object|null} record A `basemap.regions` / `basemap.customAreas`
 *   entry.
 * @returns {boolean}
 */
function terrainExpected(record) {
  if (!record || !terrainDataAvailable()) return false;
  return areaTerrainClassTileUrls({ ...record, terrain: true }).length > 0;
}

/**
 * SNOW-844: which render-dependency list to check ONE recorded area
 * against — the three-row resolution rule, in one place because three
 * surfaces apply it (both download controls and the Manage downloads
 * sheet) and a fourth would otherwise invent a fourth answer.
 *
 *   record's `deps` present   → the record's own list, whatever basemap
 *                               the row belongs to. It names what that
 *                               run actually fetched.
 *   absent, basemap IS active → derive it live from the loaded style.
 *   absent, basemap NOT active → NONE. Skip the check.
 *
 * The third row is the one that matters. A record written before this
 * ticket names no dependencies, and a style that is not loaded cannot be
 * asked what its sprite is — so for such an area we genuinely cannot
 * answer, and reporting `incomplete` would be the same class of lie as
 * today's false `done`, just pointing the other way. It resolves itself
 * the moment the user switches to that basemap (the roundel then probes
 * live and heals the record) or repairs.
 *
 * @param {string[] | null | undefined} recordedDeps The area's stored
 *   `deps`, as written by its own download run.
 * @param {boolean} basemapIsActive Whether the area's basemap is the one
 *   currently on screen — the only condition under which the live style
 *   can stand in for a record that names nothing.
 * @returns {string[]} Possibly empty, and an empty list means UNKNOWN:
 *   `pwaBasemapDownloadCore.missingRenderDependencies` answers `[]` for
 *   it, which every caller reads as "no claim", never as "complete".
 */
function areaRenderDependencyURLs(recordedDeps, basemapIsActive) {
  if (Array.isArray(recordedDeps) && recordedDeps.length > 0) return recordedDeps;
  if (basemapIsActive) return activeBasemapRenderDependencyURLs(MAP);
  return [];
}

/* -------------------------------------------------------------------- *
 * SNOW-1478: a download saves the map its ground needs, not only the one
 * on screen. Ground in Switzerland saves Swisstopo, whatever is on screen;
 * ground outside saves the map on screen where it covers that country,
 * OpenFreeMap otherwise (`basemapsForGround`, basemap_download_core.js).
 * A map that is not on screen is read from its documents — its style and
 * each vector source's TileJSON — rather than from the live MapLibre
 * style. See docs/decisions/swiss-downloads-save-the-swisstopo-map.md.
 * -------------------------------------------------------------------- */

/**
 * The picker row for one basemap key, or null.
 *
 * @param {string|null|undefined} key
 * @returns {HTMLElement|null}
 */
function _basemapPickerRow(key) {
  if (!key) return null;
  const rows = document.querySelectorAll('#basemap-menu .basemap-menu-item[data-basemap-key]');
  for (const row of rows) {
    if (row.dataset.basemapKey === key) return row;
  }
  return null;
}

/**
 * A basemap's style URL, off its picker row (`settings.BASEMAP_STYLES`).
 *
 * @param {string|null|undefined} key
 * @returns {string} `''` for a key the picker does not offer.
 */
function basemapStyleUrl(key) {
  const row = _basemapPickerRow(key);
  return (row && row.dataset.basemapUrl) || '';
}

/**
 * Each picker basemap's countries, lower case, off the rows'
 * `data-basemap-countries` (`settings.BASEMAP_COUNTRIES`).
 *
 * @returns {Object<string, string[]>}
 */
function basemapCountriesByKey() {
  const out = {};
  const rows = document.querySelectorAll('#basemap-menu .basemap-menu-item[data-basemap-key]');
  for (const row of rows) {
    out[row.dataset.basemapKey] = (row.dataset.basemapCountries || '')
      .split(/\s+/)
      .map((code) => code.toLowerCase())
      .filter(Boolean);
  }
  return out;
}

/**
 * The countries of the regions a box overlaps, off the map's region
 * features (`FEATURE_BY_REGION_ID`, `countriesForBBox`).
 *
 * @param {number[]|null|undefined} bbox `[west, south, east, north]`.
 * @returns {string[]} Empty when the box is unusable or no region is loaded.
 */
function groundCountries(bbox) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.countriesForBBox !== 'function') return [];
  const features = typeof FEATURE_BY_REGION_ID === 'object' && FEATURE_BY_REGION_ID ? FEATURE_BY_REGION_ID : {};
  return core.countriesForBBox(bbox, Object.values(features));
}

/**
 * The maps a download over this ground saves, primary first.
 *
 * A map the picker does not offer here (no style URL to read it from) is
 * dropped, and with nothing left the map on screen stands, which is the
 * behaviour before SNOW-1478.
 *
 * @param {{country?: string|null, bbox?: number[]|null, countries?: string[]|null}} ground
 *   A region names its country; a drawn area or drop zone its box, whose
 *   countries are read from the regions it overlaps (`groundCountries`).
 * @returns {string[]} Empty only when no map is resolved at all.
 */
function downloadBasemapKeys(ground) {
  const core = self.pwaBasemapDownloadCore;
  const active = activeBasemapKey();
  if (!core || typeof core.basemapsForGround !== 'function') return active ? [active] : [];
  // SNOW-1473: with the Winter map drawing past the border (always, since
  // SNOW-1615), a Winter download there saves it alone.
  const keys = core.basemapsForGround(
    _groundWithCountries(ground),
    active,
    basemapCountriesByKey(),
    _swisstopoExtent(),
  );
  const usable = keys.filter((key) => key === active || !!basemapStyleUrl(key));
  if (usable.length > 0) return usable;
  return active ? [active] : [];
}

/**
 * SNOW-1478: some ground with its countries — a drawn box names none, so
 * they are read off the regions it overlaps, and the map on screen is
 * kept only where it covers them all. Shared by `downloadBasemapKeys` and
 * `downloadBeyond`, so the two place the ground alike.
 *
 * @param {{country?: string|null, bbox?: number[]|null, countries?: string[]|null}|null|undefined} ground
 * @returns {Object}
 */
function _groundWithCountries(ground) {
  const placed = ground || {};
  return !placed.country && Array.isArray(placed.bbox) && !Array.isArray(placed.countries)
    ? { ...placed, countries: groundCountries(placed.bbox) }
    : placed;
}

/**
 * The swisstopo extent's polygons (`swisstopo_extent.js`), or null on a
 * page that has not loaded them.
 *
 * @returns {Array|null}
 */
function _swisstopoExtent() {
  const extent = self.pwaSwisstopoExtent;
  return extent && Array.isArray(extent.EXTENT) ? extent.EXTENT : null;
}

/**
 * SNOW-1473: whether this device holds the overview past the border whole
 * — its base-layer record written by a top-up that fetched every url it
 * planned (`recordBaseLayer`'s `complete`). Null until first read; read
 * on the first ask and again after every top-up of it, so a price read
 * before the answer assumes it is not held, the dearer side.
 *
 * @type {boolean|null}
 */
let _beyondOverviewHeld = null;
let _beyondOverviewReading = null;

/**
 * SNOW-1473: read `_beyondOverviewHeld` from the base-layer records.
 *
 * @returns {Promise<boolean>}
 */
async function refreshBeyondOverviewHeld() {
  const core = self.pwaBasemapDownloadCore;
  // Nothing to read yet: left unknown, so the next ask reads again.
  if (!core || !window.pwaDb || !window.pwaBasemapAreas) return false;
  try {
    const layers = await _readBaseLayers();
    _beyondOverviewHeld = layers.some(
      (layer) => layer && layer.basemapKey === core.BEYOND_OVERVIEW_ID && layer.complete === true,
    );
  } catch (_err) {
    _beyondOverviewHeld = false;
  }
  return _beyondOverviewHeld;
}

// SNOW-1473: read once as the page starts, so the first price a reader
// sees already knows whether the overview is held.
beyondOverviewMb();

/**
 * SNOW-1473: what the overview past the border adds to a download that
 * saves the part — `BEYOND_OVERVIEW_MB` once per device, 0 once held.
 *
 * @returns {number}
 */
function beyondOverviewMb() {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !Number.isFinite(core.BEYOND_OVERVIEW_MB)) return 0;
  if (_beyondOverviewHeld === null && !_beyondOverviewReading) {
    _beyondOverviewReading = refreshBeyondOverviewHeld().finally(() => {
      _beyondOverviewReading = null;
    });
  }
  return _beyondOverviewHeld === true ? 0 : core.BEYOND_OVERVIEW_MB;
}

/**
 * SNOW-1473: whether it draws contours there — the page names the contour
 * worker only with `map_beyond_switzerland_contours` on.
 *
 * @returns {boolean}
 */
function beyondContoursOn() {
  const mapEl = document.getElementById('map');
  return !!mapEl && !!mapEl.dataset.contourWorkerUrl;
}

/**
 * SNOW-1473: whether a download over this ground on these maps saves the
 * Winter map's part past the border, and what prices it.
 *
 * @param {{country?: string|null, bbox?: number[]|null, countries?: string[]|null}|null|undefined} ground
 * @param {string[]|null|undefined} keys `downloadBasemapKeys(ground)`.
 * @returns {{place: string, contours: boolean}|null} Null when it saves
 *   none: another map saved, or ground inside Switzerland.
 */
function downloadBeyond(ground, keys) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.beyondApplies !== 'function') return null;
  const placed = _groundWithCountries(ground);
  const extent = _swisstopoExtent();
  if (!core.beyondApplies(placed, keys, extent)) return null;
  return { place: core.groundPlace(placed, extent) || '', contours: beyondContoursOn() };
}

/**
 * Whether these keys are just the map on screen — a run that the live
 * style answers alone, exactly as before SNOW-1478.
 *
 * @param {string[]|null|undefined} keys
 * @returns {boolean}
 */
function _onlyActiveBasemap(keys) {
  return !keys || keys.length === 0 || (keys.length === 1 && keys[0] === activeBasemapKey());
}

/**
 * What one tile of a download costs on these maps together: one "source"
 * at the summed per-cell price, the shape `budgetScaleForBBox` and
 * `terrainScaledBytesPerTile` take.
 *
 * SNOW-1473: `beyond` (`downloadBeyond`) prices a Winter download past
 * the border per cell, its part past the border included
 * (`beyondDownloadPerCell`). Omitted, the price is as before.
 *
 * @param {string[]|null|undefined} keys
 * @param {{place: string, contours: boolean}|null} [beyond]
 * @returns {{sourceCount: number, bytesPerTile: number}}
 */
function downloadTilePrice(keys, beyond) {
  const core = self.pwaBasemapDownloadCore;
  if (beyond && typeof core.beyondDownloadPerCell === 'function') {
    return { sourceCount: 1, bytesPerTile: core.beyondDownloadPerCell(beyond.place, beyond.contours) };
  }
  const live = activeBasemapTileSources(MAP);
  if (_onlyActiveBasemap(keys)) {
    return { sourceCount: core.tileSourceCount(live), bytesPerTile: core.bytesPerTileForSources(live) };
  }
  const active = activeBasemapKey();
  let perCell = 0;
  for (const key of keys) {
    if (key === active && live) {
      perCell += core.tileSourceCount(live) * core.bytesPerTileForSources(live);
    } else {
      perCell += core.basemapSourceCount(key) * core.bytesPerTileForBasemap(key);
    }
  }
  return { sourceCount: 1, bytesPerTile: perCell };
}

/**
 * What a blob costs on these maps, in MB — `sourceScaledMb` summed over
 * them, each at its own price.
 *
 * SNOW-1473: with `beyond`, a Winter download past the border is priced
 * per cell (`downloadTilePrice`), its part past the border included, plus
 * the overview past the border while this device does not hold it
 * (`beyondOverviewMb`).
 *
 * @param {number} mb The blob's own estimate.
 * @param {string[]|null|undefined} keys
 * @param {number} [count] The blob's tile count.
 * @param {{place: string, contours: boolean}|null} [beyond]
 * @returns {number}
 */
function downloadScaledMb(mb, keys, count, beyond) {
  const core = self.pwaBasemapDownloadCore;
  if (beyond && typeof core.beyondDownloadPerCell === 'function' && Number.isFinite(mb)) {
    const perCell = downloadTilePrice(keys, beyond).bytesPerTile;
    const docs = core.DOWNLOAD_DOCUMENTS_MB + beyondOverviewMb();
    if (Number.isFinite(count) && count >= 0) return Math.ceil((count * perCell) / (1024 * 1024)) + docs;
    return Math.ceil((Math.max(0, mb - core.DOWNLOAD_DOCUMENTS_MB) * perCell) / core.WORST_CASE_BYTES_PER_TILE) + docs;
  }
  const live = activeBasemapTileSources(MAP);
  if (_onlyActiveBasemap(keys)) return core.sourceScaledMb(mb, live, count);
  const active = activeBasemapKey();
  let total = 0;
  for (const key of keys) {
    total +=
      key === active && live ? core.sourceScaledMb(mb, live, count) : core.basemapScaledMb(mb, key, count);
  }
  return total;
}

/**
 * The map a download over this ground pins elevation tiles on: its
 * primary one (`activeElevationTileURLs`).
 *
 * @param {string[]|null|undefined} keys
 * @returns {boolean}
 */
function downloadPinsElevation(keys) {
  return elevationPinnedOn(keys && keys.length ? keys[0] : activeBasemapKey());
}

/**
 * Fetch one JSON document for a basemap that is not on screen.
 *
 * @param {string} url
 * @returns {Promise<Object>}
 */
async function _fetchBasemapDocument(url) {
  let response;
  try {
    response = await fetch(url);
  } catch (err) {
    // SNOW-1582: the run's log names the document and why.
    _runFetchFailed('documents', url, { error: err });
    throw err;
  }
  if (!response.ok) {
    _runFetchFailed('documents', url, { status: response.status, why: 'other', detail: 'status' });
    throw new Error(`basemap document ${response.status}`);
  }
  try {
    return await response.json();
  } catch (err) {
    _runFetchFailed('documents', url, { status: response.status, why: 'parse', detail: 'json' });
    throw err;
  }
}

/**
 * SNOW-1582: report one failed request made outside the worker to the
 * running download's log (`window.pwaDownloadRunLog`), where there is one.
 * Never throws: the log never fails a download.
 *
 * @param {string} stage 'plan' | 'documents' | 'content-plan'.
 * @param {string} url
 * @param {{status?: (number|null), why?: string, detail?: string, error?: *}} info
 * @param {string} [areaId]
 * @returns {void}
 */
function _runFetchFailed(stage, url, info, areaId) {
  try {
    self.pwaDownloadRunLog?.fetchFailed(stage, url, info, areaId);
  } catch (_err) {
    // Diagnostic only.
  }
}

/**
 * One map a run saves, resolved: its tile sources, render dependencies
 * and glyph prefix. The map on screen answers from the live style, as
 * every run did before SNOW-1478; any other is read from its documents.
 *
 * @param {string} key
 * @returns {Promise<{key: string, tileSources: string[][], renderDeps: string[],
 *   glyphPrefix: string}|null>} Null when its documents cannot be read.
 */
async function resolveDownloadBasemap(key) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !key) return null;
  if (key === activeBasemapKey()) {
    const tileSources = activeBasemapTileSources(MAP);
    if (!tileSources) return null;
    return {
      key: key,
      tileSources: tileSources,
      renderDeps: activeBasemapRenderDependencyURLs(MAP),
      glyphPrefix: activeBasemapGlyphPrefix(MAP),
    };
  }
  const styleUrl = basemapStyleUrl(key);
  if (!styleUrl) return null;
  try {
    const absolute = new URL(styleUrl, window.location.href).toString();
    const style = await _fetchBasemapDocument(absolute);
    const tileJsons = {};
    for (const id of Object.keys((style && style.sources) || {})) {
      const source = style.sources[id];
      if (!source || source.type !== 'vector' || Array.isArray(source.tiles)) continue;
      if (typeof source.url !== 'string' || !source.url) continue;
      tileJsons[id] = await _fetchBasemapDocument(new URL(source.url, absolute).toString());
    }
    const tileSources = core.tileSourcesFromStyleDocuments(style, tileJsons);
    if (!tileSources) return null;
    return {
      key: key,
      tileSources: tileSources,
      // The picker's own URL leads the list, as the live reader's does, so
      // the record names the document the map will ask for.
      renderDeps: core.renderDependencyUrlsFromStyle(styleUrl, style),
      glyphPrefix: core.glyphPrefixFromStyle(style),
    };
  } catch (_err) {
    return null;
  }
}

/**
 * SNOW-1473: the Winter map's part past the border, resolved for a run —
 * what `osm_clip_worker.js`, `alpine_relief_worker.js` and
 * `contour_worker.js` will fetch online, read the way they read it.
 *
 * The OSM tile template is read from the OSM style `#map` names
 * (`data-osm-style-url`): its OpenMapTiles vector source (or the first
 * vector source), whose `tiles` or TileJSON (`url`, against the style's
 * own) give it, resolved exactly as the OSM worker's `tileTemplate` does.
 * Both documents are fetched through `_fetchBasemapDocument`, so a
 * failure is on the run's log, and recorded as the part's documents: the
 * worker reads them offline too. The relief reads our elevation tiles
 * (`data-dem-tile-url`) and AWS's (`BEYOND_RELIEF_FALLBACK`, the core's
 * copy of the relief worker's, since that core loads only with the flag).
 *
 * @returns {Promise<{osm: {template: string, deps: string[]},
 *   relief: {primary: string, fallback: string}, contours: boolean,
 *   overview: {osmBand: number[], reliefBand: number[]}}|null>} Null when
 *   the flag is off, the page names no style or elevation template, or a
 *   document cannot be read.
 */
/**
 * SNOW-1473 review: the OpenFreeMap documents each resolved part was
 * planned from, by part — never written onto a record. A download's warm
 * fetches the documents again, and the copy that lands can name a newer
 * build than the one the tiles were planned under (the page's read may
 * have been served from a cache); `_pinBeyondDocuments` puts back the copy
 * the plan read, so the stored documents and the stored tiles agree.
 *
 * @type {WeakMap<Object, Array<[string, Object]>>}
 */
const _beyondDocuments = new WeakMap();

/**
 * SNOW-1473 review: write the documents `part` was planned from into one
 * area's pinned bucket, over whatever the warm stored under their urls.
 * Never throws: a failure leaves the warm's copies, as before.
 *
 * @param {string} areaId
 * @param {Object|null|undefined} part A part `resolveBeyondPart` returned.
 * @returns {Promise<boolean>} Whether every document was written.
 */
async function _pinBeyondDocuments(areaId, part) {
  const core = self.pwaBasemapDownloadCore;
  const documents = part ? _beyondDocuments.get(part) : null;
  if (!core || !areaId || !documents || !('caches' in window)) return false;
  try {
    const cache = await caches.open(core.pinnedCacheName(areaId));
    for (const [url, body] of documents) {
      await cache.put(
        url,
        new Response(JSON.stringify(body), { headers: { 'Content-Type': 'application/json' } }),
      );
    }
    return true;
  } catch (_err) {
    return false;
  }
}

async function resolveBeyondPart() {
  const core = self.pwaBasemapDownloadCore;
  const mapEl = document.getElementById('map');
  if (!core || !mapEl) return null;
  const styleRaw = mapEl.dataset.osmStyleUrl || '';
  const dem = mapEl.dataset.demTileUrl || '';
  const fallback = core.BEYOND_RELIEF_FALLBACK;
  if (!styleRaw || !dem || typeof fallback !== 'string' || !fallback) return null;
  try {
    const styleUrl = new URL(styleRaw, window.location.href).href;
    const style = await _fetchBasemapDocument(styleUrl);
    const sources = (style && style.sources) || {};
    const source =
      (sources.openmaptiles && sources.openmaptiles.type === 'vector' && sources.openmaptiles) ||
      Object.values(sources).find((entry) => entry && entry.type === 'vector');
    if (!source) return null;
    let tiles = Array.isArray(source.tiles) ? source.tiles : [];
    let base = styleUrl;
    const deps = [styleUrl];
    /** @type {Array<[string, Object]>} */
    const documents = [[styleUrl, style]];
    if (!tiles.length && source.url) {
      base = new URL(source.url, styleUrl).href;
      const tilejson = await _fetchBasemapDocument(base);
      deps.push(base);
      documents.push([base, tilejson]);
      tiles = tilejson && Array.isArray(tilejson.tiles) ? tilejson.tiles : [];
    }
    if (!tiles.length) return null;
    // As the worker keeps it: the braces must survive, so a template is
    // resolved only when it is not already absolute.
    const first = String(tiles[0]);
    const template = /^https?:\/\//.test(first) ? first : decodeURI(new URL(first, base).href);
    const part = {
      osm: { template: template, deps: deps },
      relief: { primary: dem, fallback: fallback },
      contours: beyondContoursOn(),
      overview: { osmBand: [...core.BEYOND_OSM_BAND], reliefBand: [...core.BEYOND_RELIEF_BAND] },
    };
    _beyondDocuments.set(part, documents);
    return part;
  } catch (_err) {
    return null;
  }
}

/**
 * SNOW-1473: the Winter entry of a stored area — the one a part past the
 * border rides on — or null.
 *
 * @param {Object|null|undefined} record
 * @returns {{key: string|null, template: *, deps: string[], beyond?: Object}|null}
 */
function _winterEntry(record) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.recordBasemaps !== 'function' || !record) return null;
  return core.recordBasemaps(record).find((entry) => entry.key === core.ELEVATION_BASEMAP_KEY) || null;
}

/**
 * The key an old download made with OpenFreeMap on screen stored. Not a
 * map choice since SNOW-1615; read only to judge records saved before.
 */
const LEGACY_OPENFREEMAP_KEY = 'openfreemap_liberty';

/**
 * SNOW-1473: whether a stored Winter area past the border lacks the part
 * that draws there, and Sync should add it (`_addBeyondPart`).
 *
 * A record a download wrote since this ticket says what that run knew
 * (`beyondChecked` on its primary entry: the flag, and the map on
 * screen). Such a record lacks the part only when the flag was off and the
 * Winter map on screen, so the run would have saved it today; one made
 * with the flag on and no part is whole — the part did not apply, as for
 * a download made with OpenFreeMap, IGN or basemap.at on screen. Since
 * SNOW-1615 there is no flag, and every run stamps it on.
 *
 * An unstamped record was saved before this ticket. It is a candidate
 * when the Winter map is its primary map, alone or with the OpenFreeMap a
 * Winter download across the border then added; beside IGN or basemap.at
 * the Winter map never drew its foreign half. A Winter download wholly
 * past the border then saved OpenFreeMap alone, which is never a
 * candidate: old OpenFreeMap downloads are left as they are.
 *
 * @param {Object|null|undefined} record A record or a sheet row.
 * @returns {boolean}
 */
function beyondMapMissing(record) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.beyondApplies !== 'function' || !record) return false;
  const entries = core.recordBasemaps(record);
  const winter = entries.find((entry) => entry.key === core.ELEVATION_BASEMAP_KEY);
  if (!winter || winter.beyond || entries[0] !== winter) return false;
  const stamp = winter.beyondChecked;
  if (stamp && !(stamp.flag === false && stamp.active === core.ELEVATION_BASEMAP_KEY)) return false;
  if (entries.some((entry) => entry.key !== core.ELEVATION_BASEMAP_KEY && entry.key !== LEGACY_OPENFREEMAP_KEY)) {
    return false;
  }
  const regionId = record.region_id || record.regionId || '';
  const ground = _areaGround({ record: record, regionId: regionId });
  return core.beyondApplies(ground, [core.ELEVATION_BASEMAP_KEY], _swisstopoExtent());
}

/**
 * SNOW-1473: whether a stored area holds the Winter map past the border
 * as it should — every url each entry's part implies
 * (`beyondExpectedUrls`) among `cached`, and no part missing that should
 * be there (`beyondMapMissing`). True for an area with no part and none
 * owed. A part that cannot be planned reads as not whole: the roundel
 * must not promise an area it cannot check. The overview past the border
 * is not part of this answer; the Downloads sheet reads it
 * (`beyondOverviewMissing`).
 *
 * @param {Object|null|undefined} record
 * @param {Set<string>} cached Every url held across the pinned buckets.
 * @returns {boolean}
 */
function beyondPartWhole(record, cached) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.beyondExpectedUrls !== 'function' || !record) return true;
  if (beyondMapMissing(record)) return false;
  const parts = core
    .recordBasemaps(record)
    .map((entry) => entry.beyond)
    .filter(Boolean);
  if (parts.length === 0) return true;
  const blob = _recordBlob(record);
  const extent = _swisstopoExtent();
  for (const part of parts) {
    const expected = blob && extent ? core.beyondExpectedUrls(part, blob, extent, core.BEYOND_GATE) : null;
    if (!expected || expected.some((url) => !cached.has(url))) return false;
  }
  return true;
}

/**
 * SNOW-1473: whether a stored area's overview past the border is short —
 * its tiles missing from every pinned bucket (a relief tile held under
 * either source), or its documents from `cached`. False for an area with
 * no part past the border, or a page that cannot plan one.
 *
 * @param {Object|null|undefined} record
 * @param {Set<string>} cached Every url held across the pinned buckets.
 * @returns {boolean}
 */
function beyondOverviewMissing(record, cached) {
  const core = self.pwaBasemapDownloadCore;
  const winter = _winterEntry(record);
  if (!core || !winter || !winter.beyond || !(cached instanceof Set)) return false;
  const plan = core.beyondOverviewPlan(winter.beyond, core.BEYOND_GATE, _swisstopoExtent());
  if (!plan) return false;
  return (
    plan.osm.some((url) => !cached.has(url)) ||
    plan.deps.some((url) => !cached.has(url)) ||
    plan.relief.some((entry) => !cached.has(entry.url) && !cached.has(entry.fallback))
  );
}

/**
 * Every render dependency one stored area should hold, over every map it
 * holds (`recordBasemaps`): each entry's recorded list, or the live
 * style's for an entry on the map on screen that names none — the second
 * row of `areaRenderDependencyURLs`' rule, applied per map.
 *
 * @param {Object|null|undefined} record A record or a sheet row.
 * @returns {string[]} Empty means UNKNOWN, as `areaRenderDependencyURLs`.
 */
function areaAllRenderDependencyURLs(record) {
  const core = self.pwaBasemapDownloadCore;
  const active = activeBasemapKey();
  const entries =
    core && typeof core.recordBasemaps === 'function'
      ? core.recordBasemaps(record)
      : [{ key: record && record.basemapKey, deps: record && record.deps }];
  if (entries.length === 0) return areaRenderDependencyURLs(record && record.deps, false);
  const urls = [];
  for (const entry of entries) {
    urls.push(...areaRenderDependencyURLs(entry.deps, !!active && entry.key === active));
  }
  return [...new Set(urls)];
}

/**
 * SNOW-1583 review: an area's render dependencies split as its download
 * counted them — `swiss`, the Swisstopo map's where another map draws the
 * area too, and `map`, every other map's. A url both need is the map's.
 * The Downloads sheet paints a row red only for a missing `map` one.
 *
 * @param {Object} record
 * @returns {{map: string[], swiss: string[]}}
 */
function areaRenderDependencyParts(record) {
  const core = self.pwaBasemapDownloadCore;
  const entries = core && typeof core.recordBasemaps === 'function' ? core.recordBasemaps(record) : [];
  if (entries.length < 2) return { map: areaAllRenderDependencyURLs(record), swiss: [] };
  const active = activeBasemapKey();
  const swissKey = (core && core.ELEVATION_BASEMAP_KEY) || 'swisstopo_winter';
  const map = new Set();
  const swiss = new Set();
  for (const entry of entries) {
    const urls = areaRenderDependencyURLs(entry.deps, !!active && entry.key === active);
    urls.forEach((url) => (entry.key === swissKey ? swiss : map).add(url));
  }
  return { map: [...map], swiss: [...swiss].filter((url) => !map.has(url)) };
}

// SNOW-521: same-origin data-feed + active-basemap-style URL list —
// everything a basemap download warms besides its own tile ranges.
// Mirrors SNOW-492/493's assembly (see the removed cacheNowInit for the
// full exclusion rationale re: favourites/community-reports) minus tile
// enumeration, which comes from the caller's own blob instead.
//
// SNOW-522: lifted out of mapDownloadControlInit's closure (where it
// started as a private helper) to module scope so the new
// mapCustomDownloadControlInit can share this one copy rather than
// duplicating it — everything it touches (COUNTRY_STATE, RATINGS_URL,
// computeBasemapSpriteURLs) is already module-scope.
//
// SNOW-1478: `renderDeps` is the run's primary map's render dependencies,
// which need not be the live style's (`resolveDownloadBasemap`). Omitted,
// the live style's, as before.
//
// SNOW-1583: each url with the part of the download it counts to —
// `boundaries` for the region, major-region, sub-region and rating
// subdivision feeds, `resorts` for the resorts GeoJSON, `bulletin` for the
// ratings and `map` for the render dependencies, which the map draws with.
//
// @param {string[]} [renderDeps]
// @returns {Array<{url: string, part: string}>}
function assembleBasemapDownloadFeedURLs(renderDeps) {
  const mapEl = document.getElementById('map');
  const entries = [];
  const enabledCountries = Object.keys(COUNTRY_STATE).filter((code) => COUNTRY_STATE[code]);
  const addCountryFeeds = (base, part) => {
    if (!base) return;
    for (const code of enabledCountries) {
      entries.push({ url: base + '?country=' + code, part: part });
    }
  };
  addCountryFeeds(mapEl.dataset.regionsUrl, 'boundaries');
  addCountryFeeds(mapEl.dataset.majorRegionsUrl, 'boundaries');
  addCountryFeeds(mapEl.dataset.subRegionsUrl, 'boundaries');
  if (mapEl.dataset.resortsGeojsonUrl) {
    entries.push({ url: mapEl.dataset.resortsGeojsonUrl, part: 'resorts' });
  }
  if (RATINGS_URL) addCountryFeeds(RATINGS_URL, 'bulletin');
  // SNOW-1529: and each country's sub-levels, the ratings' twin feed.
  addCountryFeeds(mapEl.dataset.ratingSubdivisionsUrl, 'boundaries');
  // SNOW-844: the style document, the sprite and each vector source's
  // TileJSON, from the ONE definition the probe also reads — see
  // `activeBasemapRenderDependencyURLs` for why a second copy of these
  // three pushes here is the exact drift this ticket removes.
  for (const url of Array.isArray(renderDeps) ? renderDeps : activeBasemapRenderDependencyURLs(MAP)) {
    entries.push({ url: url, part: 'map' });
  }
  return entries;
}

/* -------------------------------------------------------------------- *
 * SNOW-924: the content half of a download — what sits inside the area.
 * -------------------------------------------------------------------- */

/**
 * The overlay feeds, and search's summit list (SNOW-1320), fetched whole
 * and written to the offline cache.
 *
 * WHOLE and unfiltered, deliberately. Each is a single small request that
 * already covers everything, so narrowing one to the area would save
 * almost no bytes and would cost a per-area storage model that overlapping
 * areas make ambiguous. The boundary decides what must VERIFY present, not
 * what gets stored.
 *
 * Not routed through `map.js`'s `ensureOverlayLoaded`, which is the other
 * writer of these same rows, and the difference is the point: that
 * function's job is to INSTALL MapLibre layers, with caching as a
 * write-through side effect. Here the bytes are the whole purpose and the
 * layers are not wanted — a download must not turn overlays on. Same
 * store, same principal stamping, different reason to be writing.
 *
 * The eligibility gates are `map.js`'s, re-read rather than shared,
 * because they are page state (`#map`'s dataset) rather than module state.
 *
 * Returns nothing. It used to hand the weather GeoJSON back, because the
 * caller resolved the area's detail sheets out of it; SNOW-953 moved that
 * selection to the server, so the bytes are now the only purpose here.
 * Every feed's outcome is deliberately invisible: a failed favourites
 * fetch must not fail a download.
 *
 * SNOW-1417/1418: it returns the reports and routes feeds it fetched,
 * each null when not read, for the area's stamp.
 *
 * @returns {Promise<{reports: Object|null, reportsAt: string|null,
 *   routes: Object|null}>}
 */
async function cacheOverlayFeedsForDownload() {
  const mapEl = document.getElementById('map');
  const cache = window.pwaMapOverlayCache;
  // SNOW-1417: the reports feed this run fetched, for the area's stamp.
  // SNOW-1418: and the reader's routes feed, for the routes it counts.
  // SNOW-1583: and each feed counted to its part, a failed response, a
  // non-OK one or a malformed body as one failure, with its kind.
  const fetched = { reports: null, reportsAt: null, routes: null, parts: {}, kinds: [] };
  if (!mapEl || !cache) return fetched;
  const count = (part, ok, kind) => {
    const entry = fetched.parts[part] || { ok: 0, failed: 0 };
    if (ok) entry.ok += 1;
    else {
      entry.failed += 1;
      fetched.kinds.push(kind);
    }
    fetched.parts[part] = entry;
  };

  const feeds = [
    ['weather', mapEl.dataset.weatherUrl],
    [
      'community_reports',
      mapEl.dataset.communityReportsEligible === 'true'
        ? mapEl.dataset.communityReportsUrl
        : null,
    ],
    [
      'favourites',
      // A guest's places are on the device already (SNOW-1760).
      window.pwaSavedPlaces?.onDevice() ? null : mapEl.dataset.favouritesUrl,
    ],
    ['routes', mapEl.dataset.routesEligible === 'true' ? mapEl.dataset.routesUrl : null],
    // SNOW-1731: every trip's line at rest, read back by map.js's
    // loadTripLines. The attribute is on `#map` only for a signed-in reader.
    ['trip_lines', mapEl.dataset.tripLinesUrl],
    // SNOW-1320: search's SAC summit rows, read back by map.js's
    // loadSummits. The attribute is on `#map` only where they are listed.
    ['ski_summits', mapEl.dataset.skiSummitsUrl],
  ];

  await Promise.all(
    feeds.map(async ([resource, url]) => {
      if (!url) return;
      const part = OVERLAY_FEED_PARTS[resource];
      let response;
      try {
        response = await fetch(url);
      } catch (err) {
        count(part, false, _planFailureKind({ error: err }));
        return;
      }
      try {
        if (!response || !response.ok) {
          count(part, false, _planFailureKind({ status: response ? response.status : null }));
          return;
        }
        let data = null;
        try {
          data = await response.json();
        } catch (_err) {
          data = null;
        }
        if (!data || (resource === 'ski_summits' && !Array.isArray(data.summits))) {
          count(part, false, 'other');
          return;
        }
        // SNOW-1480: the reports cache is principal-free, so it keeps no
        // `mine` — as map.js's own write of the same feed.
        const kept = resource === 'community_reports' && window.pwaCommunityReportsCore
          ? window.pwaCommunityReportsCore.withoutMine(data)
          : data;
        await cache.putOverlay(resource, kept);
        if (resource === 'community_reports') {
          fetched.reports = data;
          fetched.reportsAt = new Date().toISOString();
        }
        if (resource === 'routes') fetched.routes = data;
        count(part, true);
      } catch (_e) {
        // Best-effort, one feed at a time. The tiles are what the user
        // asked for and they are still worth having. SNOW-1583: counted.
        count(part, false, 'other');
      }
    }),
  );
  return fetched;
}

/**
 * SNOW-1583: the part of a download each overlay feed counts to.
 */
const OVERLAY_FEED_PARTS = Object.freeze({
  weather: 'weather',
  community_reports: 'reports',
  favourites: 'places',
  routes: 'routes',
  trip_lines: 'trips',
  ski_summits: 'tours',
});

/**
 * SNOW-1583: the parts a planning request feeds. When it fails, each is
 * counted one failure, so a request that never named its urls cannot be
 * read as complete. SNOW-1582's `fetchFailed` records the same failure in
 * the log.
 */
const PLAN_REQUEST_PARTS = Object.freeze({
  content: ['bulletin', 'weather', 'resorts'],
  items: ['trips', 'places'],
  tours: ['tours'],
});

/**
 * SNOW-1583: the kind of one failed planning or feed request, in SNOW-1582's
 * words (`failureKind`) — `connection`, `server`, `not-found`, `storage` or
 * `other`. A rejected fetch is read through `whyOf`, as the log reads it.
 *
 * @param {{status?: (number|null), why?: string, detail?: string, error?: *}} info
 * @returns {string}
 */
function _planFailureKind(info) {
  const logCore = self.pwaDownloadRunLogCore;
  if (!logCore || typeof logCore.failureKind !== 'function') return 'connection';
  const i = info || {};
  if (i.error !== undefined) return logCore.failureKind({ why: logCore.whyOf(i.error) });
  return logCore.failureKind({ status: i.status, why: i.why || 'other', detail: i.detail || 'status' });
}

/**
 * The days an area's content is taken for: today and forward only.
 *
 * Reads the same forward bound the scrubber and calendar answer to
 * (`pwaCalendarCore.latestKnownDate`, SNOW-927) rather than hardcoding
 * today, so the evening issue — the bulletin someone packing at 5pm
 * actually needs offline — is picked up the moment it is published,
 * without this function knowing that is what happened.
 *
 * SNOW-1312: and never backwards. SNOW-953 reached back
 * `OFFLINE_CONTENT_PAST_DAYS` days; "you're looking forward out in the
 * field, not back" (Hugo, 2026-10-30), so that reach, its setting and its
 * data attribute are gone. The window itself is
 * `pwaBasemapDownloadCore.forwardContentDays`, which `/offline/`'s Update
 * shares, so the two save the same days. It applies to everything dated
 * a download saves — bulletin pages, region sheets, dated ratings. Field
 * observations keep their own recent window
 * (`cacheOverlayFeedsForDownload`).
 *
 * The day on screen is included when it is today or later and outside
 * that window, because a visitor who scrubbed to a forward day and then
 * downloaded meant that day. A past day on screen is not saved.
 *
 * @returns {Promise<string[]>} Date keys, oldest first. Empty only when
 *   the page carries no readable `data-today`.
 */
async function downloadContentDays() {
  const today = readTodayDateParam();
  if (!today) return [];

  let ceiling = today;
  try {
    const calendar = window.pwaCalendarCore;
    if (calendar && typeof calendar.latestKnownDate === 'function') {
      ceiling = calendar.latestKnownDate(await getSeasonRatings(), today) || today;
    }
  } catch (_e) {
    // No payload, no ceiling — today alone, which is what this did before
    // SNOW-927 existed.
  }

  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.forwardContentDays !== 'function') return [today];
  const days = core.forwardContentDays(today, ceiling, readUrlDateParam());
  return days.length > 0 ? days : [today];
}

/**
 * Every content URL an area's boundary implies.
 *
 * The `contentUrls` dep, and the second half of a download run. Caches the
 * four overlay feeds first — whole and unfiltered, as they always were —
 * then asks the server which regions and which weather locations the
 * area's rectangle contains, and composes the urls from that.
 *
 * SNOW-953: the selection is `/api/area-content/`'s now. It used to be
 * made here, against `regions.geojson` features held in
 * `snowdeskMapState.featureByRegionId` — a lazily-built set, not the
 * estate, which is why SNOW-931 had to load and await all four countries
 * before reading it (a Swiss border area otherwise resolved to zero
 * French bulletins, silently, and the run stamped `contentAt` over a plan
 * missing a country). That fix cost 764 KB of outlines to discover
 * roughly 55 KB of pages. The endpoint answers from every boundary it
 * holds, so neither the cost nor the failure mode survives, and both the
 * `ensureAllLoaded()` await and the `featureByRegionId` read are gone
 * from this path. `pwaMapCountries.ensureAllLoaded` itself stays — the
 * map still draws those outlines.
 *
 * SNOW-932: the return is a PAIR, not a bare list. An empty list and a
 * list assembled from an answer that never arrived are different facts,
 * and only the second is a shortfall — see `short` below.
 *
 * SNOW-965: and the reader's OWN things inside the rectangle, from
 * `/api/area-items/`, asked in parallel — each trip's page and route, and
 * the weather sheet each pin borrows (which can sit outside the box). The
 * public plan is still taken when that endpoint fails, but the run is
 * short; a page carrying no `data-area-items-url` was not asked, which is
 * not a shortfall. Every weather sheet is dated with today, the url the
 * map's sheet asks for and the only one the worker answers offline.
 *
 * SNOW-1379: and, for an area downloaded with terrain tiles, the
 * problem-terrain feed per forward day (`problemTerrainUrls`), which the
 * expectation carries too (`withProblemTerrain`) so the `/offline/` panel
 * can count the days saved.
 *
 * @param {Object} blob The run's download blob, for its tile ranges — or
 *   an area record, which carries its own `terrain`.
 * @param {boolean} [terrain] SNOW-1379: whether the area has terrain
 *   tiles. A first run passes the opt-in it carries, since its blob has no
 *   record yet; omitted, the record's own `terrain` is read.
 * SNOW-1583: `entries` is the same list as `{url, part}` pairs, and
 * `counts` / `kinds` what the plan counted itself: the overlay feeds, and
 * one failure for each part a failed planning request would have fed
 * (`/api/area-content/` the bulletin, weather and resorts;
 * `/api/area-items/` the trips and places; the tour request the tours).
 *
 * @returns {Promise<{urls: string[], short: boolean,
 *   entries?: Array<{url: string, part: string}>,
 *   counts?: Object<string, {ok: number, failed: number}>, kinds?: string[]}>}
 *   `urls` is possibly
 *   empty, which every caller reads as "nothing to add" rather than as a
 *   failure. `short` is true when either endpoint could not be read, so the
 *   list is missing urls it should have named — a shortfall no tally
 *   over that list can detect, because every url in it can land.
 */
async function assembleAreaContentURLs(blob, terrain) {
  const core = self.pwaBasemapDownloadCore;
  const mapEl = document.getElementById('map');
  if (!core || !core.areaContentURLs || !mapEl) return { urls: [], short: false };

  const overlays = await cacheOverlayFeedsForDownload();

  const bbox = core.areaBBox(blob);
  if (!bbox) return { urls: [], short: false };

  // SNOW-1417: the SAC tours inside the area, asked box by box beside the
  // other two endpoints.
  const toursPromise = fetchAreaTours(mapEl, bbox);

  // SNOW-965: the reader's own trips and pins ride alongside, asked in
  // parallel. A page with no `data-area-items-url` was not asked for
  // them, which is not a shortfall; an endpoint that was asked and did
  // not answer is.
  const itemsUrl = mapEl.dataset.areaItemsUrl || '';
  // SNOW-1308: filled with the answer's `X-Snowdesk-Principal`.
  const itemsMeta = {};
  // SNOW-1583: and the area-content request's failure, if it fails.
  const contentMeta = {};
  const [content, items] = await Promise.all([
    fetchAreaJson(mapEl.dataset.areaContentUrl, bbox, isAreaContent, contentMeta),
    itemsUrl ? fetchAreaJson(itemsUrl, bbox, isAreaItems, itemsMeta) : Promise.resolve(null),
  ]);
  const itemsShort = !!itemsUrl && !items;
  if (itemsShort) {
    window.pwaDebugLog?.record('net', 'download.areaItems.failed', { bbox: bbox });
  }
  if (!content) {
    // A short plan, never a confidently empty one. The endpoint failing is
    // exactly the shortfall SNOW-931 closed and SNOW-932 made reportable:
    // every url the run does fetch can still land, so no tally over the
    // list can tell that a country's bulletins were never named. The debug
    // line is what an operator reads when an area keeps going amber.
    window.pwaDebugLog?.record('net', 'download.areaContent.failed', {
      bbox: bbox,
    });
  }

  // SNOW-965: today, the day a weather sheet is dated with — the exact
  // url the map's sheet asks for on that day, which is the only url the
  // worker answers offline.
  const weatherDay = readTodayDateParam() || '';
  const weatherDetail = mapEl.dataset.weatherDetailUrl || '';
  const contentDays = content ? await downloadContentDays() : [];
  const plan = content
    ? core.areaContentURLs({
      regions: content.regions,
      weather: content.weather,
      // SNOW-1318: each resort's place sheet for every forward day.
      resorts: content.resorts,
      days: contentDays,
      weatherDetailTemplate: weatherDetail,
      weatherDay: weatherDay,
      // SNOW-1312: the map's region sheet for every region and day, and
      // the dated ratings feed the map boots its colours from.
      regionSheetTemplate: mapEl.dataset.regionSheetUrl || '',
      resortSheetTemplate: mapEl.dataset.resortSheetUrl || '',
      ratingsUrl: mapEl.dataset.ratingsUrl || '',
      // SNOW-1529: the dated sub-level feed the boot asks for beside it.
      subdivisionsUrl: mapEl.dataset.ratingSubdivisionsUrl || '',
      // SNOW-1379: the problem-terrain feed per day, for an area with
      // terrain tiles.
      terrain: terrain === undefined ? !!(blob && blob.terrain) : !!terrain,
    })
    : {
      bulletinUrls: [],
      weatherDetailUrls: [],
      regionSheetUrls: [],
      resortSheetUrls: [],
      ratingsUrls: [],
      subdivisionsUrls: [],
      problemTerrainUrls: [],
    };
  const planned = [
    ...plan.bulletinUrls,
    ...(plan.regionSheetUrls || []),
    ...(plan.resortSheetUrls || []),
    ...(plan.ratingsUrls || []),
    ...(plan.subdivisionsUrls || []),
    ...(plan.problemTerrainUrls || []),
    ...plan.weatherDetailUrls,
  ];
  const itemTemplates = {
    tripPage: mapEl.dataset.tripPageUrlTemplate || '',
    tripRoute: mapEl.dataset.tripRouteUrlTemplate || '',
    weatherDetail: weatherDetail,
    weatherDay: weatherDay,
    // SNOW-1313: each pin's own place sheet, dated as the weather
    // sheet is — the day the map's place sheet asks with on boot.
    favouriteSheet: mapEl.dataset.favouriteSheetUrl || '',
  };
  const itemUrls =
    items && typeof core.areaItemURLs === 'function'
      ? core.areaItemURLs(items, itemTemplates, planned)
      : [];
  // SNOW-1308: and what the reader's own things in this area are, by
  // name with their urls, for a sync to stamp onto the record — the same
  // composition the urls above were fetched from. Null when the endpoint
  // was not asked (signed out) or did not answer, which stamps nothing.
  // SNOW-1308 review: with the principal of the session that synced, so
  // the names are shown back only to the account they belong to — the
  // area's own `principal` is its downloader's, not the syncer's.
  //
  // Attributed to the account the SERVER answered for, and only where that
  // is the account this page was rendered for (`attestedExpectation`).
  const attested =
    items && typeof core.areaItemExpectation === 'function' && typeof core.attestedExpectation === 'function'
      ? core.attestedExpectation(
        core.areaItemExpectation(items, itemTemplates),
        itemsMeta.principal,
        document.querySelector('meta[name="pwa-user-id"]')?.getAttribute('content') || '',
      )
      : null;
  // SNOW-1379: and the problem-terrain days, which are every reader's, so
  // a signed-out plan carries them too.
  // SNOW-1418: the reader's routes in the area ride with their trips and
  // pins, so they are attributed exactly as those are. Left off when the
  // routes feed was not read.
  const routes =
    attested && overlays && overlays.routes && typeof core.routesInBox === 'function'
      ? core.routesInBox(overlays.routes, bbox)
      : null;
  const withRoutes = attested && routes ? Object.assign({}, attested, { routes: routes }) : attested;
  const expectation =
    typeof core.withProblemTerrain === 'function'
      ? core.withProblemTerrain(withRoutes, plan.problemTerrainUrls)
      : withRoutes;
  // SNOW-1417: the tours, and the reports this run fetched, ride the
  // stamp as public things. Reports are left off when the feed was not
  // read, so the stamp keeps the last answer.
  const tours = await toursPromise;
  const publicExpectation =
    typeof core.withPublicItems === 'function'
      ? core.withPublicItems(expectation, {
        tours: tours ? tours.tours : undefined,
        tourBoxes: tours ? tours.boxUrls : undefined,
        // SNOW-1418: the resorts the answer named, with their sheets.
        resorts:
          content && typeof core.resortItems === 'function'
            ? core.resortItems(content.resorts, mapEl.dataset.resortSheetUrl || '', contentDays) ||
              undefined
            : undefined,
        reports:
          overlays && overlays.reports && typeof core.reportsInBox === 'function'
            ? core.reportsInBox(overlays.reports, bbox)
            : null,
        reportsAt: overlays ? overlays.reportsAt : null,
      })
      : expectation;
  const tourUrls = tours ? [...tours.boxUrls, ...tours.tours.flatMap((tour) => tour.urls)] : [];
  // SNOW-1583: each url with its part. A trip's page and route count to
  // `trips`, a pin's sheets to `places`, the way `areaItemURLs` composes
  // them (a url both name is the trip's, as that list keeps it once).
  const itemParts = new Map();
  if (items && typeof core.areaItemExpectation === 'function') {
    const expected = core.areaItemExpectation(items, itemTemplates);
    expected.trips.forEach((trip) => trip.urls.forEach((url) => itemParts.has(url) || itemParts.set(url, 'trips')));
    expected.pins.forEach((pin) => pin.urls.forEach((url) => itemParts.has(url) || itemParts.set(url, 'places')));
  }
  const tag = (/** @type {string[]} */ list, /** @type {string} */ part) =>
    (list || []).map((url) => ({ url: url, part: part }));
  const entries = [
    ...tag(plan.bulletinUrls, 'bulletin'),
    ...tag(plan.regionSheetUrls, 'bulletin'),
    ...tag(plan.resortSheetUrls, 'resorts'),
    ...tag(plan.ratingsUrls, 'bulletin'),
    ...tag(plan.subdivisionsUrls, 'boundaries'),
    ...tag(plan.problemTerrainUrls, 'bulletin'),
    ...tag(plan.weatherDetailUrls, 'weather'),
    ...itemUrls.map((url) => ({ url: url, part: itemParts.get(url) || 'places' })),
    ...tag(tourUrls, 'tours'),
  ];
  // SNOW-1583: what the plan counted itself — the overlay feeds it
  // fetched, and one failure for each part a failed planning request would
  // have fed, so a request that never named its urls is not read as a
  // complete part. The kinds say whether a retry can mend them.
  const counts = {};
  const kinds = [];
  const addCount = (/** @type {string} */ part, /** @type {number} */ ok, /** @type {number} */ failed) => {
    const entry = counts[part] || { ok: 0, failed: 0 };
    entry.ok += ok;
    entry.failed += failed;
    counts[part] = entry;
  };
  Object.keys((overlays && overlays.parts) || {}).forEach((part) =>
    addCount(part, overlays.parts[part].ok, overlays.parts[part].failed),
  );
  if (overlays && Array.isArray(overlays.kinds)) kinds.push(...overlays.kinds);
  const planFailed = (/** @type {string[]} */ fed, /** @type {Object|undefined} */ info) => {
    fed.forEach((part) => addCount(part, 0, 1));
    kinds.push(_planFailureKind(info));
  };
  // A request that answered speaks for its parts, even with nothing in
  // them: an empty answer is a whole part, and clears what an earlier
  // run could not fetch.
  const planAnswered = (/** @type {string[]} */ fed) => fed.forEach((part) => addCount(part, 0, 0));
  if (!content) planFailed(PLAN_REQUEST_PARTS.content, contentMeta.failed);
  else planAnswered(PLAN_REQUEST_PARTS.content);
  if (itemsShort) planFailed(PLAN_REQUEST_PARTS.items, itemsMeta.failed);
  else if (items) planAnswered(PLAN_REQUEST_PARTS.items);
  if (tours && Array.isArray(tours.failed) && tours.failed.length > 0) {
    planFailed(PLAN_REQUEST_PARTS.tours, tours.failed[0]);
  } else if (tours) planAnswered(PLAN_REQUEST_PARTS.tours);
  // SNOW-1416: a trip's page and route never change once held, so a sync
  // fetches them only when missing. Every other url is dated by day.
  // SNOW-1417: and a tour's Feature and profile, which change only when
  // SAC edits the tour.
  const permanentUrls = [
    ...(items && typeof core.areaItemExpectation === 'function'
      ? core.areaItemExpectation(items, itemTemplates).trips.flatMap((trip) => trip.urls)
      : []),
    ...(tours ? tours.tours.flatMap((tour) => tour.urls) : []),
  ];
  return {
    urls: entries.map((entry) => entry.url),
    entries: entries,
    counts: counts,
    kinds: kinds,
    permanentUrls: permanentUrls,
    short: !content || itemsShort || !!(tours && tours.short),
    items: publicExpectation,
    // SNOW-1415: where each stage's urls start in `urls` — bulletins and
    // the sheets beside them first, then the weather sheets, then the
    // reader's own things.
    stageFrom: {
      weather: planned.length - plan.weatherDetailUrls.length,
      things: planned.length,
    },
  };
}

/**
 * SNOW-1416: which of a content plan's urls this device already holds, in
 * the sense that matters: the worker would serve them offline now.
 *
 * Asked of the worker in control (a `held-content` message), not read from
 * Cache Storage here. A page-side read could not see the worker's rules: it
 * would count an entry stamped for another account, which the worker refuses
 * to serve, and an entry a retired shell cache still holds after an update,
 * which the worker no longer reads. Both would be skipped by the sync and
 * then fail to open offline. `_heldForOffline` in `sw.js` reads each url
 * the way its own offline branch does.
 *
 * Rejects when there is no worker in control, or it does not answer within
 * `HELD_CONTENT_BUDGET_MS`: the caller then fetches the whole plan.
 *
 * @param {string[]} hrefs Absolute urls.
 * @returns {Promise<Set<string>>}
 */
function _heldContentUrls(hrefs) {
  const controller = navigator.serviceWorker && navigator.serviceWorker.controller;
  if (!controller) return Promise.reject(new Error('no worker in control'));
  const channel = new MessageChannel();
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      channel.port1.close();
      reject(new Error('the worker did not answer'));
    }, HELD_CONTENT_BUDGET_MS);
    channel.port1.onmessage = (event) => {
      clearTimeout(timer);
      channel.port1.close();
      const held = event.data && event.data.held;
      if (!Array.isArray(held)) {
        reject(new Error('the worker could not read its cache'));
        return;
      }
      resolve(new Set(held));
    };
    controller.postMessage({ type: 'held-content', urls: hrefs }, [channel.port2]);
  });
}

/**
 * SNOW-1416: the part of a content plan a sync fetches — what the device
 * lacks (`_heldContentUrls`), plus its held perishable urls when the area
 * is stale (`offline_autosync_core.js`'s `contentDelta`).
 *
 * Falls back to the whole plan when the core is not loaded or the worker
 * cannot say what it holds: a sync that cannot see what it holds fetches everything,
 * as every sync did before this ticket.
 *
 * @param {Object} record The area's stored record.
 * @param {{urls: string[], permanentUrls?: string[], stageFrom?: Object}} content
 * @returns {Promise<{urls: string[], stageFrom: Object|undefined, keepsContentAt?: string}>}
 *   `keepsContentAt` is the record's own `contentAt` when the area was
 *   fresh, so the stamp after the run leaves it where it was.
 */
async function _contentDeltaFor(record, content) {
  const autosync = self.pwaOfflineAutosyncCore;
  const core = self.pwaBasemapDownloadCore;
  const whole = { urls: content.urls, stageFrom: content.stageFrom };
  if (!autosync || !core) return whole;
  const absolute = (url) => new URL(url, window.location.origin).href;
  const byHref = new Map(content.urls.map((url) => [absolute(url), url]));
  let held;
  try {
    held = await _heldContentUrls([...byHref.keys()]);
  } catch (_e) {
    return whole;
  }
  const permanent = new Set((content.permanentUrls || []).map(absolute));
  const keep = new Set(
    autosync.contentDelta([...byHref.keys()], held, permanent, record, new Date()),
  );
  const urls = [];
  const stageFrom = content.stageFrom ? { weather: 0, things: 0 } : undefined;
  content.urls.forEach((url, index) => {
    if (stageFrom && content.stageFrom) {
      if (index < content.stageFrom.weather) stageFrom.weather += keep.has(absolute(url)) ? 1 : 0;
      if (index < content.stageFrom.things) stageFrom.things += keep.has(absolute(url)) ? 1 : 0;
    }
    if (keep.has(absolute(url))) urls.push(url);
  });
  const keepsContentAt = autosync.isStale(record, new Date()) ? undefined : record.contentAt;
  return { urls: urls, stageFrom: stageFrom, keepsContentAt: keepsContentAt };
}

/**
 * SNOW-1415: the stage the url at one index of a content plan belongs to.
 *
 * @param {{weather: number, things: number}|undefined} stageFrom From
 *   `assembleAreaContentURLs`.
 * @param {number} index How many of the plan's urls have settled.
 * @returns {'bulletins'|'weather'|'things'}
 */
function contentStageAt(stageFrom, index) {
  if (!stageFrom) return 'bulletins';
  if (index >= stageFrom.things) return 'things';
  if (index >= stageFrom.weather) return 'weather';
  return 'bulletins';
}

/**
 * Whether a parsed `/api/area-content/` answer has its documented shape.
 *
 * SNOW-1318: `resorts` is required, so an answer from before the field
 * (a stale cached copy) is a short plan, never one confidently without
 * resort sheets.
 *
 * @param {*} data
 * @returns {boolean}
 */
function isAreaContent(data) {
  return (
    !!data &&
    Array.isArray(data.regions) &&
    Array.isArray(data.weather) &&
    Array.isArray(data.resorts)
  );
}

/**
 * Whether a parsed `/api/area-items/` answer has its documented shape
 * (SNOW-965).
 *
 * @param {*} data
 * @returns {boolean}
 */
function isAreaItems(data) {
  return !!data && Array.isArray(data.trips) && Array.isArray(data.pins);
}

// SNOW-958: the bound on the `/api/area-content/` request below. TWO
// literals hold this value, one per script-loading context: this one and
// `offline_audit.js`'s MANIFEST_FETCH_BUDGET_MS, which bounds the same
// endpoint from the `/offline/` page's per-row Update control.
//
// They cannot share one literal, and that is a hard constraint rather
// than an oversight. The obvious shared home is
// `basemap_download_core.js` — the one module both pages load — but
// `sw.js`'s AUDIT_SCRIPTS precaches exactly two files
// (`offline_audit_core.js` and `offline_audit.js`) so the audit runs on
// `/static/offline.html`, where the core module does not exist; and the
// core module is a dependency-free pure IIFE by contract (its own
// header, cited by `activeBasemapRenderDependencyURLs` above as the
// reason THAT composer stays in this file), with no platform I/O in it
// at all. So this is the same review-discipline duplication
// BASEMAP_PINNED_CACHE_PREFIX below documents across its four contexts:
// changing one copy means checking the other.
//
// Generous, because this is a deliberate press over a real network
// rather than a storage probe, and because it is a ceiling on a hang
// rather than a target — see `offline_audit.js`'s own comment on the
// twin constant for the full reasoning.
const AREA_CONTENT_FETCH_BUDGET_MS = 15000;

// SNOW-1416: how long `_heldContentUrls` waits for the worker's answer. One
// cache read per url, so generous; past it the sync fetches the whole plan.
const HELD_CONTENT_BUDGET_MS = 5000;

/**
 * Ask the server what one rectangle contains — `/api/area-content/`, or
 * (SNOW-965) the reader's own `/api/area-items/`. Both are bbox-keyed GETs
 * answering JSON, so they share one bounded reader.
 *
 * BOUNDED (SNOW-958), for the reason
 * `docs/decisions/bounded-offline-read-paths.md` gives and SNOW-918
 * closed elsewhere: a connection that accepts the handshake but never
 * answers — a captive portal, a lift — leaves a bare `fetch` pending for
 * the browser's full network timeout, with no catch branch to reach
 * because nothing rejects. Every caller of this function awaits it after
 * its control is already painted `busy`: `assembleAreaContentURLs` →
 * `basemap_download_runner.js`, `map_region_download.js`'s tap-to-refresh
 * roundel, and `refreshAreaContent`'s Manage-downloads row. Unbounded,
 * all three sat disabled with no way out short of a reload.
 *
 * An expired bound reads as an endpoint that did not answer, which is
 * already the documented `null` case below — the plan comes back short
 * and the run reports a shortfall, which is the honest outcome and the
 * one every other read on this path degrades to.
 *
 * @param {string|undefined} endpoint `#map`'s `data-area-content-url` or
 *   `data-area-items-url`.
 * @param {number[]} bbox The area's rectangle, `[west, south, east, north]`.
 * @param {(data: *) => boolean} isValid Whether the parsed answer has the
 *   endpoint's documented shape.
 * @param {{principal?: string}} [meta] SNOW-1308: filled with the answer's
 *   `X-Snowdesk-Principal`, where the caller asks.
 * @returns {Promise<Object|null>} The answer, or ``null`` for a missing
 *   endpoint, a failed request, a request that ran out of budget, or an
 *   answer that is not the documented shape — all four are "cannot say",
 *   which the caller reports as a shortfall rather than as an empty area.
 */
/**
 * SNOW-1417: the SAC tours inside an area, with the urls that open them
 * offline.
 *
 * The area's rectangle is cut into boxes the endpoint answers
 * (`tourBoxes`), each asked for in turn with the same budget as the area
 * endpoints, plus the whole set thinned (`?overview=1`), which the map
 * draws below z12. The box and overview urls are warmed too, in the exact
 * form ski_tours.js asks for them, so the layer draws offline.
 *
 * Null on a page without the ski-touring layer (the `route_drawing` flag
 * off), which is not a shortfall.
 *
 * @param {HTMLElement} mapEl
 * @param {number[]} bbox
 * @returns {Promise<{tours: Array<{uuid: string, name: string, urls: string[]}>,
 *   boxUrls: string[], short: boolean, failed: Object[]}|null>} SNOW-1583:
 *   `failed` holds each box request that did not answer.
 */
async function fetchAreaTours(mapEl, bbox) {
  const core = self.pwaBasemapDownloadCore;
  const base = mapEl.dataset.skiToursUrl || '';
  if (!base || !core || typeof core.tourBoxes !== 'function') return null;
  const boxes = core.tourBoxes(bbox);
  const boxUrls = boxes.map((box) => core.tourBoxURL(base, box));
  const answers = [];
  // SNOW-1583: the boxes that did not answer, for the tours part's count.
  const failed = [];
  for (const url of boxUrls) answers.push(await fetchJsonBounded(url, failed));
  // The templates carry the nil uuid, as ski_tours.js's own config does.
  const nil = '00000000-0000-0000-0000-000000000000';
  const plan = core.tourPlan(answers, {
    feature: (mapEl.dataset.skiTourFeatureUrl || '').replace(nil, '__UUID__'),
    terrain: (mapEl.dataset.skiTourTerrainUrl || '').replace(nil, '__UUID__'),
  });
  if (plan.short) {
    window.pwaDebugLog?.record('net', 'download.skiTours.short', { bbox: bbox });
  }
  return {
    tours: plan.tours,
    boxUrls: [base + '?overview=1', ...boxUrls],
    short: plan.short || boxes.length === 0,
    failed: failed,
  };
}

/**
 * SNOW-1417: one JSON answer under the area endpoints' budget, or null.
 *
 * @param {string} url
 * @param {Object[]} [failed] SNOW-1583: a failure is pushed here too.
 * @returns {Promise<any>}
 */
async function fetchJsonBounded(url, failed) {
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), AREA_CONTENT_FETCH_BUDGET_MS) : null;
  // SNOW-1583: and each failure kept for the caller, which counts it.
  const fail = (/** @type {Object} */ info) => {
    _runFetchFailed('content-plan', url, info);
    if (Array.isArray(failed)) failed.push(info);
    return null;
  };
  try {
    let response;
    try {
      response = await fetch(url, controller ? { signal: controller.signal } : {});
    } catch (err) {
      // SNOW-1582: a rejected fetch is a request the run's log names.
      return fail({ error: err });
    }
    if (!response || !response.ok) {
      return fail({
        status: response ? response.status : null,
        why: 'other',
        detail: 'status',
      });
    }
    try {
      return await response.json();
    } catch (_err) {
      return fail({ status: response.status, why: 'parse', detail: 'json' });
    }
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

async function fetchAreaJson(endpoint, bbox, isValid, meta) {
  if (!endpoint) return null;
  // Absent AbortController is not a reason to skip the request — it is a
  // reason to run it unbounded, exactly as before this ticket. Every
  // browser that reaches this code has it; the guard is here so a test
  // harness or an ancient engine degrades to the old behaviour rather
  // than throwing.
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  let timer = null;
  let url;
  try {
    url = endpoint + '?bbox=' + encodeURIComponent(bbox.join(','));
  } catch (_err) {
    return null;
  }
  // SNOW-1583: a failure is logged, and kept on `meta.failed` for the
  // caller, which counts it to every part this request would have fed.
  const fail = (/** @type {Object} */ info) => {
    _runFetchFailed('content-plan', url, info);
    if (meta) meta.failed = info;
    return null;
  };
  try {
    if (controller) {
      timer = setTimeout(() => controller.abort(), AREA_CONTENT_FETCH_BUDGET_MS);
    }
    let response;
    try {
      response = await fetch(url, controller ? { signal: controller.signal } : {});
    } catch (err) {
      // SNOW-1582: every way this answers null is named in the run's log —
      // a rejected fetch (no connection, or the budget's abort), a status,
      // or a body that is not the endpoint's shape.
      return fail({ error: err });
    }
    if (!response || !response.ok) {
      return fail({
        status: response ? response.status : null,
        why: 'other',
        detail: 'status',
      });
    }
    if (meta) {
      // SNOW-1308: the viewer a private answer names (`attest_principal`).
      meta.principal = response.headers?.get?.('X-Snowdesk-Principal') || '';
    }
    let data;
    try {
      data = await response.json();
    } catch (_err) {
      return fail({ status: response.status, why: 'parse', detail: 'json' });
    }
    let valid = false;
    try {
      valid = !!isValid(data);
    } catch (_err) {
      valid = false;
    }
    if (!valid) {
      return fail({ status: response.status, why: 'parse', detail: 'shape' });
    }
    return data;
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}

// SNOW-586: the Cache Storage name prefix every per-area pinned basemap
// bucket shares. FOUR literals hold this value, one per script-loading
// context: this one, static/js/sw.js's BASEMAP_PINNED_CACHE_PREFIX,
// basemap_download_core.js's PINNED_CACHE_PREFIX, and
// map_layer_sync_status.js's PINNED_BASEMAP_CACHE_PREFIX.
//
// SNOW-615: this comment used to say three literals "kept honest against
// each other by tests/js/test_basemap_download_core.js's round-trip
// assertion". That test asserts only that basemap_download_core's
// pinnedCacheName() returns its OWN prefix plus the area id — it cannot
// see this file, sw.js or map_layer_sync_status.js, so it holds nothing
// honest against anything. Cross-file agreement here is a review
// discipline, not an enforced mechanism (the same convention
// basemap_tiles.py's shared golden vector documents for the Python↔JS
// tile math): changing one copy means checking the other three.
//
// Module scope because it used to be copied verbatim into both download
// controls' own closures — see pinnedBasemapCacheURLs's own comment for
// why that duplication is gone.
const BASEMAP_PINNED_CACHE_PREFIX = 'snowdesk-basemap-pinned-';

/**
 * Every URL held across EVERY pinned basemap bucket, as one Set.
 *
 * SNOW-586 replaced the single shared pinned cache with one bucket per
 * downloaded area (`snowdesk-basemap-pinned-<areaId>`), so "is this tile
 * cached?" now means unioning across all of them. This one module-scope
 * reader replaces three near-identical copies of a single-cache lookup
 * (the downloaded-areas overlay, the region control, the custom-area
 * control) that each assumed exactly one pinned cache existed — three
 * copies of the OLD one-liner was defensible repetition; three copies of
 * a union-across-buckets read is drift waiting to happen, so it is lifted
 * here the same way `assembleBasemapDownloadFeedURLs` above was.
 *
 * Never throws. Cache Storage being unavailable, or one bucket failing to
 * enumerate (a concurrent eviction racing this read), both read as "no
 * more URLs from that bucket" rather than aborting the whole union — a
 * caller asking "is X downloaded?" mid-eviction should see the state as
 * it settles, not blow up over the race.
 *
 * @returns {Promise<Set<string>>}
 */
async function pinnedBasemapCacheURLs() {
  const urls = new Set();
  if (!('caches' in window)) return urls;
  try {
    const names = await caches.keys();
    const pinnedNames = names.filter((name) => name.startsWith(BASEMAP_PINNED_CACHE_PREFIX));
    await Promise.all(
      pinnedNames.map(async (name) => {
        try {
          const cache = await caches.open(name);
          const requests = await cache.keys();
          for (const request of requests) urls.add(request.url);
        } catch (_e) {
          // One bucket failing to enumerate must not lose the others.
        }
      }),
    );
  } catch (_e) {
    // Cache Storage unavailable — empty Set, as before this ticket.
  }
  return urls;
}

// SNOW-860: `pinnedBucketAreaIds` moved to
// `static/js/basemap_downloaded_areas.js` with the reader that was its only
// caller. Reach it as `window.pwaBasemapAreas.pinnedBucketAreaIds()`.

// SNOW-612: measured sizes for orphaned buckets, keyed by area id. Held
// for the page's lifetime only — a reload re-measures, which is cheap
// enough given an orphan is by definition a rare leftover, and avoids a
// persisted record that would itself need invalidating when the bucket is
// finally deleted.
//
// Only two things can change a bucket's size — a download run writing into
// it, and an eviction deleting it — and both call
// `forgetPinnedBucketMeasurement` below. Without that, a run that failed
// twice in one page session would report the first attempt's size for the
// bucket the second attempt had since grown.
const ORPHAN_BUCKET_BYTES = new Map();

/**
 * Drop the cached measurement for `areaId` (SNOW-612).
 *
 * @param {string} areaId
 * @returns {void}
 */
function forgetPinnedBucketMeasurement(areaId) {
  ORPHAN_BUCKET_BYTES.delete(areaId);
  AREA_INVENTORY_MEASUREMENTS.delete(areaId);
  AREA_MEASUREMENT_GENERATION.set(areaId, (AREA_MEASUREMENT_GENERATION.get(areaId) || 0) + 1);
}

// SNOW-1487: the inventory's measurements of one area's bucket, by area
// id — see `measureAreaInventory`. Forgotten with the orphan figure above,
// by the same two writers.
const AREA_INVENTORY_MEASUREMENTS = new Map();

// SNOW-1487 review: a measurement walks the bucket over many awaits, so a
// write can land while it runs. Each forget bumps the area's generation,
// and a measurement keeps its answer only when the generation it started
// under is still current and no write into the bucket is in flight
// (`AREA_BUCKET_WRITES`). Otherwise it answers once and caches nothing.
/** @type {Map<string, number>} */
const AREA_MEASUREMENT_GENERATION = new Map();
/** @type {Map<string, number>} */
const AREA_BUCKET_WRITES = new Map();

/**
 * SNOW-1487 review: mark a write into one area's bucket as begun, and
 * forget its measurement. The function returned marks it ended, and
 * forgets the measurement again, since one taken while the write ran saw
 * a part-written bucket. Calling it twice ends the write once.
 *
 * @param {string} areaId
 * @returns {function(): void}
 */
function _beginBucketWrite(areaId) {
  forgetPinnedBucketMeasurement(areaId);
  AREA_BUCKET_WRITES.set(areaId, (AREA_BUCKET_WRITES.get(areaId) || 0) + 1);
  let ended = false;
  return () => {
    if (ended) return;
    ended = true;
    const left = (AREA_BUCKET_WRITES.get(areaId) || 1) - 1;
    if (left > 0) AREA_BUCKET_WRITES.set(areaId, left);
    else AREA_BUCKET_WRITES.delete(areaId);
    forgetPinnedBucketMeasurement(areaId);
  };
}

// SNOW-1487 review: how many bodies one URL class has read, at most,
// when its entries carry no `Content-Length`. Production tiles are served
// compressed and carry none (see `measurePinnedBucketBytes`), so reading
// every body would be thousands of reads on a large area; a sample, spread
// evenly over the class, is read instead and its mean stands for the rest.
const INVENTORY_BODY_SAMPLE = 200;

/**
 * SNOW-1487: one cached entry's `Content-Length`, or 0 when it has none.
 *
 * @param {Response|undefined} response
 * @returns {number}
 */
function _entryLength(response) {
  if (!response) return 0;
  const header = Number(response.headers && response.headers.get('Content-Length'));
  return Number.isFinite(header) && header > 0 ? header : 0;
}

/**
 * SNOW-1487: one cached entry's body size, or null when it cannot be read.
 *
 * @param {Response|undefined} response
 * @returns {Promise<number|null>}
 */
async function _entryBodyBytes(response) {
  if (!response) return null;
  try {
    return (await response.clone().blob()).size;
  } catch (_e) {
    return null;
  }
}

/**
 * SNOW-1487: the bytes one URL class of a bucket holds — the lengths its
 * entries carry, and for the entries with none, the mean of a bounded,
 * evenly spread sample of their bodies (`INVENTORY_BODY_SAMPLE`) times
 * their count.
 *
 * @param {Cache} cache
 * @param {Request[]} requests
 * @returns {Promise<number>}
 */
async function _classBytes(cache, requests) {
  let known = 0;
  /** @type {Request[]} */
  const unsized = [];
  for (const request of requests) {
    const length = _entryLength(await cache.match(request));
    if (length > 0) known += length;
    else unsized.push(request);
  }
  if (unsized.length === 0) return known;
  const sample = Math.min(unsized.length, INVENTORY_BODY_SAMPLE);
  let read = 0;
  let readBytes = 0;
  for (let k = 0; k < sample; k += 1) {
    const request = unsized[Math.floor((k * unsized.length) / sample)];
    const bytes = await _entryBodyBytes(await cache.match(request));
    if (bytes === null) continue;
    read += 1;
    readBytes += bytes;
  }
  return known + (read ? Math.round((readBytes / read) * unsized.length) : 0);
}

/**
 * SNOW-1487: what one area's bucket holds, measured — the map's bytes,
 * the terrain data's bytes, and whether every terrain tile the record
 * implies is there.
 *
 * The record keeps one total, written by the run that made it and grown
 * by each sync; split by an estimate it read "0 MB" for a map whenever
 * the estimate ran over the total. So the inventory measures instead, by
 * URL class: an entry under the terrain-class or elevation template is
 * terrain data, and everything else in the bucket is the map. An entry's
 * size is its `Content-Length`; where entries carry none, a bounded sample
 * of their bodies is read (`_classBytes`), so a large area costs at most
 * `INVENTORY_BODY_SAMPLE` body reads per class. Measured once per area per
 * page and forgotten whenever its bucket changes.
 *
 * @param {string} areaId
 * @param {Object|null} record The area's stored record.
 * @returns {Promise<{mapBytes: number, terrainBytes: number,
 *   terrainHeld: (boolean|null)}|null>} Null when the bucket cannot be
 *   read. `terrainHeld` is null for an area with no terrain tiles to hold.
 */
async function measureAreaInventory(areaId, record) {
  if (AREA_INVENTORY_MEASUREMENTS.has(areaId)) return AREA_INVENTORY_MEASUREMENTS.get(areaId);
  if (!('caches' in window) || !areaId) return null;
  const generation = AREA_MEASUREMENT_GENERATION.get(areaId) || 0;
  /** @param {string} template */
  const prefixOf = (template) => (template ? template.split('{z}')[0] : '');
  const msa = terrainMsaTiles();
  const prefixes = [
    prefixOf(terrainClassTileTemplate()),
    prefixOf(elevationTileTemplate()),
    prefixOf(msa ? msa.template : ''),
  ].filter(Boolean);
  let measured;
  try {
    const cache = await caches.open(BASEMAP_PINNED_CACHE_PREFIX + areaId);
    const requests = await cache.keys();
    const held = new Set();
    /** @type {Request[]} */
    const mapRequests = [];
    /** @type {Request[]} */
    const terrainRequests = [];
    for (const request of requests) {
      held.add(request.url);
      if (prefixes.some((prefix) => request.url.startsWith(prefix))) terrainRequests.push(request);
      else mapRequests.push(request);
    }
    const expected = record && record.terrain ? areaTerrainClassTileUrls(record) : [];
    measured = {
      mapBytes: await _classBytes(cache, mapRequests),
      terrainBytes: await _classBytes(cache, terrainRequests),
      terrainHeld: expected.length ? expected.every((url) => held.has(url)) : null,
    };
  } catch (_e) {
    return null;
  }
  const current = (AREA_MEASUREMENT_GENERATION.get(areaId) || 0) === generation;
  if (current && !AREA_BUCKET_WRITES.has(areaId)) AREA_INVENTORY_MEASUREMENTS.set(areaId, measured);
  return measured;
}

/**
 * SNOW-1487: whether a stored area's ground wants the Swisstopo map and
 * the area does not hold it — the inventory's "Swiss map: Not added yet"
 * line, read by the rule Sync adds it by (`_basemapsToAdd`).
 *
 * @param {Object|null} record A `basemap.regions` or `basemap.customAreas` row.
 * @returns {boolean}
 */
function swissMapMissing(record) {
  if (!record) return false;
  return _basemapsToAdd({ record: record, regionId: record.region_id || '' }).length > 0;
}

/**
 * Measure one pinned bucket by summing its entries' `Content-Length`
 * (SNOW-612).
 *
 * Only ever called for an ORPHANED bucket — one with no stored record to
 * read a byte total off. Every other area's size comes from the figure its
 * completed run recorded (SNOW-632: the run's own reported total, not a
 * re-measurement — see `_recordRegionDownload` and
 * `mapCustomDownloadControlInit`'s `finish`), because an area is thousands
 * of entries and measuring them all on every render is precisely what
 * `basemap_manage_core.js`'s header rules out.
 *
 * `Content-Length` rather than the body: `cache.match()` hands back a
 * Response without reading it, so a header sum is N cheap lookups where a
 * `blob()` sum would be N decompressions. An entry with no such header
 * contributes nothing — under-reporting a stranded bucket is better than
 * paying to decode it, and the row is deletable either way. In production
 * this is not a rare edge case for a tile entry specifically: the browser
 * always sends `Accept-Encoding: gzip`, so a live tile response carries NO
 * `Content-Length` at all (curl against the origin confirms it — the
 * header only appears with compression explicitly disabled), and this
 * function has no blob fallback the way `responseBytes`
 * (`basemap_cache_core.js`) does. An orphaned bucket therefore reads ~0
 * bytes here even when it holds real tiles — acceptable for what this is
 * used for (a deletable orphan still needs deleting at 0 MB as much as at
 * its true size), but not a general-purpose measurement. Not fixed here;
 * see this ticket's decision doc for why.
 *
 * @param {string} areaId
 * @returns {Promise<number>} Bytes, or 0 if the bucket cannot be read.
 */
async function measurePinnedBucketBytes(areaId) {
  if (ORPHAN_BUCKET_BYTES.has(areaId)) return ORPHAN_BUCKET_BYTES.get(areaId);
  // SNOW-1138: the walk itself lives in the shared reader
  // (`pwaBasemapAreas.measureBucketBytes`), so `/offline/`'s Reset
  // breakdown sizes an orphan by the same measurement this sheet does.
  // What stays here is the page-session memo above.
  const areasApi = window.pwaBasemapAreas;
  const total =
    areasApi && typeof areasApi.measureBucketBytes === 'function'
      ? await areasApi.measureBucketBytes(areaId)
      : 0;
  ORPHAN_BUCKET_BYTES.set(areaId, total);
  return total;
}

// SNOW-586: reads-through to meta:app's `basemap.budgetMb` device-local
// override, falling back to pwaBasemapDownloadCore.DOWNLOAD_BUDGET_MB
// (500) when no row is present — nothing writes that row yet; SNOW-588's
// managed-downloads UI is what will ever change it, this ticket only
// reads it. Best-effort throughout: a failed read is the default budget,
// never a thrown error blocking a download.
//
// @returns {Promise<number>} The budget in BYTES (planEviction's unit).
async function basemapDownloadBudgetBytes() {
  const core = self.pwaBasemapDownloadCore;
  let mb = core ? core.DOWNLOAD_BUDGET_MB : 500;
  try {
    const row = await window.pwaDb?.get('meta:app', 'basemap.budgetMb');
    const value = row && row.value;
    if (typeof value === 'number' && Number.isFinite(value) && value > 0) mb = value;
  } catch (_e) {
    // Best-effort — the default budget.
  }
  return mb * 1024 * 1024;
}

// SNOW-860: the `meta:app` keys for the custom-area and base-layer
// records, and the reads over them, moved to
// `static/js/basemap_downloaded_areas.js` — the page-agnostic reader both
// the map page and /offline/ now share. The WRITERS stayed here,
// because they belong to the download runs this file drives; they name
// their rows through `window.pwaBasemapAreas.CUSTOM_AREAS_KEY` /
// `.BASE_LAYERS_KEY` so there is still exactly one definition of each key.

/**
 * SNOW-856: the `basemap.baseLayers` record, via the extracted reader
 * (SNOW-860). Kept as a local name because the base-layer writers below
 * read-modify-write through it.
 *
 * Optional-chained rather than assumed: this file's own contract is that
 * a failed read is "no base layer recorded", so a page that somehow
 * loaded it without the reader degrades the same way a thrown IndexedDB
 * error does rather than taking the download path down.
 *
 * @returns {Promise<Array<Object>>}
 */
async function _readBaseLayers() {
  return (await window.pwaBasemapAreas?.readBaseLayers()) || [];
}

/**
 * The bbox every vector source in the active style declares coverage for
 * (SNOW-856) — the UNION of their TileJSON `bounds`.
 *
 * Union rather than intersection, and rather than per-source boxes: the
 * base layer is enumerated once for all sources (one blob, one call to
 * `rangesToTileURLs`), so the choice is which way to err. A union asks a
 * narrower source for a few tiles outside its coverage, which answers 404
 * and which `warmOne` already classifies as `'other'` and carries on past.
 * An intersection would instead leave a HOLE in the wider source, which
 * nothing detects and which shows up as a blank patch offline. Wasting a
 * handful of requests beats silently not downloading ground.
 *
 * A source that declares no `bounds` is claiming all of them, so it
 * collapses the union to null and leaves the camera as the only bound —
 * which is exactly right for the global default basemap.
 *
 * @param {Object} map The live MapLibre instance.
 * @returns {number[]|null} `[minLon, minLat, maxLon, maxLat]`, or null for
 *   "unbounded, or nothing to read yet".
 */
function activeBasemapSourceBounds(map) {
  // The same sources a download fetches, so a protocol source with no
  // bounds of its own (SNOW-1460's `osmclip://`) cannot widen the union to
  // the whole camera.
  const sources = _fetchableBasemapSources(map);
  if (!sources || !sources.length) return null;
  let union = null;
  for (const source of sources) {
    const bounds = source.runtime.bounds;
    // One unbounded source makes the whole union unbounded.
    if (!Array.isArray(bounds) || bounds.length !== 4 || !bounds.every(Number.isFinite)) {
      return null;
    }
    union = union
      ? [
          Math.min(union[0], bounds[0]),
          Math.min(union[1], bounds[1]),
          Math.max(union[2], bounds[2]),
          Math.max(union[3], bounds[3]),
        ]
      : bounds.slice();
  }
  return union;
}

/**
 * The map's own camera extent as a bbox (SNOW-856).
 *
 * Read off the LIVE map rather than from `map.js`'s `MAX_BOUNDS`
 * constant, which is scoped inside that file's IIFE and is in any case
 * loaded AFTER this module. Reading it back through `getMaxBounds()` means
 * there is exactly one definition of where this map can go, and the base
 * layer cannot drift out of agreement with it.
 *
 * @param {Object} map The live MapLibre instance.
 * @returns {number[]|null} `[minLon, minLat, maxLon, maxLat]`, or null on
 *   a map with no max bounds set.
 */
function mapCameraBBox(map) {
  try {
    const bounds = map && typeof map.getMaxBounds === 'function' ? map.getMaxBounds() : null;
    if (!bounds) return null;
    const [[west, south], [east, north]] = bounds.toArray();
    const bbox = [west, south, east, north];
    return bbox.every(Number.isFinite) ? bbox : null;
  } catch (_e) {
    return null;
  }
}

/**
 * The active basemap's base-layer top-up plan (SNOW-856).
 *
 * Resolves the bucket to write into and — the important half — only the
 * urls NOT already cached. That is what makes the base layer a one-off
 * cost rather than a tax on every download: the second area downloaded
 * under a basemap finds an empty list here and the runner returns
 * immediately.
 *
 * Missing-only is also the repair path. A run interrupted halfway leaves a
 * partial bucket, and the next download completes it with no separate
 * machinery, no `incomplete` state and nothing for the user to do.
 *
 * The cached set is the union across EVERY pinned bucket, not just the
 * base layer's own. A z10 tile inside a downloaded region is genuinely
 * available offline whichever bucket holds it, and re-fetching it into a
 * second bucket would spend bytes to store a duplicate.
 *
 * SNOW-929: `urls` is the missing TILES plus the missing DOCUMENTS that
 * draw them, and `deps` states the document list whole so `recordBaseLayer`
 * can store what this bucket is owed rather than what one top-up happened
 * to fetch.
 *
 * @returns {Promise<{areaId: string, basemapKey: string|null,
 *   bandKey: string, bbox: number[], urls: string[], deps: string[]}
 *   |null>} `null` when the style has not settled, when there is no
 *   basemap key to file it under, or when the style's coverage does not
 *   meet the map's own extent. `basemapKey` is the picker's (bucket
 *   identity); `bandKey` is the rendered style's (which band was fetched)
 *   — see the inline comment for why those are two values and not one.
 */

async function resolveBaseLayerPlan() {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !core.baseLayerTileURLs) return null;
  const tileSources = activeBasemapTileSources(MAP);
  const basemapKey = activeBasemapKey();
  // Keyless would mean a bucket nothing can later match to a basemap, so
  // it could never be evicted with the areas that share it.
  if (!tileSources || !basemapKey) return null;
  const cameraBBox = mapCameraBBox(MAP);
  if (!cameraBBox) return null;
  // Read ONCE and reused for both calls below: they must agree, and a
  // second read is a second chance for the style to have changed between
  // the extent this plan reports and the urls it hands over.
  const sourceBounds = activeBasemapSourceBounds(MAP);
  const bbox = core.baseLayerBBox(cameraBBox, sourceBounds);
  if (!bbox) return null;
  // SNOW-868: the band is the BASEMAP's, not one global constant — a
  // national style closes the seam to z9 for 4.4 MB, which the global
  // default cannot do for 121. Threading a key here is also what makes
  // the migration below per-basemap, with no second lookup to keep in
  // step.
  //
  // TWO keys, deliberately, and they must not be tidied into one:
  //
  //   - `bandKey` — which BAND to fetch — is derived from the tile
  //     TEMPLATES of the style that is actually rendered.
  //     `activeBasemapKey()` cannot be used for it: that reads the picker
  //     DOM, which `map_basemap_picker.js` updates synchronously on
  //     click, while `activeBasemapTileSources` above still returns the
  //     OUTGOING style's templates until MapLibre's asynchronous
  //     `setStyle()` has landed. `activeBasemapKey`'s own comment calls
  //     that mismatch harmless precisely because it is display-only and
  //     feeds no decision — selecting the band with it would end that. In
  //     the race window an OpenFreeMap style would be asked for a
  //     national z0-9 band, which is the 121 MB this ticket exists to
  //     avoid, or a national style asked for z0-7.
  //   - `basemapKey` — the BUCKET IDENTITY — stays the picker's. It names
  //     the areaId, the `basemap.baseLayers` entry filed under it, and
  //     the eviction that reads both. `basemapKeyForTileSources` matches
  //     on the template's HOST, and `swisstopo_winter` and
  //     `swisstopo_light` share hosts, so deriving identity from it would
  //     collapse two buckets into one — a behaviour change nobody asked
  //     for.
  //
  // The band is safe on the ambiguous key for exactly the reason identity
  // is not: those two swisstopo styles share a band ([0, 9]) AND a
  // bytes-per-tile figure (96 KB), so the host's inability to tell them
  // apart cannot change the answer. Give them different bands and this
  // stops being true.
  const bandKey = core.basemapKeyForTileSources(tileSources);
  const all = core.baseLayerTileURLs(tileSources, cameraBBox, sourceBounds, bandKey);
  const areaId = core.areaIdForBaseLayer(basemapKey);
  // SNOW-863: a bucket holding anything the CURRENT band does not ask for
  // is from an older one, and is dropped whole before planning.
  //
  // Needed because SNOW-856 shipped z0-9 and the default band is z0-7.
  // Without it, every device that ever ran the old band keeps its z8 and
  // z9 tiles for good: they are a superset, so the missing-url plan below
  // is empty, nothing ever re-warms, and 121 MB sits there on the default
  // basemap with no path out short of a full reset.
  //
  // Detected from the bucket's own contents rather than the record's
  // stored `band`, deliberately — the record can be absent (see
  // `basemapDownloadedAreas`' note on why), and a migration that only
  // fires for devices with an intact record would miss exactly the ones
  // in the worst state. A superset is also the only shape this can be in:
  // the url set is a pure function of band, camera and style.
  //
  // SNOW-868 made the band per basemap and needed nothing added here.
  // Two things follow, and both are the reason:
  //
  //   - `all` is already this basemap's own url set, because `bandKey` is
  //     threaded into `baseLayerTileURLs` above. The comparison is
  //     therefore per-basemap by construction, not by a second lookup
  //     that could drift out of step with the first.
  //   - The national bands WIDEN (z0-7 -> z0-9), so a national bucket
  //     filled under the old band is a strict SUBSET of what the new one
  //     asks for. Subsets are not stale: nothing is evicted, nothing
  //     already held is re-fetched, and the ordinary missing-url plan
  //     below tops the bucket up with the two new levels. Only
  //     OpenFreeMap's old z0-9 buckets are supersets, and dropping those
  //     is exactly what this path already existed to do.
  //
  // SNOW-929 lifted the bucket read out of the old `_baseLayerBucketIsStale`
  // predicate and into this one call, because the plan needs the bucket's
  // OWN contents twice over — once to judge staleness, and once to decide
  // which documents are missing from it (see below). Two reads of the same
  // bucket is two chances for them to disagree.
  const bucketEntries = await _baseLayerBucketURLs(areaId);
  const stale = core.baseLayerStaleEntries(bucketEntries, all).length > 0;
  if (stale) {
    await evictBasemapAreas([areaId]);
    await _forgetBaseLayerRecord(basemapKey);
  }
  // Emptied when the bucket was just dropped: nothing in it is on disk
  // any more, so every document below has to be planned again.
  const bucket = stale ? new Set() : new Set(bucketEntries);
  // SNOW-929: the documents that DRAW the band, planned beside it — the
  // same list, from the same function, that an area download has pinned
  // since SNOW-843/847 (style JSON, each vector source's TileJSON, the
  // sprite JSON+PNG, the glyph ranges).
  //
  // Without them the device holds a band it cannot render. Measured on a
  // cold origin: every base-layer bucket held `.pbf` entries and nothing
  // else, while the four documents sat in the unpinned
  // `snowdesk-basemap-v1` passive cache, which is FIFO-trimmed and
  // evictable — and on a FIRST visit the style and sprite were not cached
  // at all, because MapLibre requests them before the worker is in
  // control. The base layer was the one download path still asking the
  // tiles-only question, and it is the one download nobody chooses: every
  // user gets it just by being shown a basemap.
  //
  // Read once, like `sourceBounds` above, and for the same reason.
  const deps = activeBasemapRenderDependencyURLs(MAP);
  const cached = stale ? new Set() : await pinnedBasemapCacheURLs();
  // The two halves are deduped against DIFFERENT sets, and that asymmetry
  // is the point rather than an oversight (reported on #902 by review,
  // where the first cut of this used the union for both).
  //
  //   - TILES against the union of every pinned bucket. A tile is
  //     genuinely available offline whichever bucket holds it — `sw.js`'s
  //     `_searchPinnedBuckets` walks them all — so re-fetching one to
  //     store a second copy spends megabytes to store a duplicate. That
  //     trade is the one this function has always made; it is unchanged.
  //   - DOCUMENTS against this bucket's OWN contents. The same reasoning
  //     inverts, because the documents are the same URLs for every area
  //     sharing the basemap: a device holding one region download already
  //     has them in THAT bucket, so a union check reads them as cached
  //     and copies nothing here — and deleting that region then takes the
  //     base layer's only render dependencies with it. That is exactly
  //     the blank-map defect this ticket exists to fix, reached by
  //     another route, and it would be invisible: `recordBaseLayer`
  //     declares the full list, so `areaState` would read the bucket as
  //     `incomplete` while a base row carries no Repair control and is
  //     filtered out of the manage panel. At 0.7–1.5 MB the second copy
  //     is worth having; the whole promise of this bucket is that it
  //     renders on its own and outlives any one area.
  const urls = all
    .filter((url) => !cached.has(url))
    .concat(deps.filter((url) => !bucket.has(url)));
  window.pwaDebugLog?.record('cache', 'baselayer.plan', {
    basemapKey: basemapKey,
    // Logged beside it because the two disagreeing is the race above, and
    // a trace that showed only one of them could not tell you it happened.
    bandKey: bandKey,
    bbox: bbox,
    total: all.length,
    // SNOW-929: how many documents the plan carries, so a trace can tell
    // "the band was already complete" from "the band was complete and its
    // style was missing" — which is the state this ticket found devices in.
    deps: deps.length,
    missing: urls.length,
    rebanded: stale,
  });
  return { areaId: areaId, basemapKey, bandKey, bbox, urls, deps };
}

/**
 * SNOW-1473: the overview past the border's top-up plan, from a stored
 * part past the border alone — never the live style, so it plans the same
 * whichever map is on screen.
 *
 * Its own base layer (`BEYOND_OVERVIEW_ID`), on `resolveBaseLayerPlan`'s
 * terms: tiles missing from every pinned bucket (a relief tile held under
 * either of its sources counts), documents missing from this bucket's own
 * entries. Each relief tile carries its second source (`fallbacks`).
 *
 * @param {Object|null|undefined} beyond The stored part.
 * @returns {Promise<{areaId: string, basemapKey: string, bandKey: string,
 *   bbox: number[], urls: string[], deps: string[],
 *   fallbacks: Object<string, string>}|null>} Null for a part it cannot read.
 */
async function resolveBeyondBaseLayerPlan(beyond) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.beyondOverviewPlan !== 'function') return null;
  const overview = core.beyondOverviewPlan(beyond, core.BEYOND_GATE, _swisstopoExtent());
  if (!overview) return null;
  const areaId = core.areaIdForBaseLayer(core.BEYOND_OVERVIEW_ID);
  const bucket = new Set(await _baseLayerBucketURLs(areaId));
  const cached = await pinnedBasemapCacheURLs();
  /** @type {Object<string, string>} */
  const fallbacks = {};
  const relief = [];
  for (const entry of overview.relief) {
    if (cached.has(entry.url) || cached.has(entry.fallback)) continue;
    relief.push(entry.url);
    fallbacks[entry.url] = entry.fallback;
  }
  const urls = [
    ...overview.deps.filter((url) => !bucket.has(url)),
    ...overview.osm.filter((url) => !cached.has(url)),
    ...relief,
  ];
  return {
    areaId: areaId,
    basemapKey: core.BEYOND_OVERVIEW_ID,
    bandKey: core.BEYOND_OVERVIEW_ID,
    bbox: overview.bbox,
    urls: urls,
    deps: overview.deps,
    fallbacks: fallbacks,
  };
}

/**
 * Everything in `areaId`'s OWN pinned bucket (SNOW-929).
 *
 * This was `_baseLayerBucketIsStale(areaId, expected)` until SNOW-929 —
 * the same Cache Storage read with the staleness verdict folded into it.
 * `resolveBaseLayerPlan`, its only caller, now needs the entries
 * themselves rather than a boolean: it judges staleness through
 * `core.baseLayerStaleEntries` (pure and truth-tabled — SNOW-863's
 * re-banding migration, narrowed to tile entries) AND asks which of the
 * band's DOCUMENTS this bucket is missing. A second read for the second
 * question would be a second chance for the two to disagree, so the read
 * moved out here and the judgements moved up there.
 *
 * Deliberately this bucket alone, NOT `pinnedBasemapCacheURLs`' union
 * across every pinned bucket. The two are the right answer to two
 * different questions and `resolveBaseLayerPlan` uses both — see its own
 * comment for why a document has to be in THIS bucket while a tile may
 * be in any.
 *
 * Best-effort: a bucket that cannot be read reads as EMPTY. Every caller
 * has to be safe on that, and both are — an empty set is "not stale", so
 * a transient Cache Storage failure can never destroy a good download,
 * and it is "plan every document", which at worst re-fetches ~1 MB the
 * bucket already had.
 *
 * @param {string} areaId
 * @returns {Promise<string[]>} The bucket's entry urls, in Cache
 *   Storage's own order. `[]` for an absent, empty or unreadable bucket.
 */
async function _baseLayerBucketURLs(areaId) {
  if (!('caches' in window)) return [];
  try {
    const core = self.pwaBasemapDownloadCore;
    const cache = await caches.open(core.pinnedCacheName(areaId));
    const requests = await cache.keys();
    return requests.map((request) => request.url);
  } catch (_e) {
    return [];
  }
}

/**
 * Drop one basemap's `basemap.baseLayers` entry (SNOW-863).
 *
 * Paired with the eviction above so a re-banded bucket does not leave its
 * old byte total behind on the budget. Best-effort — a stale record with
 * no bucket produces no row (see `basemapDownloadedAreas`), so failing
 * here costs nothing the reader sees.
 *
 * @param {string} basemapKey
 * @returns {Promise<void>}
 */
async function _forgetBaseLayerRecord(basemapKey) {
  if (!window.pwaDb) return;
  try {
    const existing = await _readBaseLayers();
    await window.pwaDb.put('meta:app', {
      key: window.pwaBasemapAreas.BASE_LAYERS_KEY,
      value: existing.filter((entry) => entry && entry.basemapKey !== basemapKey),
    });
  } catch (_e) {
    // Best-effort — see docstring.
  }
}

/**
 * Record what a base-layer top-up fetched (SNOW-856).
 *
 * `bytes` ACCUMULATES across top-ups rather than replacing, because a
 * top-up only ever fetches what was missing: a run that completes a
 * half-warmed layer reports only its own half, and overwriting would halve
 * the recorded size of a bucket that just got bigger. The same reasoning
 * `planEviction` applies to a re-downloaded area does not hold here — that
 * is a replacement, this is an addition.
 *
 * Best-effort: a base layer whose record fails to write still SERVES (the
 * bucket is on disk and `_searchPinnedBuckets` finds it). All that is lost
 * is its line in the budget, and the next top-up writes one.
 *
 * @param {Object|null} result The warm run's report.
 * @param {{areaId: string, basemapKey: string|null, bbox: number[],
 *   deps?: string[]}} plan
 * @returns {Promise<void>}
 */
/**
 * Fetch the shown basemap's z0-7 overview, if this device has not got it
 * (SNOW-867).
 *
 * The wide half is the app's own map data, and it is small — measured
 * across the four basemaps on 2026-09-07: OpenFreeMap 12.6 MB (56 tiles,
 * world bounds so nothing clips it), IGN 4.0 MB, basemap.at 3.2 MB,
 * Swisstopo 2.7 MB (25 tiles, two sources each). All four on one device is
 * about 22 MB.
 *
 * At that size it should not wait for a download. It used to arrive as a
 * top-up after the first area was downloaded, which meant a user who
 * simply switched basemap and went offline had no zoomed-out map at all,
 * and a user who did download one paid for their area and the overview in
 * the same wait. Fetching it when the basemap is first SHOWN separates the
 * two: the map you are looking at is complete on its own, and a download
 * is only ever the area you asked for plus its own deep zooms.
 *
 * Online only, and best-effort throughout: it is not the user's request,
 * so it must never surface an error, block anything, or spend a byte on a
 * connection they have told the app not to use. `resolveBaseLayerPlan`
 * hands back only the urls not already cached, so the common case — every
 * later switch back to a basemap — resolves an empty list and fetches
 * nothing.
 *
 * SNOW-929: what it fetches is the band AND the documents that draw it —
 * see `resolveBaseLayerPlan`. That adds roughly 0.7–1.5 MB to a band of
 * 2.7–12.6 MB, and it is the difference between holding a map and holding
 * tiles nothing can read.
 *
 * @returns {Promise<void>} Always resolves.
 */
// How long `warmBaseLayerWideBand` waits for the style before giving up
// on this attempt. Bounded because a style that never settles must not
// leave a promise standing for the life of the page; the next basemap
// change, or the next app open, tries again.
const WIDE_BAND_STYLE_SETTLE_MS = 10000;

// Basemap keys whose wide half this session has already warmed. The plan
// itself is the real check — it resolves only the urls NOT already cached
// — but resolving one walks EVERY pinned bucket's key list, several
// thousand entries on a device holding a few areas, and a user flipping
// through the picker triggers a walk per switch. Session-scoped rather
// than persisted: a reload should re-check the disk, not trust a memory
// of it.
const WARMED_WIDE_BANDS = new Set();

async function warmBaseLayerWideBand() {
  try {
    const connectivity = window.pwaConnectivity;
    const online = connectivity ? connectivity.isOnline() : navigator.onLine !== false;
    if (!online) return;
    if (typeof window.pwaWarmCache !== 'function') return;
    const activeKey = activeBasemapKey();
    if (activeKey && WARMED_WIDE_BANDS.has(activeKey)) return;
    let plan = await resolveBaseLayerPlan();
    if (!plan) {
      // No plan means the style has not settled: `activeBasemapTileSources`
      // is gated on `isStyleLoaded()`, which is false for the whole of the
      // boot sequence that resolves MAP_READY_PROMISE. Waiting one `idle`
      // is the difference between warming at boot and not warming until
      // the user next changes basemap — which, for someone who never
      // changes it, is never.
      await new Promise((resolve) => {
        if (!MAP || typeof MAP.once !== 'function') {
          resolve();
          return;
        }
        MAP.once('idle', resolve);
        setTimeout(resolve, WIDE_BAND_STYLE_SETTLE_MS);
      });
      plan = await resolveBaseLayerPlan();
    }
    if (!plan || !Array.isArray(plan.urls) || plan.urls.length === 0) {
      // Nothing missing — which is the answer the session cache above
      // exists to remember.
      if (plan && plan.basemapKey) WARMED_WIDE_BANDS.add(plan.basemapKey);
      // SNOW-1473: and a record of it is complete.
      if (plan && Array.isArray(plan.urls)) await recordBaseLayer(null, plan);
      return;
    }
    // SNOW-929: `glyphPrefix` as well, matching what an area download
    // passes (`basemap_download_runner.js`). The plan enumerates the fixed
    // `GLYPH_RANGES`, which is not every range a style's labels can reach;
    // the prefix additionally lets the worker PROMOTE ranges already in
    // the passive cache into this bucket (`sw.js`'s `_promoteGlyphs`), so
    // a band gets both the ranges we can name and the ones browsing found.
    const warming = window.pwaWarmCache(plan.urls, {
      pinned: true,
      areaId: plan.areaId,
      glyphPrefix: activeBasemapGlyphPrefix(MAP),
    });
    if (!warming) return;
    const result = await warming;
    await recordBaseLayer(result, plan);
    // Only a run that lost nothing is remembered: a partial warm has to be
    // retried on the next switch, which is how an interrupted first visit
    // completes itself.
    if (plan.basemapKey && result && !Number(result.failed)) {
      WARMED_WIDE_BANDS.add(plan.basemapKey);
    }
    // The layers menu claims a basemap is available offline; one more
    // filled bucket can change that answer.
    window.pwaLayerSyncStatus?.refresh();
  } catch (_err) {
    // Best-effort by design — the next switch to this basemap retries
    // whatever this attempt left missing.
  }
}

/**
 * SNOW-1473: mark one basemap's base-layer record complete, where it has
 * one — a top-up's plan has just found nothing missing in its bucket.
 * Best-effort, as `recordBaseLayer` is.
 *
 * @param {string} basemapKey
 * @returns {Promise<void>}
 */
async function _markBaseLayerComplete(basemapKey) {
  const core = self.pwaBasemapDownloadCore;
  try {
    const existing = await _readBaseLayers();
    const previous = existing.find((entry) => entry && entry.basemapKey === basemapKey);
    if (previous && previous.complete !== true) {
      await window.pwaDb.put('meta:app', {
        key: window.pwaBasemapAreas.BASE_LAYERS_KEY,
        value: existing.map((entry) => (entry === previous ? { ...entry, complete: true } : entry)),
      });
    }
  } catch (err) {
    console.warn('base layer record write failed', err);
  }
  if (core && basemapKey === core.BEYOND_OVERVIEW_ID) await refreshBeyondOverviewHeld();
}

async function recordBaseLayer(result, plan) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !window.pwaDb || !plan || !plan.basemapKey) return;
  // SNOW-1473: a plan that found nothing missing is a base layer checked
  // whole, so an existing record is marked complete, and nothing else.
  if (Array.isArray(plan.urls) && plan.urls.length === 0) {
    await _markBaseLayerComplete(plan.basemapKey);
    return;
  }
  // A cancelled or wholly-failed top-up has nothing to record. A PARTIAL
  // one does: those bytes are on disk and the budget has to know.
  if (!result || !(Number(result.ok) > 0)) return;
  try {
    const existing = await _readBaseLayers();
    const previous = existing.find((entry) => entry && entry.basemapKey === plan.basemapKey);
    const next = existing.filter((entry) => entry && entry.basemapKey !== plan.basemapKey);
    next.push({
      basemapKey: plan.basemapKey,
      // SNOW-868: the band this basemap actually asked for, not the
      // default one. Writing the constant here recorded z0-7 against a
      // bucket holding z0-9, which is the read the re-banding check in
      // `resolveBaseLayerPlan` deliberately does not trust (it goes to
      // the bucket's own contents via `_baseLayerBucketURLs` instead) —
      // but a wrong number in a stored
      // record is a trap for the next reader either way.
      //
      // `plan.bandKey`, NOT `plan.basemapKey`: the record has to state the
      // band that was FETCHED, and the fetch was planned off the rendered
      // style's templates. Those two keys differ inside the basemap-switch
      // race `resolveBaseLayerPlan` documents, and recording the picker's
      // band there would write the number the run did not use.
      band: core.baseLayerBand(plan.bandKey),
      bbox: plan.bbox,
      // SNOW-929: the documents this bucket needs to RENDER the band —
      // recorded on the same terms as a region's or a custom area's, so
      // the offline report and the downloaded-areas reader can verify a
      // base layer by what it draws rather than asserting it draws with
      // nothing (which is what both of them used to say).
      //
      // The WHOLE list, not the subset this top-up fetched: the question
      // a reader asks later is "what does this bucket need?", and a
      // top-up that found the style already cached would otherwise record
      // a bucket that needs no style.
      deps: Array.isArray(plan.deps) ? plan.deps : [],
      bytes: (Number(previous && previous.bytes) || 0) + (Number(result.bytes) || 0),
      savedAt: new Date().toISOString(),
      // SNOW-1473: whether this top-up fetched everything it planned, so
      // a download can tell an overview it need not price again. A
      // cancelled run (a Cancel, going offline) or a short one is not.
      complete:
        result.cancelled !== true &&
        !Number(result.failed) &&
        Number(result.ok) >= (Array.isArray(plan.urls) ? plan.urls.length : Infinity),
    });
    await window.pwaDb.put('meta:app', {
      key: window.pwaBasemapAreas.BASE_LAYERS_KEY,
      value: next,
    });
  } catch (err) {
    console.warn('base layer record write failed', err);
  }
  forgetPinnedBucketMeasurement(plan.areaId);
  if (core.BEYOND_OVERVIEW_ID && plan.basemapKey === core.BEYOND_OVERVIEW_ID) await refreshBeyondOverviewHeld();
}

/**
 * SNOW-635: the `basemap.customAreas` record, via the extracted reader
 * (SNOW-860 — `static/js/basemap_downloaded_areas.js`), which also owns
 * the lazy migration from the legacy single-row `basemap.customArea`.
 * Kept as a local name because every custom-area writer below
 * read-modify-writes through it.
 *
 * Optional-chained for the same reason `_readBaseLayers` above is: a
 * missing reader reads as "nothing recorded", never as a throw on the
 * boot path.
 *
 * @returns {Promise<Array<Object>>}
 */
async function _readCustomAreas() {
  return (await window.pwaBasemapAreas?.readCustomAreas()) || [];
}

/**
 * SNOW-635: persist `areas` to `basemap.customAreas`. Best-effort — see
 * `_readCustomAreas`'s docstring for why this must never throw.
 *
 * Always a `put`, even for an empty array — never a `delete` — so removing
 * the last custom area leaves the key present with value `[]`, not absent.
 * An absent key is exactly what `_readCustomAreas` treats as "try the
 * legacy migration", and that legacy row is long gone by the time a device
 * has ever HAD a custom area to delete.
 *
 * @param {Array<Object>} areas
 * @returns {Promise<boolean>} Whether the write landed.
 */
async function _writeCustomAreas(areas) {
  if (!window.pwaDb) return false;
  try {
    await window.pwaDb.put('meta:app', {
      key: window.pwaBasemapAreas.CUSTOM_AREAS_KEY,
      value: areas,
    });
    return true;
  } catch (_e) {
    return false;
  }
}

/**
 * SNOW-635: the ordinal for a NEW custom area — one above the highest
 * currently stored (`0` when there are none, so the first area is `1`).
 *
 * No persisted counter to keep in sync: deriving it fresh from what is
 * actually on disk means two areas can never collide on it. Gappy after a
 * delete (deleting 1 of {1, 2} leaves the next add at 3, not 2) is the
 * correct trade — reusing a freed number would put two different areas
 * under the same default name in the user's memory across sessions.
 *
 * @returns {Promise<number>}
 */
async function _nextCustomAreaOrdinal() {
  const areas = await _readCustomAreas();
  let max = 0;
  for (const entry of areas) {
    const n = Number(entry && entry.ordinal);
    if (Number.isFinite(n) && n > max) max = n;
  }
  return max + 1;
}

/**
 * SNOW-635: append `area` to `basemap.customAreas`, replacing any existing
 * entry with the same id — mirrors `_recordRegionDownload`'s
 * filter-then-push. A collision is not expected (every add mints a fresh
 * id via `generateCustomAreaId`), but this keeps the write idempotent
 * rather than assuming it.
 *
 * @param {{id: string, ordinal: number, name?: string, bbox: number[],
 *   band: number[], centre_tile: Object, template: string,
 *   basemapKey?: string|null, bytes: number, savedAt: string}} area
 * @returns {Promise<void>}
 */
async function _appendCustomArea(area) {
  // `_readCustomAreas` owns the lazy migration off the legacy single-row
  // key, which cannot run inside the transaction below (it writes one key
  // and deletes another) — see `_stampAreaContent` for the same pattern.
  const existing = await _readCustomAreas();
  // SNOW-1142: every custom-area writer — a framed area, a drop zone, a
  // restore — reaches the record through here, so this is the one place
  // the principal is stamped: the signed-in account's id ('' anonymous)
  // for a new record, the predecessor's stamp for one that replaces it.
  //
  // SNOW-1142 review: and the authoritative read, the stamp and the write
  // are ONE transaction. Writing back the array read above would erase a
  // principal another tab's `recordHeld` committed in between, leaving
  // that area claimable by a second account.
  const sync = window.pwaDownloadsSync;
  let stamped = area;
  const replace = (/** @type {Array<any>} */ list) => {
    const next = list.filter((entry) => !entry || entry.id !== area.id);
    const previous = list.find((entry) => entry && entry.id === area.id);
    stamped =
      sync && typeof sync.stampPrincipal === 'function' ? sync.stampPrincipal(area, previous) : area;
    next.push(stamped);
    return next;
  };
  const key = window.pwaBasemapAreas?.CUSTOM_AREAS_KEY;
  if (window.pwaDb && key && typeof window.pwaDb.readModifyWrite === 'function') {
    try {
      await window.pwaDb.readModifyWrite('meta:app', key, (row) => ({
        key,
        value: replace(Array.isArray(row && row.value) ? row.value : existing),
      }));
      self.pwaDownloadRunLog?.stage(area.id, 'record', { planned: 1, ok: 1 });
    } catch (err) {
      // Best-effort, as `_writeCustomAreas` is. SNOW-1582: but no longer
      // silent — the run's log names the write that failed, since an area
      // whose record is missing reads as an unfinished download.
      self.pwaDownloadRunLog?.recordFailed(area.id, err);
    }
  } else {
    await _writeCustomAreas(replace(existing));
    self.pwaDownloadRunLog?.stage(area.id, 'record', { planned: 1, ok: 1 });
  }
  notifyDownloadsChanged();
  // SNOW-749: and record the DEFINITION against the account, from the same
  // moment the device record is written so the two cannot disagree about
  // what was downloaded. Enqueued through the mutation queue, so an area
  // framed and downloaded with no signal is recorded when the device
  // surfaces; a no-op for a signed-out visitor. Never awaited for its outcome and never able to fail the
  // download: the tiles are what the user asked for, and they are already
  // on disk by the time this runs.
  //
  // The name is the STORED one only. An unrenamed area's "Custom area N"
  // default is filled in at read time from `ordinal` (see
  // `basemapDownloadedAreas`), in the language active then — persisting it
  // to the account would freeze one device's language into a row every
  // other device reads.
  // SNOW-1583: a download whose map did not land whole is recorded on this
  // device, for its dot and its retry, and told to the account once it is.
  if (stamped.outcome === 'unusable') return;
  await sync?.push({
    areaId: area.id,
    bbox: area.bbox,
    basemapKey: area.basemapKey,
    name: area.name || '',
    // SNOW-1072: the opt-in travels with the definition, so another
    // device downloading this area fetches the same tile families.
    terrain: !!area.terrain,
    // SNOW-1136: and its kind, so a drop zone is restored as a drop zone.
    type: area.type,
    // SNOW-1142: `push` records only the signed-in account's own area.
    principal: stamped.principal,
  });
}

/**
 * SNOW-635: rename a custom area, writing `name` onto its
 * `basemap.customAreas` entry.
 *
 * Regions are never renameable (see `basemap_manage_core.js`'s
 * `manageRows` — a region's name is its real name), so this only ever
 * touches a custom-area entry, identified by the SAME id its pinned
 * bucket uses. Best-effort: the manage sheet's own re-render, not a
 * return value here, is what tells the user whether it landed.
 *
 * @param {string} areaId
 * @param {string} name
 * @returns {Promise<boolean>} Whether the write landed.
 */
async function renameCustomArea(areaId, name) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !core.isCustomAreaId(areaId)) return false;
  const existing = await _readCustomAreas();
  if (!existing.some((entry) => entry && entry.id === areaId)) return false;
  const next = existing.map((entry) =>
    entry && entry.id === areaId ? { ...entry, name: name } : entry,
  );
  const ok = await _writeCustomAreas(next);
  // SNOW-749: carry the new name to the account row too, so the area reads
  // the same on every device. Only after the local write landed — the
  // sheet renders from the local record, so a name that did not stick here
  // must not be claimed anywhere else. A no-op with the flag off or the
  // visitor signed out.
  //
  // SNOW-1142: and only for the signed-in account's own area. Renaming
  // another account's area held on this browser renames it here alone; a
  // legacy or anonymous one takes the new name to the account when
  // `adopt()` claims it.
  const sync = window.pwaDownloadsSync;
  const entry = existing.find((candidate) => candidate && candidate.id === areaId);
  const own =
    !sync ||
    typeof sync.ownership !== 'function' ||
    sync.ownership(entry && entry.principal, sync.principal()) === 'own';
  if (ok && own) await sync?.rename(areaId, name);
  return ok;
}

// SNOW-860: the reader itself now lives in
// `static/js/basemap_downloaded_areas.js`, page-agnostic, so
// /offline/'s "what will Reset local data delete" breakdown reads
// the SAME list the Manage downloads sheet does — the two surfaces cannot
// disagree about what is on this device, which is the whole reason the
// extraction happened rather than a second reader being written. This is
// the map page's binding for it, and it stays a bare identifier because
// half a dozen call sites in this file and in `map.js` read it as one.
//
// The two things this file still supplies:
//
//   - `MAP_STRINGS` (map_state.js), so a custom area's numbered default
//     name and the shared overview map's name arrive in the language the
//     map page rendered. `/offline/` passes its own panel's copies.
//   - `measurePinnedBucketBytes`, for an ORPHANED bucket with no record to
//     read a size off — the shared reader's own `measureBucketBytes`
//     (SNOW-1138 moved the walk there) behind this page's memo. `/offline/`
//     passes the same walk, so an orphan is the same size on both.
//
// @returns {Promise<Array<{id: string, name?: string, bytes: number,
//   savedAt: string, basemapKey: string|null}>>}
async function basemapDownloadedAreas() {
  return window.pwaBasemapAreas.downloadedAreas({
    strings: MAP_STRINGS,
    measureBytes: measurePinnedBucketBytes,
  });
}

/**
 * SNOW-645: every DISTINCT set of tile sources currently downloaded, paired
 * with the basemap it was fetched under — the input `refreshDownloadedOverlay`
 * (static/js/map.js) needs to paint every basemap's downloads at once,
 * each in its own identity colour, rather than only the active basemap's.
 *
 * SNOW-843: a record's stored `template` field is no longer a template
 * string — it is the whole tile-source spec
 * (`pwaBasemapDownloadCore.tileSources`), because a basemap is one or more
 * vector sources each served from one or more hosts. The FIELD keeps its
 * name, since it is persisted in `meta:app` and a record written before
 * this ticket still holds a bare string there (which `tileSources`
 * normalises). What this function RETURNS is named for what it is.
 *
 * Deliberately NOT `basemapDownloadedAreas()` widened to carry `template` —
 * that reader is the canonical, lossy-by-design normaliser eviction
 * planning and the Manage downloads sheet share (see its own docstring),
 * and neither of those callers has any use for a tile template. This reads
 * `basemap.regions` and `basemap.customAreas` directly instead, which is
 * the same pair of records `basemapDownloadedAreas()` reads — this
 * function is a sibling of it, not a wrapper around it.
 *
 * One source spec can appear on more than one recorded area (several
 * regions, or a region and a custom area, downloaded under the same
 * basemap) — this dedupes on `tileSourcesKey`, since `cachedTilesFromURLs`
 * is run once per spec regardless of how many areas share it. If two
 * records disagree about that spec's `basemapKey` (only possible with a
 * pre-SNOW-645 keyless record alongside a keyed one for the same spec), the
 * non-empty key wins — an unresolved basemap should never shadow a known
 * one.
 *
 * A record with NO `template` (written before SNOW-632) falls back to the
 * ACTIVE basemap's sources rather than being skipped. Skipping it was the
 * bug behind "the roundel says Downloaded but the map draws no squares":
 * `_probeDone` (map_region_download.js) reads a missing template as "the
 * active basemap's", so the roundel resolves `done` off real cached tiles,
 * while this function — the overlay's only source of templates — dropped
 * the record entirely and the overlay had nothing to scan for. The two
 * surfaces disagreed about a download that was genuinely on disk.
 *
 * The fallback cannot invent coverage: the caller still runs
 * `cachedTilesFromURLs` against real Cache Storage contents, so a record
 * whose tiles were fetched under some OTHER basemap simply matches nothing
 * and contributes no squares — the same empty answer as before, just
 * reached by looking rather than by skipping.
 *
 * @returns {Promise<Array<{tileSources: string[][], basemapKey: string}>>}
 *   `tileSources` is the normalised (SNOW-843) source spec, ready to hand
 *   straight to `cachedTilesFromURLs`. `basemapKey` is always a string,
 *   `''` for unknown — never `null` — so a caller can use it as a MapLibre
 *   `match` arm directly. Empty when nothing is recorded, or the reads fail
 *   — best-effort, matching `basemapDownloadedAreas()`'s own
 *   degrade-to-nothing behaviour.
 */
async function basemapDownloadedTemplates() {
  const core = self.pwaBasemapDownloadCore;
  if (!core) return [];
  // key -> {tileSources, basemapKey}
  const bySources = new Map();
  // Resolved once, not per record: it reads the live style, and every
  // templateless record falls back to the same answer. Null (no style
  // settled yet) leaves those records skipped exactly as before.
  const activeSources = activeBasemapTileSources(MAP);
  const activeKey = activeBasemapKey();
  const record = (stored, basemapKey) => {
    const resolved = core.tileSources(stored || activeSources);
    if (!resolved.length) return;
    // A record with no sources of its own borrows the active basemap's KEY
    // too — its own is equally absent, and the pair has to stay consistent
    // or the overlay would colour the active basemap's tiles as "unknown"
    // green.
    const key = (stored ? basemapKey : basemapKey || activeKey) || '';
    const mapKey = core.tileSourcesKey(resolved);
    const existing = bySources.get(mapKey);
    if (existing === undefined || (!existing.basemapKey && key)) {
      bySources.set(mapKey, { tileSources: resolved, basemapKey: key });
    }
  };

  if (window.pwaDb) {
    try {
      const row = await window.pwaDb.get('meta:app', 'basemap.regions');
      const regions = Array.isArray(row && row.value) ? row.value : [];
      for (const entry of regions) {
        if (entry) record(entry.template, entry.basemapKey);
      }
    } catch (_e) {
      // Best-effort — see docstring.
    }
  }

  try {
    const customAreas = await _readCustomAreas();
    for (const entry of customAreas) {
      if (entry) record(entry.template, entry.basemapKey);
    }
  } catch (_e) {
    // Best-effort — see docstring.
  }

  return Array.from(bySources.values());
}

/**
 * SNOW-586: pre-flight an incoming `areaId` download of `mb` megabytes
 * against the standing byte budget — the page-side half of the eviction
 * plan (basemap_download_core.js's `planEviction` does the arithmetic;
 * this just gathers its inputs). Uses the worst-case `mb` ESTIMATE, not
 * an actual byte count — the real size is only known after the run
 * completes (`_warmCache`'s reported `bytes`), so pre-flight budgets on
 * the same upper-bound estimate `DOWNLOAD_CEILING_MB` already uses.
 *
 * @param {string} areaId The id of the area about to be (re)downloaded —
 *   `planEviction` excludes its own existing record from the standing
 *   total, so a re-download never counts its own earlier copy against
 *   itself.
 * @param {number} mb
 * @returns {Promise<{fits: boolean, impossible: boolean, evict: string[],
 *   projectedBytes: number, areasById: Map<string, Object>} | null>}
 *   ``null`` when `pwaBasemapDownloadCore` isn't loaded — callers treat
 *   that the same as "nothing to evict, proceed" (the pre-SNOW-586
 *   behaviour), since there is no budget arithmetic to run without it.
 */
async function planBasemapDownloadBudget(areaId, mb) {
  const core = self.pwaBasemapDownloadCore;
  if (!core) return null;
  const [areas, budgetBytes] = await Promise.all([
    basemapDownloadedAreas(),
    basemapDownloadBudgetBytes(),
  ]);
  const incomingBytes = Math.max(0, Number(mb) || 0) * 1024 * 1024;
  // SNOW-749: the budget is what THIS DEVICE is holding, so an area that
  // exists only on the account is not a candidate for eviction — it costs
  // nothing here, and "evicting" it would name an area the user cannot
  // see in a confirm banner and free no bytes at all.
  const onDevice = areas.filter((area) => area.onDevice !== false);
  const plan = core.planEviction(
    onDevice,
    { id: areaId, bytes: incomingBytes },
    budgetBytes,
  );
  const areasById = new Map(onDevice.map((a) => [a.id, a]));
  return { fits: plan.fits, impossible: plan.impossible, evict: plan.evict, projectedBytes: plan.projectedBytes, areasById };
}

/**
 * SNOW-586: delete whole areas — each one's pinned Cache Storage bucket
 * AND its meta:app record — so an eviction can never leave a stale
 * "downloaded" ring or a budget entry with nothing behind it.
 *
 * SNOW-1308: the removal itself moved to `basemap_area_removal.js`
 * (`window.pwaBasemapAreaRemoval.evict`), which the `/offline/` panels
 * load too, so Remove has one implementation on both surfaces. What stays
 * here is what only the map has: forgetting its byte measurement of each
 * bucket, the downloaded-areas overlay, and the page event the region
 * roundel listens for. Behaviour on the map is unchanged.
 *
 * SNOW-856 / SNOW-867: a base layer is not cascaded away with the last
 * area — it is the app's own map data now, fetched when a basemap is
 * SHOWN, and goes with a full reset rather than with a removal. What this
 * leaves on disk is the near half (z8-9) of areas since deleted: a few MB
 * per part of the map, in the same bucket, with nothing to prune it
 * individually.
 *
 * @param {string[]} areaIds
 * @returns {Promise<void>}
 */
async function evictBasemapAreas(areaIds) {
  const removal = window.pwaBasemapAreaRemoval;
  if (!removal) return;
  const removed = await removal.evict(areaIds, {
    // SNOW-612: the bucket is gone, so any measurement of it is too.
    onBucketDeleted: forgetPinnedBucketMeasurement,
  });
  if (!removed) return;
  // SNOW-570: an evicted area's ring must disappear immediately, not at
  // the next refresh trigger.
  window.pwaDownloadedOverlay?.refresh();
  // SNOW-1134: and the region roundel, which painted 'done' for an area
  // removed from the Manage downloads sheet until something unrelated
  // happened to repaint it.
  notifyDownloadsChanged();
}

/**
 * SNOW-1134: tell the page that what this device holds has changed.
 *
 * Dispatched from every local write and eviction of an area's record —
 * `evictBasemapAreas` (the Manage downloads sheet's removal and the
 * budget's automatic eviction both arrive there), `_appendCustomArea`
 * and the region control's `_recordRegionDownload`. ONE event, so a
 * surface that shows download state listens once rather than to each
 * writer; the region roundel re-probes on it. Carries no detail: the
 * listener reads the records for itself, so the two cannot disagree.
 *
 * Never dispatched from an ordinary record HEAL (`_healRegionRecord`): the
 * roundel's own probe heals, and an event there would make every probe
 * schedule the next one. SNOW-1453's one exception is a heal that writes
 * the `elevation` stamp, which the 3D view must hear; the next probe finds
 * the stamp and writes nothing, so it schedules one probe, not a loop.
 *
 * @returns {void}
 */
function notifyDownloadsChanged() {
  document.dispatchEvent(new CustomEvent('snowdesk:downloads-changed'));
}

/**
 * SNOW-871: delete NAMED urls — and, optionally, one PREFIX's worth of
 * unnameable ones — from one area's pinned bucket, leaving the bucket (and
 * every other entry in it) alone.
 *
 * `evictBasemapAreas` above is the whole-area instrument: bucket deleted,
 * record deleted, ring gone. This is the surgical one, and it exists for
 * exactly one caller — the region control replacing its own earlier copy
 * of an area under a different basemap. That bucket is keyed on the region
 * id alone, so both basemaps' tiles share it, and the copy being replaced
 * has to be taken out from UNDER the copy that just landed. `caches.delete`
 * of the whole bucket would take both.
 *
 * The area's record is deliberately untouched: the run that called this
 * has already rewritten it (`_recordRegionDownload`), and this only
 * removes the entries that record no longer describes.
 *
 * Sequential rather than `Promise.all` over the list: a replaced download
 * is hundreds to thousands of urls, and this runs AFTER the roundel has
 * settled green, so there is nothing to be gained by asking the browser
 * for a thousand concurrent Cache Storage transactions on a device that
 * has just finished a large download.
 *
 * Best-effort throughout — a bucket that cannot be opened, or one entry
 * that will not delete, must never surface as an error inside a completed
 * download's `finish`. The cost of a failure here is disk, not
 * correctness: the record already names the new basemap, so nothing reads
 * a leftover entry as available.
 *
 * GLYPHS are why the second argument is not the whole story. A download
 * does not fetch glyph PBFs — sw.js's `_promoteGlyphs` copies whatever the
 * passive cache already held under the style's glyph prefix into the
 * bucket (SNOW-742) — so the set that landed is partial, unpredictable and
 * named by nothing the device stores. `missingRenderDependencies` excludes
 * them for exactly that reason, which means the replaced record's `deps`
 * can never contain one and a url-list prune structurally cannot reach
 * them. Until SNOW-871 they went with the whole-bucket delete; a
 * PREFIX sweep is what replaces that, and it is the only place in this
 * function that reads the bucket rather than being told what to remove.
 *
 * @param {string} areaId The bucket, in `pwaBasemapDownloadCore`'s own
 *   `areaIdForRegion` form — never assembled by hand.
 * @param {string[]} urls Exactly the entries to remove.
 * @param {{prefix: string, spare?: string} | null} glyphs SNOW-871: also
 *   remove every entry starting with `prefix` — the replaced style's glyph
 *   prefix, as `activeBasemapGlyphPrefix` derives it and the record stores
 *   it. `spare` is the prefix the REPLACEMENT promotes under, and nothing
 *   beginning with it is ever deleted: two styles can legitimately be
 *   served from one glyph host, and the incoming copy's labels must
 *   survive the outgoing copy's prune. An empty or absent `prefix` sweeps
 *   nothing — a prefix of `''` matches every entry in the bucket, which is
 *   the whole-bucket delete this function exists to avoid.
 * @returns {Promise<number>} How many entries were actually deleted —
 *   returned for the debug trace and the tests, not for control flow.
 */
async function prunePinnedBasemapURLs(areaId, urls, glyphs) {
  const core = self.pwaBasemapDownloadCore;
  const list = Array.isArray(urls) ? urls : [];
  const prefix = (glyphs && glyphs.prefix) || '';
  const spare = (glyphs && glyphs.spare) || '';
  if (!core || !areaId || !('caches' in window)) return 0;
  if (!list.length && !prefix) return 0;
  let deleted = 0;
  let swept = 0;
  try {
    const cache = await caches.open(core.pinnedCacheName(areaId));
    for (const url of list) {
      try {
        if (await cache.delete(url)) deleted += 1;
      } catch (_e) {
        // One entry refusing to go must not strand the rest.
      }
    }
    if (prefix) {
      // Enumerated AFTER the named deletions, so the sweep never
      // reconsiders an entry that has already gone. `cache.keys()` answers
      // with a snapshot array, so deleting while walking it is safe.
      for (const request of await cache.keys()) {
        const url = request.url;
        if (!url.startsWith(prefix)) continue;
        // The replacement's own glyphs, on a shared host — and the reason
        // this is a `startsWith` rather than an inequality: one prefix can
        // legitimately nest inside the other (`…/fonts/` and
        // `…/fonts/noto/`), and the incoming one wins either way.
        if (spare && url.startsWith(spare)) continue;
        try {
          if (await cache.delete(url)) swept += 1;
        } catch (_e) {
          // As above — best-effort, per entry.
        }
      }
    }
  } catch (_e) {
    // Cache Storage unavailable, or the bucket gone out from under this —
    // both leave the new download intact, which is what matters.
  }
  // SNOW-612: the bucket just changed size, so any measurement of it is
  // stale — same reason an eviction forgets it.
  forgetPinnedBucketMeasurement(areaId);
  window.pwaDebugLog?.record('cache', 'basemap.prune', {
    areaId: areaId,
    asked: list.length,
    deleted: deleted,
    // Separate counts: the named half is checkable against what was asked
    // for, the glyph half is only ever discovered by the sweep itself.
    glyphPrefix: prefix,
    glyphsSwept: swept,
  });
  return deleted + swept;
}

/**
 * SNOW-871: whether ONE area's pinned bucket holds any entry beginning
 * with `prefix`.
 *
 * Area-scoped on purpose, unlike `pinnedBasemapCacheURLs` above, which
 * unions every bucket: the one caller (`_probeDone`'s glyph-prefix heal,
 * map_region_download.js) is establishing a fact about THIS area's own
 * record, and a hit in a sibling area's bucket would prove nothing about
 * it.
 *
 * An empty `prefix` answers `false` rather than "everything matches" — a
 * style with no `glyphs` yields `''` from `activeBasemapGlyphPrefix`, and
 * treating that as a match would heal a record with a prefix that sweeps
 * the whole bucket.
 *
 * @param {string} areaId
 * @param {string} prefix
 * @returns {Promise<boolean>} `false` for an unreadable or absent bucket —
 *   the caller heals nothing on a `false`, which is the safe direction.
 */
async function pinnedAreaCacheHasPrefix(areaId, prefix) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !areaId || !prefix || !('caches' in window)) return false;
  try {
    const cache = await caches.open(core.pinnedCacheName(areaId));
    const requests = await cache.keys();
    return requests.some((request) => request.url.startsWith(prefix));
  } catch (_e) {
    return false;
  }
}

/**
 * SNOW-1453 review: every URL ONE area's pinned bucket holds, or null when
 * the bucket cannot be read.
 *
 * Area-scoped for the reason `pinnedAreaCacheHasPrefix` above is: the
 * elevation stamp is a fact about THIS area's bucket. Judged against the
 * union of every bucket, an area overlapping another would be stamped on
 * the other's tiles, and removing that other area would leave the stamp
 * standing over tiles that have gone.
 *
 * @param {string} areaId
 * @returns {Promise<Set<string>|null>}
 */
async function pinnedAreaCacheURLs(areaId) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !areaId || !('caches' in window)) return null;
  try {
    const cache = await caches.open(core.pinnedCacheName(areaId));
    const requests = await cache.keys();
    return new Set(requests.map((request) => request.url));
  } catch (_e) {
    return null;
  }
}

/**
 * SNOW-1453 review: which of `urls` ONE area's own bucket lacks — how the
 * elevation tiles are judged, since the stamp they earn is the area's own.
 *
 * @param {string} areaId
 * @param {string[]} urls
 * @returns {Promise<string[]|null>} Null when the bucket cannot be read;
 *   an empty list for no `urls`, without reading it.
 */
async function missingFromAreaBucket(areaId, urls) {
  if (!urls.length) return [];
  const own = await pinnedAreaCacheURLs(areaId);
  if (!own) return null;
  return urls.filter((url) => !own.has(url));
}

// SNOW-588: `basemapDownloadedAreas` and `evictBasemapAreas` above, for
// modules OUTSIDE this file — the "Manage downloads" sheet
// (static/js/map_downloads_manager.js), which lists every downloaded area
// and deletes the ones the user picks. (SNOW-871 put two more functions
// between them and this comment, which used to say "the two functions
// above"; `prunePinnedBasemapURLs` and `pinnedAreaCacheHasPrefix` are both
// reached from this file's own lexical scope by the region control, and
// neither is exposed here.)
//
// Both are module scope, so the sheet cannot reach them directly, and
// both are exactly what it needs — which is why it delegates rather than
// reading `basemap.regions` / `basemap.customAreas` for itself. Downloads
// live in TWO records (an array of regions, and — SNOW-635 — an array of
// custom areas), each keyed differently from the Cache Storage bucket it
// owns, and `evictBasemapAreas` already knows how to take an area id back
// to the right half of the right record. A second reader would have to
// re-derive all of that and would be free to drift from the eviction
// path, which is the same state seen from the other side: the budget
// this sheet edits is spent by the planner these functions feed.
//
// Exposed as one frozen object beside pwaDownloadedOverlay, the bridge
// this file already uses for its sibling IIFEs.
// SNOW-867: the shown basemap's z0-7 overview is fetched when it is first
// shown, not when something is first downloaded — see
// `warmBaseLayerWideBand` for the sizes that make that affordable. Two
// triggers, because there are two ways a basemap comes to be on screen:
// the app opening on the one the user left it on, and the picker changing
// it. Both are no-ops once that basemap's wide half is on disk.
//
// The boot trigger is wrapped because this module is also imported on its
// own by the JS unit tests, where `map_state.js` — and so
// `MAP_READY_PROMISE` — does not exist. A bare identifier throws a
// ReferenceError, which is catchable; the listener below needs no such
// guard, since a page with no map dispatches no basemap change.
try {
  MAP_READY_PROMISE.then(() => warmBaseLayerWideBand());
} catch (_e) {
  // Loaded outside the map page. Nothing to warm.
}
document.addEventListener('snowdesk:basemap-changed', () => warmBaseLayerWideBand());

window.pwaBasemapDownloads = Object.freeze({
  /**
   * SNOW-1136 review: whether a pinned download is running anywhere on the
   * page — `pinnedDownloadBusy`, published for callers outside the map's
   * shared script scope.
   *
   * @returns {boolean}
   */
  isBusy: () => pinnedDownloadBusy(),

  /**
   * SNOW-1416: the one content sync at a time — see `claimContentRun`.
   * `take` is a user press's way in; `area` is the background run's
   * current area, '' when it holds none.
   */
  contentRun: Object.freeze({
    claim: (owner) => claimContentRun(owner),
    release: (owner) => releaseContentRun(owner),
    take: () => takeContentRun(),
    current: () => contentRunOwner,
    area: () => contentRunArea,
  }),

  /**
   * SNOW-1418: which of these urls the worker would serve offline — the
   * Downloads inventory's per-row reading. Resolves to null, never
   * rejects, when the worker cannot say.
   *
   * @param {string[]} hrefs Absolute urls.
   * @returns {Promise<Set<string>|null>}
   */
  heldContent: (hrefs) => _heldContentUrls(hrefs).catch(() => null),

  /** SNOW-1416: run the background sync now; resolves to what it tried. */
  backgroundSync: () => runBackgroundSync(),

  /** SNOW-1416: bind the background sync's triggers (the page does, on load). */
  bindBackgroundSync: () => bindBackgroundSync(),

  /**
   * Every recorded area, normalised to
   * `{id, name, bytes, savedAt, basemapKey}` and keyed by the id that also
   * names its pinned Cache Storage bucket.
   *
   * SNOW-722: `basemapKey` was omitted from that shape above while the
   * only consumers were the eviction planner and the Manage downloads
   * sheet, and it read as though the key were normalised away — it never
   * was. It is now what map_layer_sync_status.js matches each basemap
   * row's `data-basemap-key` against to decide whether that basemap has
   * real downloaded coverage, so the omission is no longer harmless.
   * Null means "downloaded, basemap unknown" (a pre-SNOW-645 record, or a
   * reconciled orphan) — never a wrong basemap.
   *
   * @returns {Promise<Array<Object>>} Empty when nothing is recorded or
   *   the read fails — never rejects.
   */
  areas: () => basemapDownloadedAreas(),

  /**
   * The shared base layer's top-up plan for the ACTIVE basemap
   * (SNOW-856), including SNOW-863's re-banding of a bucket left by an
   * older band. SNOW-868: which band that is depends on the basemap —
   * see `baseLayerBand`.
   *
   * The download runner reaches this through its own deps bundle
   * (`PINNED_DOWNLOAD_DEPS.baseLayer`) rather than here — this is the
   * same function, published so the behaviour can be driven directly in
   * tests. Both go through one implementation, so a test cannot pass
   * against a plan the runner would never get.
   *
   * @returns {Promise<Object|null>} See `resolveBaseLayerPlan`.
   */
  baseLayerPlan: () => resolveBaseLayerPlan(),

  /**
   * Delete whole areas — bucket and record entry both.
   *
   * @param {string[]} areaIds
   * @returns {Promise<void>} Resolves whether or not every area went;
   *   it is best-effort per area, so callers that need to know verify by
   *   re-reading `areas()` rather than trusting this to report.
   */
  evict: (areaIds) => evictBasemapAreas(areaIds),

  /**
   * SNOW-635: rename a custom area. A no-op (resolving `false`) for a
   * region id — regions are never renameable.
   *
   * @param {string} areaId
   * @param {string} name
   * @returns {Promise<boolean>} Whether the write landed.
   */
  rename: (areaId, name) => renameCustomArea(areaId, name),

  /**
   * SNOW-645: the picker's translated label for a basemap key — see
   * `basemapLabel`'s own docstring above. Exposed here (rather than left
   * as a bare identifier) because this bridge is specifically for modules
   * OUTSIDE the map bundle's load-order contract, which map_downloads_manager.js
   * is: unlike map_region_download.js (inside the bundle, so it calls
   * `basemapLabel` bare), it cannot assume this script has already run.
   *
   * @param {string} key
   * @returns {string}
   */
  basemapLabel: (key) => basemapLabel(key),

  /**
   * SNOW-832: every picker basemap key in the picker's own order — see
   * `basemapOrder`'s own docstring. Exposed for the same load-order
   * reason `basemapLabel` is: the Manage downloads sheet is outside the
   * map bundle's parse-time contract.
   *
   * @returns {string[]}
   */
  basemapOrder: () => basemapOrder(),

  /**
   * SNOW-844: the picker's currently-checked basemap key, or null — see
   * `activeBasemapKey`. The Manage downloads sheet needs it to apply the
   * three-row resolution rule below to a row: only a row on the ACTIVE
   * basemap may have its dependency list derived from the live style.
   *
   * @returns {string | null}
   */
  activeBasemapKey: () => activeBasemapKey(),

  /**
   * SNOW-844: the live style's render dependencies — see
   * `activeBasemapRenderDependencyURLs`. Exposed for the same load-order
   * reason `basemapLabel` and `basemapOrder` are: the Manage downloads
   * sheet is outside the map bundle's parse-time contract, and it needs
   * this list to resolve a row whose record predates the field.
   *
   * @returns {string[]}
   */
  renderDependencyUrls: () => activeBasemapRenderDependencyURLs(MAP),

  /**
   * SNOW-844: the three-row resolution rule — see
   * `areaRenderDependencyURLs`. The sheet applies it per row, so it reads
   * it from here rather than restating it.
   *
   * @param {string[] | null | undefined} recordedDeps
   * @param {boolean} basemapIsActive
   * @returns {string[]}
   */
  areaRenderDependencyUrls: (recordedDeps, basemapIsActive) =>
    areaRenderDependencyURLs(recordedDeps, basemapIsActive),

  /**
   * SNOW-1478: the same rule over every map one row holds
   * (`areaAllRenderDependencyURLs`), so a row whose second map lacks a
   * document reads incomplete.
   *
   * @param {Object} row A Manage downloads row, or a stored record.
   * @returns {string[]}
   */
  areaAllRenderDependencyUrls: (row) => areaAllRenderDependencyURLs(row),
  // SNOW-1583 review: the same, split into the map's and the Swiss map's.
  areaRenderDependencyParts: (row) => areaRenderDependencyParts(row),

  /**
   * SNOW-1072: the terrain-class tiles one recorded area should hold —
   * see `areaTerrainClassTileUrls`. Empty unless the record carries
   * `terrain`.
   *
   * Unlike `areaRenderDependencyUrls` this takes the WHOLE record, because
   * a region and a custom area describe their ground with different fields
   * and the derivation has to read whichever is present. It is also not
   * subject to the three-row rule: the class tileset is one layer on one
   * host for every basemap, so a row whose basemap is not on screen can
   * still be judged.
   *
   * @param {Object|null} record
   * @returns {string[]}
   */
  areaTerrainClassTileUrls: (record) => areaTerrainClassTileUrls(record),

  /**
   * SNOW-1453: the elevation tiles one recorded area should hold — see
   * `areaElevationTileUrls`. Empty unless the record carries `terrain`
   * and the page has a 3D view; judged on every basemap, as the class
   * tiles are.
   *
   * @param {Object|null} record
   * @returns {string[]}
   */
  areaElevationTileUrls: (record) => areaElevationTileUrls(record),

  /**
   * SNOW-1072: whether this page can include terrain data at all, and so
   * whether a new download does (`terrainDataPreferred`).
   */
  terrainDataAvailable: () => terrainDataAvailable(),
  terrainDataPreferred: () => terrainDataPreferred(),

  /**
   * SNOW-1483: whether one recorded area should hold terrain data — see
   * `terrainExpected`. Read by the Downloads sheet for a row's dot and
   * its inventory's Terrain row alike.
   *
   * @param {Object|null} record
   * @returns {boolean}
   */
  terrainExpected: (record) => terrainExpected(record),

  // SNOW-844's `repair(areaId, urls)` stood here until SNOW-951. It was
  // the Manage downloads sheet's Repair control and nothing else, and
  // that control is gone — one "Sync now" replaced it, and `syncArea`
  // reaches the same short path through `repairPinnedDownload` directly,
  // with a url list it resolves itself. The private function stays; only
  // the public member, and a docstring describing a control that no
  // longer exists, went with the caller.

  /**
   * SNOW-932: refetch one area's CONTENT — the bulletins and weather
   * inside its boundary. See `refreshAreaContent` for the whole of it.
   *
   * A short, targeted refetch into a bucket that already exists, with no
   * tiles and none of the download path's machinery. It takes no url
   * list, unlike the tile half beside it in `syncArea`: the area's own
   * boundary is what says which bulletins those are, and only this module
   * can ask.
   *
   * @param {string} areaId
   * @returns {Promise<boolean>} Whether the content half landed in full.
   */
  refreshAreaContent: (areaId, onStage) => refreshAreaContent(areaId, onStage),

  /**
   * SNOW-951: make one area wholly current — both halves, in one call.
   *
   * The member every "sync now" control reaches, and the reason the two
   * above it stay: this composes them rather than replacing them, so the
   * repair path and the content path have one implementation each however
   * many surfaces offer them. See `syncArea` for the ordering, the
   * unconditional content refetch, and what the two fields mean.
   *
   * SNOW-1487: `onStage(step, {done, total})` hears each stage with its
   * counts, and `signal` stops the sync; `steps` lists what did not
   * finish.
   *
   * @param {string} areaId
   * @param {function(string, Object=): void} [onStage]
   * @param {AbortSignal|null} [signal]
   * @returns {Promise<{tiles: 'ok'|'failed'|'none', content: boolean, steps?: Object[]}>}
   */
  syncArea: (areaId, onStage, signal) => syncArea(areaId, onStage, signal),

  /**
   * Hugo, 12 Nov 2026: whether a Sync would add the Swiss map to this area
   * — see `syncAddsSwissMap`.
   *
   * @param {string} areaId
   * @returns {Promise<boolean>}
   */
  syncAddsSwissMap: (areaId) => syncAddsSwissMap(areaId),

  /**
   * SNOW-1487: what one area's bucket holds, measured by URL class, for
   * the Downloads sheet's inventory — see `measureAreaInventory`.
   *
   * @param {string} areaId
   * @param {Object|null} record
   * @returns {Promise<Object|null>}
   */
  measureAreaInventory: (areaId, record) => measureAreaInventory(areaId, record),

  /**
   * SNOW-1487: whether a stored area should gain the Swisstopo map — see
   * `swissMapMissing`.
   *
   * @param {Object|null} record
   * @returns {boolean}
   */
  swissMapMissing: (record) => swissMapMissing(record),

  /**
   * SNOW-1473: whether a stored Winter area past the border lacks the map
   * that draws there — see `beyondMapMissing`. Red until a Sync adds it.
   *
   * @param {Object|null} record
   * @returns {boolean}
   */
  beyondMapMissing: (record) => beyondMapMissing(record),

  /**
   * SNOW-1473: whether a stored area's part past the border is missing,
   * any url it stored is gone, or its overview is short
   * (`beyondPartWhole`, `beyondOverviewMissing`), over the union of the
   * pinned buckets — the sheet's red probe.
   *
   * @param {Object|null} record
   * @param {Set<string>} cached
   * @returns {boolean}
   */
  beyondMissing: (record, cached) => !beyondPartWhole(record, cached) || beyondOverviewMissing(record, cached),
  // SNOW-1473: what the overview past the border adds to a download's
  // price on this device — read by the surfaces' tests.
  beyondOverviewMb: () => beyondOverviewMb(),

  /**
   * SNOW-844: every URL held across every pinned bucket — see
   * `pinnedBasemapCacheURLs`. The sheet asks the same question the
   * roundels do ("is this area's whole render set on disk?"), and the
   * service worker answers a basemap request from ANY pinned bucket
   * (sw.js's `_pinnedBasemapMatch`), so the union is the honest set to
   * check against rather than one area's own bucket.
   *
   * @returns {Promise<Set<string>>}
   */
  pinnedCacheUrls: () => pinnedBasemapCacheURLs(),

  // SNOW-649: the two render-scheduling primitives below are exposed for
  // ONE reason — they were untestable. Both are pure higher-order
  // functions with no DOM or MapLibre dependency of their own, yet the
  // only coverage they had was a Playwright test watching a roundel
  // settle, because a module-scope `function` inside the map bundle
  // cannot be reached from tests/js. Neither is called from another
  // module; if that changes, the caller belongs in this file instead.
  //
  // Function declarations hoist, so referencing them from this block —
  // which evaluates well before their definitions further down — is safe.

  /**
   * Wrap an async, idempotent render so overlapping calls coalesce.
   *
   * @param {function(): Promise<void>} render
   * @returns {function(): Promise<void>}
   */
  coalesceRenders: (render) => coalesceRenders(render),

  /**
   * Build a "re-run `render` once MapLibre next goes idle" callback.
   *
   * @param {function(): void} render
   * @returns {function(): void}
   */
  makeStyleSettleRetry: (render) => makeStyleSettleRetry(render),
});

/**
 * Reveal one `_overlay_banner.html` confirm carrying `bodyText`, and
 * resolve once the user answers it (SNOW-871).
 *
 * The listener/cleanup body below was `confirmBasemapEviction`'s alone
 * until this ticket gave the download surface a SECOND question to ask
 * ("this replaces the copy you already have"). Both are the same
 * interaction against the same primitive — reveal, wait, resolve `true` on
 * the CTA and `false` on the overlay's own dismiss — and the only things
 * that differ are which three elements to drive and what to write into the
 * body. Copying it would have been the third place in this file where an
 * `overlay:dismissed` listener has to remember to remove itself.
 *
 * Degrades to `false` (treated as "cancelled") when the banner markup
 * isn't present — an older cached shell mid-rollout, say — because
 * silently proceeding without ever having asked is exactly the silence
 * both callers exist to remove; refusing the run is the safe direction.
 *
 * @param {{banner: string, body: string, cta: string}} ids The element ids
 *   of the include's wrapper, its `body_id` paragraph and its `cta_id`
 *   button. Passed rather than derived from the wrapper id: the partial
 *   takes all three independently, so deriving them here would encode a
 *   naming convention the template does not actually enforce.
 * @param {string} bodyText The specifics, as DATA — a region's own name, a
 *   basemap's translated picker label, a formatted size. Written with
 *   `textContent`, never assembled as HTML.
 * @returns {Promise<boolean>} `true` = proceed (every caller still has to
 *   do the destructive thing itself — this only asks), `false` = cancel.
 */
function confirmViaOverlayBanner(ids, bodyText) {
  return new Promise((resolve) => {
    const banner = document.getElementById(ids.banner);
    const body = document.getElementById(ids.body);
    const cta = document.getElementById(ids.cta);
    if (!banner || !cta) {
      resolve(false);
      return;
    }
    if (body) body.textContent = bodyText;
    let settled = false;
    const onConfirm = () => {
      if (settled) return;
      settled = true;
      cleanup();
      banner.classList.add('hidden');
      resolve(true);
    };
    const onDismiss = (e) => {
      if (settled || !(e.detail && e.detail.overlay === banner)) return;
      settled = true;
      cleanup();
      resolve(false);
    };
    const cleanup = () => {
      cta.removeEventListener('click', onConfirm);
      document.removeEventListener('overlay:dismissed', onDismiss);
    };
    cta.addEventListener('click', onConfirm);
    document.addEventListener('overlay:dismissed', onDismiss);
    banner.classList.remove('hidden');
  });
}

/**
 * SNOW-586: reveal the whole-area-eviction confirm banner naming
 * `evictAreas` and resolve once the user answers.
 *
 * @param {Array<{id: string, name?: string}>} evictAreas
 * @returns {Promise<boolean>} `true` = proceed (the caller still has to
 *   call `evictBasemapAreas` itself — this only asks), `false` = cancel.
 */
function confirmBasemapEviction(evictAreas) {
  // SNOW-635 review: `name` is populated for every non-orphaned area —
  // stored for a region, stored-or-defaulted-from-ordinal for a custom
  // area (see `basemapDownloadedAreas`'s own comment) — so this banner
  // never has to know how to build a default itself. The `|| a.id`
  // fallback exists only for the one case that still has no name at
  // all: an orphaned bucket (SNOW-612) with no record behind it, which
  // `planEviction` can legitimately pick (its missing `savedAt` sorts
  // it as the oldest thing on disk).
  const names = (evictAreas || []).map((a) => a.name || a.id).join(', ');
  return confirmViaOverlayBanner(
    {
      banner: 'map-download-evict-confirm',
      body: 'map-download-evict-confirm-body',
      cta: 'map-download-evict-confirm-cta',
    },
    names,
  );
}

/**
 * SNOW-871: ask before REPLACING the copy of an area this device already
 * holds under a different basemap.
 *
 * A region's pinned bucket is keyed on the region id alone, so downloading
 * the same region under a second basemap replaces the first — the tiles
 * the user already paid for go, and until this ticket they went silently,
 * before the new run had fetched anything. Every other destructive control
 * on this surface confirms first (the budget eviction above, the Manage
 * downloads sheet's Delete); this one did not, which is half of what
 * SNOW-871 exists to fix. The other half is the ORDER — see the region
 * control's `finish`, which now prunes the old copy only once the new one
 * has landed.
 *
 * Only ever raised when there is genuinely something to lose: the caller
 * establishes that the record names a different basemap AND that its tiles
 * are still on disk (`map_region_download.js`'s `beforeWarm`). A stale
 * record whose bucket has already been evicted replaces nothing, and must
 * not be dressed up as a loss.
 *
 * @param {{basemapKey: string, name: string, bytes: number}} previous What
 *   the replacement costs, from the existing record: the basemap it was
 *   downloaded under (a picker key, `''` when nothing on record names it),
 *   the area's own name, and its recorded size.
 * @returns {Promise<boolean>} `true` = go ahead and download, `false` =
 *   leave the existing copy alone and start nothing.
 */
function confirmBasemapReplace(previous) {
  // The picker's own server-translated label, so the banner names the
  // basemap exactly as the popover the user chose it from does. `''` for a
  // record whose basemap cannot be named (a pre-SNOW-645 record nothing
  // else on the device shares a template with) — which takes the unnamed
  // string rather than interpolating an empty name into the named one, the
  // same pairing the roundel's own label uses.
  const label = basemapLabel(previous.basemapKey || '');
  // Defensive, like map_custom_download.js's `_formatBytes`:
  // `pwaBasemapManageCore` is loaded on the map page, and treated as
  // optional here anyway.
  const manage = self.pwaBasemapManageCore;
  const size =
    manage && typeof manage.formatMegabytes === 'function'
      ? manage.formatMegabytes(previous.bytes || 0)
      : '0 MB';
  const body = label
    ? self.pwaStrings.interpolate(MAP_STRINGS['download-replace-body'], {
        basemap: label,
        region: previous.name,
        size: size,
      })
    : self.pwaStrings.interpolate(MAP_STRINGS['download-replace-body-unnamed'], {
        region: previous.name,
        size: size,
      });
  return confirmViaOverlayBanner(
    {
      banner: 'map-download-replace-confirm',
      body: 'map-download-replace-confirm-body',
      cta: 'map-download-replace-confirm-cta',
    },
    body,
  );
}

/**
 * Hugo, 12 Nov 2026: ask whether to Sync an area instead of replacing it.
 *
 * Raised by the region control in place of `confirmBasemapReplace` when
 * the copy already held is a Swiss region on another map, which a Sync
 * brings up to date by adding the Swiss map and keeping what is there
 * (`syncAddsSwissMap`). The replace confirm asked the same user about
 * basemaps; this asks about the area, by its name.
 *
 * @param {string} name The area's own name.
 * @returns {Promise<boolean>} `true` = run the Sync, `false` = do nothing.
 */
function confirmSyncInstead(name) {
  const title = document.getElementById('map-download-sync-instead-title');
  if (title) {
    title.textContent = self.pwaStrings.interpolate(MAP_STRINGS['download-sync-instead-title'], {
      region: name,
    });
  }
  return confirmViaOverlayBanner(
    {
      banner: 'map-download-sync-instead',
      body: 'map-download-sync-instead-body',
      cta: 'map-download-sync-instead-cta',
    },
    MAP_STRINGS['download-sync-instead-body'],
  );
}

/**
 * Hugo, 12 Nov 2026: whether a Sync of this Swiss region would add the
 * Swiss map, the one map `_basemapsToAdd` adds. True for a region in
 * Switzerland downloaded on another map before SNOW-1478. Only a region
 * placed in Switzerland answers yes, because the confirm it leads to says
 * "the Swiss map".
 *
 * @param {string} areaId
 * @returns {Promise<boolean>}
 */
async function syncAddsSwissMap(areaId) {
  const found = await _areaRecordById(areaId);
  if (!found || !found.regionId || regionGround(found.regionId).country !== 'CH') return false;
  return _basemapsToAdd(found).length > 0;
}

// SNOW-568: the basemap-download failure toasts in _map_embed.html. Only
// 'quota' and (SNOW-586) 'budget' have a remedy of their own (free space
// / frame a smaller area; refuse a run larger than the whole standing
// budget), and 'busy' is a refusal before any run starts.
//
// SNOW-1582: every other cause — an unreachable network, a worker that
// went silent or was never there (SNOW-605's 'no-worker' had its own toast
// until now), a server answering 4xx/5xx — shows one toast, "Download
// failed · View log", whose link opens that download's own log. The log
// says what the generic "Check your connection" toast could only guess.
const BASEMAP_DOWNLOAD_ERROR_TOAST_IDS = {
  quota: 'map-download-error-toast-quota',
  budget: 'map-download-error-toast-budget',
  // SNOW-1136 review: another pinned download is running — see
  // `pinnedDownloadBusy`.
  busy: 'map-download-error-toast-busy',
};
const BASEMAP_DOWNLOAD_ERROR_TOAST_FALLBACK_ID = 'map-download-failed-toast';
// SNOW-1137: a region run's own copy for the two refusals whose remedy
// above ("frame a smaller area") a region cannot take — its outline is the
// provider's. Keyed by reason; any other reason has no region variant.
const BASEMAP_DOWNLOAD_ERROR_TOAST_REGION_IDS = {
  quota: 'map-download-error-toast-quota-region',
  budget: 'map-download-error-toast-budget-region',
};

// SNOW-568: reveal the basemap-download failure toast matching ``reason``,
// and hide the other one.
//
// The copy lives in the templates (where {% trans %} can reach it), not
// here — hence two elements rather than one whose text this rewrites.
// Both download controls (per-region and custom-area) share them: the two
// runs are mutually exclusive in practice, and hiding the sibling means a
// second failure of a different kind replaces the first message rather
// than stacking a contradictory one beside it.
//
// Uses the same hidden/flex toggle idiom as the map's own
// revealOfflineToast — see its comment for why ``flex`` is added rather
// than baked into the partial's class list. Best-effort throughout: a
// missing element (an older cached shell that predates the partials) is a
// silent no-op, never a thrown error inside a download's finish handler.
//
// SNOW-1137: `kind` is the run's kind — 'region' picks the region
// variant of a quota/budget toast (BASEMAP_DOWNLOAD_ERROR_TOAST_REGION_IDS);
// anything else, including absent, keeps the custom-area copy.
//
// SNOW-1331: `failures` is what failed — `{url, status, why, detail}` from
// the warm run's reply, every one since SNOW-1582. It is written to the
// shown toast as `data-failures` (JSON) for the weekly offline suite's
// diagnostics, paths only and at most five; the run's log holds the whole
// list. Every toast without a sample to carry has the attribute removed,
// so an earlier run's URLs never survive onto a later failure.
//
// SNOW-1582: `areaId` is the run's area. The "Download failed" toast's
// View log link opens `/offline/#area-<areaId>`, that area's panel with
// its last download's log; without an id it opens `/offline/`.
//
// @param {string|null} reason
// @param {string} [kind]
// @param {Array<object>|null} [failures]
// @param {string} [areaId]
// @returns {void}
function revealBasemapDownloadError(reason, kind, failures, areaId) {
  try {
    const runCore = self.pwaDownloadRunLogCore;
    const sample =
      Array.isArray(failures) && failures.length > 0
        ? JSON.stringify(
            failures.slice(0, 5).map((failure) => ({
              ...failure,
              url: runCore
                ? runCore.pathOf(failure && failure.url)
                : String(failure && failure.url).split('?')[0],
            })),
          )
        : null;
    const regionId =
      kind === 'region' && reason ? BASEMAP_DOWNLOAD_ERROR_TOAST_REGION_IDS[reason] : null;
    const showId =
      regionId ||
      BASEMAP_DOWNLOAD_ERROR_TOAST_IDS[reason] ||
      BASEMAP_DOWNLOAD_ERROR_TOAST_FALLBACK_ID;
    const ids = [
      ...Object.values(BASEMAP_DOWNLOAD_ERROR_TOAST_IDS),
      ...Object.values(BASEMAP_DOWNLOAD_ERROR_TOAST_REGION_IDS),
      BASEMAP_DOWNLOAD_ERROR_TOAST_FALLBACK_ID,
    ];
    // The toasts dock at the foot of the viewport, which is exactly where
    // the framing overlay's CTA sheet sits — and a custom-area failure
    // leaves that overlay open, so the default position would cover the
    // Cancel/Download buttons the message is telling the user to use.
    // Measured rather than assumed: the sheet wraps to two rows on a
    // narrow viewport, and a hardcoded offset would be wrong there.
    const offset = _framingToastOffset();
    for (const id of ids) {
      const el = document.getElementById(id);
      if (!el) continue;
      const show = id === showId;
      el.classList.toggle('hidden', !show);
      el.classList.toggle('flex', show);
      if (show && sample) {
        el.setAttribute('data-failures', sample);
      } else {
        el.removeAttribute('data-failures');
      }
      // SNOW-1582: the View log link, pointed at this run's area.
      const link = el.querySelector('[data-toast-link]');
      if (link) {
        const base = (link.getAttribute('href') || '').split('#')[0];
        link.setAttribute('href', show && areaId ? `${base}#area-${encodeURIComponent(areaId)}` : base);
      }
      if (offset === null) {
        el.style.removeProperty('bottom');
      } else {
        el.style.bottom = `${offset}px`;
      }
    }
  } catch (_e) {
    // Non-fatal — the roundel's error state still carries the outcome.
  }
}

// SNOW-568: the `bottom` a download toast needs to clear the framing
// overlay's CTA sheet, or null when framing isn't open (leave the
// stylesheet's own docking alone).
//
// Derived from the sheet's distance to the viewport's bottom edge, NOT
// from its height: the toast is position:fixed against the viewport while
// the overlay is positioned inside #map, and the map does not run to the
// bottom of the window. Offsetting by the sheet's height alone left the
// toast overlapping it by exactly the gap below the map.
//
// @returns {number|null}
function _framingToastOffset() {
  const overlay = document.getElementById('map-frame-overlay');
  const cta = document.getElementById('map-frame-cta');
  if (!overlay || !cta || overlay.hasAttribute('hidden')) return null;
  const rect = cta.getBoundingClientRect();
  if (!rect.height) return null;
  return Math.round(window.innerHeight - rect.top) + 16;
}

// SNOW-568: hide both basemap-download failure toasts — called when a run
// starts, so a previous failure's message can't sit next to a download
// that is now succeeding.
//
// @returns {void}
function clearBasemapDownloadError() {
  try {
    const ids = [
      ...Object.values(BASEMAP_DOWNLOAD_ERROR_TOAST_IDS),
      ...Object.values(BASEMAP_DOWNLOAD_ERROR_TOAST_REGION_IDS),
      BASEMAP_DOWNLOAD_ERROR_TOAST_FALLBACK_ID,
    ];
    for (const id of ids) {
      const el = document.getElementById(id);
      if (!el) continue;
      el.classList.add('hidden');
      el.classList.remove('flex');
      // Drop the framing-aware offset with the toast itself, so a later
      // reveal with the overlay closed docks where the stylesheet says.
      el.style.removeProperty('bottom');
      // SNOW-1331: and the failed urls it carried, which describe the run
      // that just ended, not the one starting.
      el.removeAttribute('data-failures');
    }
  } catch (_e) {
    // Non-fatal — a stale toast is still dismissible by its own "×".
  }
}

// SNOW-568: pre-flight a download of ``mb`` megabytes against the origin's
// remaining storage quota.
//
// Resolves true when the download should go ahead, including every case
// where the answer is unknowable (no Storage API, an estimate() that
// rejects) — an unknown quota must not block a download that would have
// worked, and _warmCache's own QuotaExceededError handling is the backstop.
//
// @param {number} mb
// @returns {Promise<boolean>}
// SNOW-867: the device's own download ceiling, resolved once and reused.
//
// `navigator.storage.estimate()` is async and the callers are not: both
// framing surfaces recompute their selection once per animation frame, and
// awaiting a storage estimate inside that loop would be a promise per frame
// for a number that changes on the timescale of downloads, not frames. So
// it is resolved on the edges that can actually change it — a surface
// opening, a run settling, an area being deleted — and read synchronously
// in between.
//
// `null` until the first resolve, which the getter reports as the core's
// fallback constant rather than as "unlimited".
let _basemapDeviceCeilingMb = null;

/**
 * The last resolved device ceiling, in megabytes.
 *
 * @returns {number} The device's own ceiling, or
 *   `DOWNLOAD_CEILING_MB` before the first resolve (and on a device that
 *   will not report its quota).
 */
function basemapDeviceCeilingMb() {
  const core = self.pwaBasemapDownloadCore;
  if (_basemapDeviceCeilingMb !== null) return _basemapDeviceCeilingMb;
  return core ? core.DOWNLOAD_CEILING_MB : 200;
}

/**
 * Re-read the device's storage estimate and cache the ceiling it implies.
 *
 * Best-effort: a browser with no Storage API, or one that refuses to
 * answer, leaves the cached value alone and the getter keeps reporting the
 * fallback constant.
 *
 * @returns {Promise<number>} The resolved ceiling, for a caller that wants
 *   to act on it immediately rather than read it back.
 */
async function refreshBasemapDeviceCeiling() {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.deviceCeilingMb !== 'function') return basemapDeviceCeilingMb();
  if (!('storage' in navigator) || typeof navigator.storage.estimate !== 'function') {
    return basemapDeviceCeilingMb();
  }
  try {
    _basemapDeviceCeilingMb = core.deviceCeilingMb(await navigator.storage.estimate());
  } catch (_e) {
    // Leave the previous answer standing — a failed estimate is not
    // evidence that the device shrank.
  }
  return basemapDeviceCeilingMb();
}

async function basemapDownloadFitsQuota(mb) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.hasStorageHeadroom !== 'function') return true;
  if (!('storage' in navigator) || typeof navigator.storage.estimate !== 'function') {
    return true;
  }
  try {
    return core.hasStorageHeadroom(await navigator.storage.estimate(), mb);
  } catch (_e) {
    return true;
  }
}

// SNOW-569, reworked as a tile grid: ids for the on-map download progress
// grid. One source and two layers, created on demand and torn down when the run settles — there
// is never more than one download in flight (both controls refuse a click
// while their own state is 'busy', and they can't both be running because
// the custom-area control's framing overlay covers the region control).
const DOWNLOAD_PROGRESS_SOURCE_ID = 'download-progress';
const DOWNLOAD_PROGRESS_FILL_LAYER_ID = 'download-progress-fill';
const DOWNLOAD_PROGRESS_LINE_LAYER_ID = 'download-progress-line';

// Opacity a landed square sits at, and the peak of the completion pulse.
// The fill lands ABOVE the choropleth, so it has to stay translucent
// enough to read the region's danger colour through it while a download
// runs; the pulse then swells past that for one beat before fading out.
const DOWNLOAD_PROGRESS_OPACITY = 0.45;
const DOWNLOAD_PROGRESS_PULSE_OPACITY = 0.85;
const DOWNLOAD_PROGRESS_PULSE_RISE_MS = 180;
const DOWNLOAD_PROGRESS_PULSE_FADE_MS = 440;

// The empty grid — every square is drawn from the first frame, so the user
// sees the shape of what they asked for and then watches it fill.
//
// A square that hasn't landed is washed in at PENDING opacity rather than
// left fully transparent. The grid is drawn at the band's detail floor, so
// a large region is several thousand squares; at that density the outlines
// alone read as a mesh, and zoomed out far enough they stop resolving as
// squares at all. The wash keeps the download's extent legible as a block
// whatever the scale, with the landed squares reading against it.
const DOWNLOAD_PROGRESS_PENDING_OPACITY = 0.12;
const DOWNLOAD_PROGRESS_GRID_OPACITY = 0.5;
const DOWNLOAD_PROGRESS_GRID_WIDTH = 0.75;

// Gridlines fade out as the squares shrink on screen. A tile spans roughly
// the whole viewport-tile width when the map sits at its own zoom, halving
// with every level out — so a few levels below the grid's zoom the
// outlines are sub-pixel and turn into noise. These are offsets FROM the
// grid's zoom: invisible at gridZ + FADE_START, full strength by
// gridZ + FADE_END.
const DOWNLOAD_PROGRESS_GRID_FADE_START = -4;
const DOWNLOAD_PROGRESS_GRID_FADE_END = -2;

/**
 * The insertion point for an overlay that belongs above every region
 * layer but below the region labels: ``regions-label``, or undefined.
 *
 * Deliberately this one named layer rather than "the style's first
 * ``symbol`` layer". That generic rule reads whatever the BASEMAP happens
 * to provide, and a basemap's own labels sit below the region tiers — so
 * it could return an anchor UNDER ``regions-fill`` and push the overlay
 * below the very layers it is supposed to cover. It also varied with how
 * far the style had parsed when the overlay was built, which made the
 * ordering depend on timing.
 *
 * @returns {string | undefined} ``'regions-label'`` when it is installed,
 *   otherwise undefined — the caller then adds on top, which is the right
 *   answer for a style with no region labels to protect.
 */
function _aboveRegionsBeforeId() {
  try {
    return MAP.getLayer('regions-label') ? 'regions-label' : undefined;
  } catch (_e) {
    // Style mid-reload — the caller falls back to adding on top.
    return undefined;
  }
}

/**
 * A download's on-map progress grid: the tiles being fetched are drawn as
 * an empty grid of squares over the area, and each square fills in as its
 * own tiles land. The whole grid pulses once on success, then is removed.
 *
 * Why squares and not a rising fill (which this replaces): the squares
 * ARE the download. Each one is a real Web Mercator tile footprint at
 * ``plan.gridZ``, so what the user watches is the actual unit of work
 * completing, rather than a percentage re-expressed as a water level. It
 * also removes the old version's one dishonesty — a region's boundary
 * filling up, when what a run actually fetches is the tiles covering its
 * bounding box.
 *
 * Cells complete one at a time because ``tileGridPlan`` hands the service
 * worker its URLs grouped by cell (see that function). Fetch order is the
 * only thing making this legible; nothing here reorders anything.
 *
 * The grid is anchored to the ground, so it stays put as the map is
 * panned and zoomed under it — the squares are geometry, not screen-space
 * decoration. It draws above every region layer (see ``_ensure``): what is
 * filling up is the tile cache, not a region, and a tile is cached whole
 * whether or not a boundary happens to cross it.
 *
 * Ticks arrive in batches from the service worker (~8 a second for a fast
 * run, roughly per-tile for a slow one). A completed square is lit with
 * `setFeatureState` rather than by rewriting the source: at the band's
 * detail floor a large region is several thousand cells, and re-serialising
 * that collection on every batch would be megabytes of JSON a second.
 *
 * @param {{gridZ: number, cells: Array<{bbox: number[], total: number}>,
 *   cellOfURL: number[]} | null} plan The grid plan from
 *   ``pwaBasemapDownloadCore.tileGridPlan``.
 * @param {number} [urlOffset] How many non-tile URLs (the feed warm-up
 *   list) sit in front of the plan's tile URLs in the list handed to the
 *   worker, so reported indices can be mapped back onto ``cellOfURL``.
 * @returns {{update: function(number, number, number[]=): void, finish:
 *   function(boolean): Promise<void>}} ``update`` takes the worker's
 *   ``(done, total, settled)`` progress report; ``finish`` takes whether
 *   the run succeeded and resolves once the pulse (success only) has
 *   played and the layers are gone. Both are no-ops on a map or plan the
 *   grid can't be built for, so callers never have to branch.
 */
function createDownloadProgressGrid(plan, urlOffset) {
  const cells = plan && Array.isArray(plan.cells) ? plan.cells : null;
  // No map, or nothing to draw: hand back the same shape doing nothing, so
  // the download path itself stays branch-free.
  if (!MAP || !cells || !cells.length) {
    return { update: () => {}, finish: () => Promise.resolve() };
  }

  const offset = typeof urlOffset === 'number' ? urlOffset : 0;
  const cellOfURL = Array.isArray(plan.cellOfURL) ? plan.cellOfURL : [];
  // SNOW-645 (Hugo's explicit ask, overriding the plan's own non-goal): the
  // grid now fills in the ACTIVE basemap's identity colour rather than the
  // generic green, so it speaks the same visual language as the roundel it
  // completes into rather than seaming into a different colour the instant
  // the pulse fades and the roundel takes over.
  const colour = basemapIdentityColour(activeBasemapKey());
  const reducedMotion =
    typeof window.matchMedia === 'function' &&
    window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // One Feature per cell, built once and pushed to the source once. The
  // `id` is what lets a completed square be lit with `setFeatureState`
  // instead of re-serialising the whole collection — at the band's detail
  // floor a large region is several thousand cells, so a per-tick setData
  // would be megabytes of JSON several times a second.
  const features = cells.map((cell, index) => {
    const [west, south, east, north] = cell.bbox;
    return {
      type: 'Feature',
      id: index,
      properties: {},
      geometry: {
        type: 'Polygon',
        coordinates: [
          [
            [west, south],
            [east, south],
            [east, north],
            [west, north],
            [west, south],
          ],
        ],
      },
    };
  });
  // Tiles still outstanding per cell. A cell completes when its count
  // reaches zero — which is why a FAILED tile never decrements it (the
  // worker reports successes only): a square must not light up over
  // ground that isn't cached.
  const outstanding = cells.map((cell) => cell.total);
  // Which cells have completed. Kept alongside the feature states because
  // a mid-run basemap swap takes the source with it, and feature state
  // does not survive that — `_ensure` replays this set onto the rebuilt
  // source so the grid picks up where it left off rather than emptying.
  const doneCells = new Set();
  let frame = 0;
  let removed = false;

  /**
   * Add the source and layers if they aren't on the style, and return
   * the source. Called before every paint rather than once at the start
   * because a basemap swap mid-run replaces the whole style, taking every
   * custom source with it — this quietly rebuilds on the next tick
   * instead of throwing for the rest of the run.
   *
   * @returns {Object | null} The geojson source, or null while the style
   *   is in no state to take one.
   */
  function _ensure() {
    if (removed) return null;
    try {
      const existing = MAP.getSource(DOWNLOAD_PROGRESS_SOURCE_ID);
      if (existing) return existing;
      // Deliberately NOT gated on map.isStyleLoaded(). That reports
      // Style.loaded(), which additionally requires every SOURCE to have
      // loaded — so a basemap whose tiles are slow, or whose origin is
      // unreachable, holds it false indefinitely and would suppress the
      // grid for the whole run. addSource needs only a parsed style, and
      // the catch below already covers a style that can't take one.
      MAP.addSource(DOWNLOAD_PROGRESS_SOURCE_ID, {
        type: 'geojson',
        data: { type: 'FeatureCollection', features: features },
      });
      // Above every region layer, below the labels.
      //
      // It used to sit between the choropleth and the region outline, to
      // read as "this region filling up". That was the wrong model and it
      // showed: the grid is translucent, so the danger colour beneath it
      // tinted the part of each square inside the region's boundary and
      // left the part outside untinted — one square rendered as two
      // shades, which reads as the square being CUT along the boundary.
      // Nothing was ever clipped; the whole tile is fetched and the whole
      // tile is cached. What the user is watching is the tile cache
      // filling, and a cache does not stop at a region edge, so the grid
      // is drawn as its own overlay: uniform, whatever is underneath.
      //
      // Below ``regions-label`` rather than flat on top, so region names
      // stay readable through a run.
      const beforeId = _aboveRegionsBeforeId();
      // Every cell is in the fill layer from the start; only the ones
      // whose feature state says `done` are actually painted. Opacity
      // rather than a filter, because a filter is re-evaluated against
      // the source data (which never changes here) while feature state is
      // designed for exactly this — cheap per-feature updates on a source
      // that stays put.
      MAP.addLayer(
        {
          id: DOWNLOAD_PROGRESS_FILL_LAYER_ID,
          type: 'fill',
          source: DOWNLOAD_PROGRESS_SOURCE_ID,
          paint: {
            'fill-color': colour,
            'fill-opacity': [
              'case',
              ['boolean', ['feature-state', 'done'], false],
              DOWNLOAD_PROGRESS_OPACITY,
              DOWNLOAD_PROGRESS_PENDING_OPACITY,
            ],
          },
        },
        beforeId,
      );
      // Every cell's outline, landed or not — the empty grid the run
      // starts from, and the gridlines between the squares once they
      // begin filling.
      MAP.addLayer(
        {
          id: DOWNLOAD_PROGRESS_LINE_LAYER_ID,
          type: 'line',
          source: DOWNLOAD_PROGRESS_SOURCE_ID,
          layout: { 'line-join': 'round', 'line-cap': 'round' },
          paint: {
            'line-color': colour,
            'line-width': DOWNLOAD_PROGRESS_GRID_WIDTH,
            'line-opacity': [
              'interpolate',
              ['linear'],
              ['zoom'],
              plan.gridZ + DOWNLOAD_PROGRESS_GRID_FADE_START,
              0,
              plan.gridZ + DOWNLOAD_PROGRESS_GRID_FADE_END,
              DOWNLOAD_PROGRESS_GRID_OPACITY,
            ],
          },
        },
        beforeId,
      );
      // A freshly-built source has no feature state, so anything already
      // completed has to be replayed onto it — otherwise a basemap swap
      // mid-run would empty a half-filled grid.
      for (const index of doneCells) _light(index);
      return MAP.getSource(DOWNLOAD_PROGRESS_SOURCE_ID);
    } catch (_e) {
      // Style mid-reload. The next tick tries again.
      return null;
    }
  }

  /**
   * Set cell `index`'s feature state to done, so its square paints.
   *
   * @param {number} index Index into `cells`.
   * @returns {void}
   */
  function _light(index) {
    try {
      MAP.setFeatureState(
        { source: DOWNLOAD_PROGRESS_SOURCE_ID, id: index },
        { done: true },
      );
    } catch (_e) {
      // Source went away with a style reload. `_ensure` replays
      // `doneCells` onto its replacement.
    }
  }

  /**
   * Mark cell `index` complete, if it isn't already.
   *
   * @param {number} index Index into `cells`.
   * @returns {void}
   */
  function _complete(index) {
    if (index < 0 || index >= features.length) return;
    if (doneCells.has(index)) return;
    doneCells.add(index);
    _light(index);
  }

  /**
   * Take down the source and its layers. Idempotent, and safe against a
   * style that has already dropped them.
   *
   * @returns {void}
   */
  function _remove() {
    removed = true;
    if (frame) {
      cancelAnimationFrame(frame);
      frame = 0;
    }
    try {
      for (const id of [DOWNLOAD_PROGRESS_FILL_LAYER_ID, DOWNLOAD_PROGRESS_LINE_LAYER_ID]) {
        if (MAP.getLayer(id)) MAP.removeLayer(id);
      }
      if (MAP.getSource(DOWNLOAD_PROGRESS_SOURCE_ID)) {
        MAP.removeSource(DOWNLOAD_PROGRESS_SOURCE_ID);
      }
    } catch (_e) {
      // Already gone with the style. Nothing to do.
    }
  }

  /**
   * One swell and fade of the completed grid — the "this is finished"
   * beat before the roundel flips to its green done state.
   *
   * @returns {Promise<void>} Resolves when the pulse has played out.
   */
  function _pulse() {
    return new Promise((resolve) => {
      if (removed || !MAP.getLayer(DOWNLOAD_PROGRESS_FILL_LAYER_ID)) {
        resolve();
        return;
      }
      const total = DOWNLOAD_PROGRESS_PULSE_RISE_MS + DOWNLOAD_PROGRESS_PULSE_FADE_MS;
      const started = performance.now();
      const step = (now) => {
        const elapsed = now - started;
        // Rise from the working opacity to the pulse peak, then fade the
        // whole thing out — one beat, not a repeating throb.
        let opacity;
        if (elapsed < DOWNLOAD_PROGRESS_PULSE_RISE_MS) {
          const t = elapsed / DOWNLOAD_PROGRESS_PULSE_RISE_MS;
          opacity =
            DOWNLOAD_PROGRESS_OPACITY +
            (DOWNLOAD_PROGRESS_PULSE_OPACITY - DOWNLOAD_PROGRESS_OPACITY) * t;
        } else {
          const t = Math.min(
            1,
            (elapsed - DOWNLOAD_PROGRESS_PULSE_RISE_MS) / DOWNLOAD_PROGRESS_PULSE_FADE_MS,
          );
          opacity = DOWNLOAD_PROGRESS_PULSE_OPACITY * (1 - t);
        }
        try {
          // A flat opacity, replacing the feature-state expression — safe
          // only because `finish` completes every cell before pulsing, so
          // there is no longer a dark square for it to reveal.
          MAP.setPaintProperty(DOWNLOAD_PROGRESS_FILL_LAYER_ID, 'fill-opacity', opacity);
          // The gridlines fade with the fill rather than at their own
          // fainter level, so the whole grid leaves as one object.
          MAP.setPaintProperty(DOWNLOAD_PROGRESS_LINE_LAYER_ID, 'line-opacity', opacity);
        } catch (_e) {
          resolve();
          return;
        }
        if (elapsed >= total) {
          resolve();
          return;
        }
        frame = requestAnimationFrame(step);
      };
      frame = requestAnimationFrame(step);
    });
  }

  // Draw the empty grid straight away: the squares are up before the first
  // tile lands, so the user sees the extent of what they asked for and
  // then watches it fill.
  _ensure();

  return {
    /**
     * Take one progress report from the worker and light up any square it
     * completed.
     *
     * @param {number} done Tiles settled so far.
     * @param {number} total Tiles in the run.
     * @param {number[]} [settled] Indices into the posted URL list that
     *   succeeded since the last report. Absent when an older service
     *   worker is still serving the cached shell — the grid then falls
     *   back to filling cells in plan order at the reported percentage,
     *   which is the same information the pre-tile-grid fill had.
     * @returns {void}
     */
    update(done, total, settled) {
      if (removed) return;
      if (Array.isArray(settled)) {
        for (const urlIndex of settled) {
          // Feed URLs sit in front of the tiles and belong to no cell.
          const tileIndex = urlIndex - offset;
          if (tileIndex < 0 || tileIndex >= cellOfURL.length) continue;
          const cellIndex = cellOfURL[tileIndex];
          outstanding[cellIndex] -= 1;
          if (outstanding[cellIndex] <= 0) _complete(cellIndex);
        }
      } else if (total > 0) {
        // Proportional fallback: no per-tile detail to place, so fill in
        // plan order to the fraction reported.
        const target = Math.floor(cells.length * (done / total));
        for (let i = 0; i < target; i++) _complete(i);
      }
      // No repaint to schedule: `_complete` already lit each new square
      // through feature state, and MapLibre coalesces those onto its own
      // next frame.
    },

    /**
     * Settle the grid: a whole-grid pulse on success, an immediate
     * removal otherwise (a failed run must not leave a green area
     * behind, however briefly).
     *
     * @param {boolean} ok Whether the run succeeded.
     * @returns {Promise<void>}
     */
    async finish(ok) {
      if (removed) return;
      if (frame) {
        cancelAnimationFrame(frame);
        frame = 0;
      }
      if (!ok) {
        _remove();
        return;
      }
      // A success means every tile landed — pulse a complete grid, not a
      // 99% one. Cells can legitimately still be dark here: a tile that
      // succeeded in the worker's final batch is reported alongside the
      // done reply, and `finish` can win that race.
      for (let i = 0; i < features.length; i++) _complete(i);
      if (!reducedMotion) await _pulse();
      _remove();
    },
  };
}

// ---------------------------------------------------------------------------
// Shared pinned-download runner (SNOW-611)
// ---------------------------------------------------------------------------
//
// The ordered run itself lives in `static/js/basemap_download_runner.js`,
// so the sequence both download controls depend on can be tested against
// fakes rather than a live MapLibre instance
// (`tests/js/test_basemap_download_runner.js`). This is the thin delegator
// — the same shape `sw.js` uses for `basemap_cache_core.js`.
//
// The ordering that matters, and why it is encoded in one place rather
// than at the two call sites: `evictBasemapAreas` destroys ANOTHER area's
// pinned bucket and its meta:app record for good, so it has to be the LAST
// step before the run. Splitting the sequence across call sites is how the
// two copies drifted; SNOW-607 (D1) fixed the ordering in one of them.

// The helpers `run` needs, bound once. Every one of them reaches for the
// live map, Cache Storage, `navigator.storage` or the service worker,
// which is exactly why they are passed in rather than imported.
const PINNED_DOWNLOAD_DEPS = {
  clearError: () => clearBasemapDownloadError(),
  revealError: (reason) => revealBasemapDownloadError(reason),
  fitsQuota: (mb) => basemapDownloadFitsQuota(mb),
  core: () => self.pwaBasemapDownloadCore,
  tileSources: () => activeBasemapTileSources(MAP),
  basemapKey: () => activeBasemapKey(),
  planBudget: (areaId, mb) => planBasemapDownloadBudget(areaId, mb),
  confirmEviction: (areas) => confirmBasemapEviction(areas),
  evict: (areaIds) => evictBasemapAreas(areaIds),
  feedUrls: () => assembleBasemapDownloadFeedURLs(),
  // SNOW-1072: the terrain-class tiles over the area's ground — takes the
  // blob, because they cover the same ground and band as the area's own
  // tiles. Read by the runner only for a run carrying `terrain: true`.
  terrainClassUrls: (blob) => activeTerrainClassTileURLs(blob),
  // SNOW-1453: the elevation tiles over the same ground, and the template
  // a run that pinned them all stamps on its record.
  elevationUrls: (blob, basemapKey) => activeElevationTileURLs(blob, basemapKey),
  elevationTemplate: () => elevationTileTemplate(),
  // SNOW-924: the bulletins and weather inside the area's boundary, and
  // the four overlay feeds cached whole on the way past. Async, alone
  // among these — see `assembleAreaContentURLs`.
  //
  // SNOW-932: answers with `{urls, short}` rather than a bare list. The
  // runner accepts either, so this is not a breaking change for a shell
  // mid-rollout; what the pair buys is the shortfall the tally cannot see.
  //
  // SNOW-1379: with the run's terrain opt-in, which decides whether the
  // problem-terrain feed is part of the plan.
  contentUrls: (blob, run) => assembleAreaContentURLs(blob, !!(run && run.terrain)),
  // SNOW-844: the subset of `feedUrls` that is a RENDER dependency of the
  // active style, captured at run start alongside `tileSources` so the
  // record stores the list this run actually fetched rather than whatever
  // the picker happens to say by the time `finish` runs.
  renderDeps: () => activeBasemapRenderDependencyURLs(MAP),
  glyphPrefix: () => activeBasemapGlyphPrefix(MAP),
  progressGrid: (plan, offset) => createDownloadProgressGrid(plan, offset),
  warmCache: (urls, opts) =>
    typeof window.pwaWarmCache === 'function' ? window.pwaWarmCache(urls, opts) : null,
  // SNOW-748: the effective state, not the interface's. The runner uses this
  // to repaint the roundel after a declined eviction, and painting 'idle'
  // there would offer a retry the worker would refuse under a user-forced
  // offline mode. ``window.pwaConnectivity`` is pwa_offline.js's read of the
  // same value its ``snowdesk:connectivity-changed`` broadcast carries;
  // ``navigator.onLine`` is the fallback for a page where that module has not
  // run.
  isOnline: () =>
    window.pwaConnectivity ? window.pwaConnectivity.isOnline() : navigator.onLine !== false,
  // SNOW-856: the shared base layer, topped up AFTER the area this
  // run was actually for — see `topUpBaseLayer` in the runner for why
  // after, and why its failures never reach `finish`.
  baseLayer: () => resolveBaseLayerPlan(),
  finishBaseLayer: (result, plan) => recordBaseLayer(result, plan),
};

// SNOW-1136 review: see `runPinnedDownload` and `pinnedDownloadBusy`.
let pinnedRunActive = false;

/**
 * Run one pinned basemap download — see `basemap_download_runner.js` for
 * the sequence and the argument contract.
 *
 * A missing runner module fails the run rather than silently doing
 * nothing: from the user's side a click that quietly returns to idle is
 * indistinguishable from the download never having been offered, which is
 * the silence SNOW-568 exists to remove.
 *
 * SNOW-1137: `options.kind` ('region' from the per-region control) is
 * handed to the error toast, so a region run's quota/budget refusal reads
 * the region copy rather than "frame a smaller area". The runner itself
 * never sees it — only its `revealError` dependency is rebound.
 *
 * SNOW-1478: `options.basemapKeys` names the maps the run saves, primary
 * first (`downloadBasemapKeys`). When they are anything but the map on
 * screen, each is resolved (`resolveDownloadBasemap`) before the runner
 * starts, and the run's tile sources, render dependencies, glyph prefix
 * and basemap key are the primary one's, with the rest handed over as
 * `extraBasemaps`. A map whose documents cannot be read fails the run, as
 * an unsettled style does. Omitted, the run saves the map on screen.
 *
 * SNOW-1473: `options.beyond` (`downloadBeyond`) is set for a Winter
 * download past the Swiss border. The part past the border is resolved
 * (`resolveBeyondPart`) before the runner starts, on the run log's
 * `documents` stage, and handed over as `beyond`, with the extent its OSM
 * tiles are skipped inside, the ground's place for pricing, and the
 * overview past the border's plan (`resolveBeyondBaseLayerPlan`). A part
 * that cannot be resolved fails the run (`no-beyond`), as a map whose
 * documents cannot be read does.
 *
 * @param {Object} options
 * @returns {Promise<void>}
 */
async function runPinnedDownload(options) {
  // SNOW-612: whatever this run writes changes the bucket's size, so a
  // measurement taken before it is stale from here on. SNOW-1487 review:
  // and one taken while it runs, so the write is ended when it settles.
  const endWrite = _beginBucketWrite(options.areaId);
  // SNOW-1582: the run's own log, begun here and ended once `finish` has
  // settled — or by the runner itself, for a run that stopped before the
  // warm. `runKind` is what the log calls it: 'complete' for a Retry,
  // else the control's own kind.
  const runLog = self.pwaDownloadRunLog || null;
  const runKind = options.runKind || (options.kind === 'region' ? 'region' : 'custom');
  const ownsLog = !!runLog && runLog.begin(options.areaId, runKind, { name: options.name || '' });
  const endLog = (/** @type {string} */ outcome) => {
    if (!runLog) return;
    if (ownsLog) runLog.end(options.areaId, outcome);
    else runLog.leave(options.areaId);
  };
  const runner = self.pwaBasemapDownloadRunner;
  if (!runner) {
    endWrite();
    runLog?.exit(options.areaId, 'plan', 'no-runner');
    options.paint('error');
    revealBasemapDownloadError(null, options.kind, null, options.areaId);
    return;
  }
  // SNOW-1136 review: the one lock every pinned download takes. Held from
  // here until the run's `finish` settles; released at once when the runner
  // returns without ever starting the warm (a refused pre-flight, a
  // declined eviction), because then no `finish` will come.
  pinnedRunActive = true;
  let warmStarted = false;
  let plans = null;
  if (!_onlyActiveBasemap(options.basemapKeys)) {
    // The runner paints 'busy' itself, synchronously; reading documents
    // comes first here, so the roundel is told now.
    options.paint('busy', 0);
    runLog?.open(options.areaId, 'documents');
    plans = await Promise.all(options.basemapKeys.map((key) => resolveDownloadBasemap(key)));
    if (plans.some((plan) => !plan)) {
      pinnedRunActive = false;
      endWrite();
      // SNOW-1582: a map whose documents could not be read — each failed
      // request is already on the log (`_fetchBasemapDocument`).
      runLog?.exit(options.areaId, 'documents', 'no-basemap');
      options.paint('error');
      revealBasemapDownloadError(null, options.kind, null, options.areaId);
      return;
    }
    runLog?.stage(options.areaId, 'documents', {
      planned: plans.length,
      ok: plans.length,
    });
  }
  // SNOW-1473: the Winter map's part past the border, resolved first, as
  // the maps above are.
  let beyond = null;
  if (options.beyond) {
    options.paint('busy', 0);
    runLog?.open(options.areaId, 'documents');
    beyond = await resolveBeyondPart();
    if (!beyond) {
      pinnedRunActive = false;
      endWrite();
      runLog?.exit(options.areaId, 'documents', 'no-beyond');
      options.paint('error');
      revealBasemapDownloadError(null, options.kind, null, options.areaId);
      return;
    }
    runLog?.stage(options.areaId, 'documents', { planned: 1, ok: 1 });
  }
  const deps = {
    ...PINNED_DOWNLOAD_DEPS,
    // SNOW-1478: the maps this run saves, when not the one on screen.
    ...(plans
      ? {
          tileSources: () => plans[0].tileSources,
          basemapKey: () => plans[0].key,
          renderDeps: () => plans[0].renderDeps,
          glyphPrefix: () => plans[0].glyphPrefix,
          feedUrls: () => assembleBasemapDownloadFeedURLs(plans[0].renderDeps),
          extraBasemaps: () => plans.slice(1),
        }
      : {}),
    ...(beyond
      ? {
          beyond: () => beyond,
          beyondExtent: () => _swisstopoExtent(),
          beyondPlace: () => options.beyond.place || null,
          beyondBaseLayer: (/** @type {Object} */ stored) => resolveBeyondBaseLayerPlan(stored),
          beyondOverviewMb: () => beyondOverviewMb(),
        }
      : {}),
    // SNOW-1473: every run says what it knew of the part past the border,
    // so its record is never read as one saved before the part existed.
    // `flag` is the old map_beyond_switzerland gate, always on since
    // SNOW-1615; kept in the shape, which `beyondMapMissing` reads.
    beyondStamp: () => ({ flag: true, active: activeBasemapKey() || null }),
    warmCache: (urls, opts) => {
      warmStarted = true;
      return PINNED_DOWNLOAD_DEPS.warmCache(urls, opts);
    },
    // SNOW-1137: a run that names its kind gets that kind's refusal
    // toasts — a region cannot be framed smaller, so it is not told to.
    // SNOW-1582: and every toast is handed the area, for its View log link.
    revealError: (reason) => revealBasemapDownloadError(reason, options.kind, null, options.areaId),
  };
  const finish = options.finish;
  const run = {
    ...options,
    finish: async (...args) => {
      try {
        // SNOW-1473 review: the documents the part was planned from, over
        // the copies the warm fetched, before the record says complete.
        if (beyond && !(args[0] && args[0].cancelled)) await _pinBeyondDocuments(options.areaId, beyond);
        return await finish(...args);
      } finally {
        pinnedRunActive = false;
        endWrite();
        endLog(_runOutcome(args[0], args[2] && args[2].parts));
      }
    },
  };
  try {
    return await runner.run(deps, run);
  } finally {
    if (!warmStarted) {
      pinnedRunActive = false;
      endWrite();
      // The runner ends a run it refuses; one that threw is ended here.
      if (runLog && ownsLog && runLog.isActive(options.areaId)) {
        runLog.exit(options.areaId, 'plan', 'error');
      }
    }
  }
}

/**
 * SNOW-1582: what a run's log calls its result, with a cancel read first,
 * as each control reads it. SNOW-1583: a download's parts are judged by
 * `areaOutcome` — anything short of complete is a failed run, whose log
 * the row's View log opens — and a repair's, with no map to weigh, by
 * whether it landed whole (`fetchLanded`).
 *
 * @param {Object|null|undefined} result The worker's report.
 * @param {Object|null|undefined} parts The run counted part by part.
 * @param {boolean} [repair] Whether the run was a repair.
 * @returns {'ok'|'failed'|'cancelled'}
 */
function _runOutcome(result, parts, repair) {
  if (result && result.cancelled) return 'cancelled';
  const core = self.pwaBasemapDownloadCore;
  if (!core || !result) return 'failed';
  if (repair) return core.fetchLanded(parts) ? 'ok' : 'failed';
  return core.areaOutcome(parts) === 'complete' ? 'ok' : 'failed';
}

/**
 * Whether a pinned download is running anywhere on the page (SNOW-1136
 * review).
 *
 * Every download — the region roundel, a framed custom area, a drop zone,
 * "Download here" — draws one shared progress grid and plans against one
 * storage budget, so a second run started before the first settles
 * overwrites the first's grid and can overspend the budget. Each entry point
 * checks this before it starts, and says so with the `busy` toast.
 *
 * @returns {boolean}
 */
function pinnedDownloadBusy() {
  return pinnedRunActive;
}

/*
 * SNOW-1416: one content sync at a time.
 *
 * A user's Sync now claims the run as 'user'; the background
 * sync claims it as 'auto'. The background run never starts under a user
 * claim or a pinned download, and gives way between areas when a user
 * asks (`take`), so a press waits at most for the one area in flight.
 */
let contentRunOwner = '';
// The area the background run is on, for the Downloads sheet's row.
let contentRunArea = '';
let contentRunWanted = false;
/** @type {Array<function(): void>} */
let contentRunWaiters = [];

/**
 * Claim the content run, or answer false when it is held.
 *
 * @param {'user'|'auto'} owner
 * @returns {boolean}
 */
function claimContentRun(owner) {
  if (contentRunOwner) return false;
  contentRunOwner = owner;
  return true;
}

/**
 * Release the content run, if `owner` holds it, and wake anyone waiting.
 *
 * @param {'user'|'auto'} owner
 * @returns {void}
 */
function releaseContentRun(owner) {
  if (contentRunOwner !== owner) return;
  contentRunOwner = '';
  contentRunArea = '';
  const waiters = contentRunWaiters;
  contentRunWaiters = [];
  waiters.forEach((wake) => wake());
}

/**
 * Claim the content run for a user press, waiting for the background run
 * to finish its current area if it holds the run.
 *
 * @returns {Promise<boolean>} False only when another user run holds it.
 */
async function takeContentRun() {
  while (contentRunOwner === 'auto') {
    contentRunWanted = true;
    await new Promise((resolve) => contentRunWaiters.push(() => resolve(undefined)));
  }
  contentRunWanted = false;
  return claimContentRun('user');
}

/**
 * Whether this page may sync in the background now: online in the
 * effective sense (not latched, not Offline mode), and not asked to save
 * data.
 *
 * @returns {boolean}
 */
function backgroundSyncAllowed() {
  const connectivity = window.pwaConnectivity;
  const online = connectivity ? connectivity.isOnline() : navigator.onLine !== false;
  if (!online) return false;
  const connection = /** @type {any} */ (navigator).connection;
  return !(connection && connection.saveData);
}

const AUTOSYNC_ATTEMPTS_KEY = 'autosync.attempts';

/**
 * The background sync's attempt ledger: area id → the ISO instant of its
 * last attempt.
 *
 * @returns {Promise<Object<string, string>>}
 */
async function _readAutosyncAttempts() {
  try {
    const row = window.pwaDb ? await window.pwaDb.get('meta:app', AUTOSYNC_ATTEMPTS_KEY) : null;
    return row && row.value && typeof row.value === 'object' ? row.value : {};
  } catch (_e) {
    return {};
  }
}

/**
 * Record one attempt, before it runs, so a failing area waits out the
 * interval rather than retrying on every trigger.
 *
 * @param {string} areaId
 * @param {string} at
 * @returns {Promise<void>}
 */
async function _recordAutosyncAttempt(areaId, at) {
  try {
    if (!window.pwaDb) return;
    await window.pwaDb.readModifyWrite('meta:app', AUTOSYNC_ATTEMPTS_KEY, (row) => ({
      key: AUTOSYNC_ATTEMPTS_KEY,
      value: Object.assign({}, (row && row.value) || {}, { [areaId]: at }),
    }));
  } catch (_e) {
    // Best-effort: a lost ledger write costs one early retry.
  }
}

let backgroundSyncRunning = false;

/**
 * SNOW-1416: refresh, quietly, every downloaded area that is due
 * (`offline_autosync_core.js`'s `dueAreas`), one at a time.
 *
 * SNOW-1583: an amber or red area a retry can mend (`retryDue`) gets a
 * whole `syncArea` — the pinned-run delta path, tiles included — so it
 * fetches what it is missing by itself the next time the app is online,
 * on any connection (`backgroundSyncAllowed`; Save Data still holds it
 * back). A green area whose content is stale keeps SNOW-1416's content
 * refresh (`refreshAreaContent`), which fetches no tiles. The lock, the
 * hourly ledger and the triggers are unchanged. The queue is not drained.
 * Nothing is toasted; the Downloads sheet shows the row in flight, and a
 * red one its progress (`pwaDownloadsManager.progress`).
 *
 * @returns {Promise<string[]>} The areas it attempted.
 */
async function runBackgroundSync() {
  const autosync = self.pwaOfflineAutosyncCore;
  if (!autosync || backgroundSyncRunning) return [];
  if (!backgroundSyncAllowed() || pinnedRunActive || contentRunOwner) return [];
  backgroundSyncRunning = true;
  const attempted = [];
  try {
    const now = new Date();
    // SNOW-1583: each area's own stored record, whose `outcome` and
    // `retryable` the reconciled listing does not carry.
    const listed = (await basemapDownloadedAreas()).filter((area) => area && !area.orphaned);
    const areas = [];
    for (const area of listed) {
      const found = await _areaRecordById(area.id);
      areas.push({ id: area.id, record: found ? Object.assign({}, area, found.record) : area });
    }
    const byId = new Map(areas.map((area) => [area.id, area.record]));
    const due = autosync.dueAreas(areas, await _readAutosyncAttempts(), now);
    if (due.length === 0 || !claimContentRun('auto')) return [];
    try {
      for (const areaId of due) {
        if (contentRunWanted || pinnedRunActive || !backgroundSyncAllowed()) break;
        contentRunArea = areaId;
        window.pwaDownloadsManager?.refresh?.();
        await _recordAutosyncAttempt(areaId, new Date().toISOString());
        attempted.push(areaId);
        if (typeof autosync.retryDue === 'function' && autosync.retryDue(byId.get(areaId))) {
          try {
            // SNOW-1583 review: `auto`, so what failed for good is skipped.
            await syncArea(
              areaId,
              (name, counts) => window.pwaDownloadsManager?.progress?.(areaId, name, counts),
              null,
              { auto: true },
            );
          } finally {
            // SNOW-1583 review: the run has ended; its row's stage goes.
            window.pwaDownloadsManager?.progress?.(areaId, null);
          }
        } else {
          await refreshAreaContent(areaId, undefined, { auto: true });
        }
      }
    } finally {
      releaseContentRun('auto');
      window.pwaDownloadsManager?.refresh?.();
    }
  } catch (_e) {
    // Best-effort: the next trigger tries again.
  } finally {
    backgroundSyncRunning = false;
  }
  return attempted;
}

/**
 * Bind the background sync's triggers: now (the page has loaded), the
 * window coming back online, and the page becoming visible again.
 *
 * @returns {void}
 */
function bindBackgroundSync() {
  window.addEventListener('online', () => {
    runBackgroundSync();
  });
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') runBackgroundSync();
  });
  runBackgroundSync();
}

// After the page's own load, and a beat later still, so the map's boot
// fetches go first on a thin connection. Only where the page opts in
// (`_map_embed.html`'s `data-background-sync`), so a page or a test that
// boots this module for something else never syncs behind its back.
const BACKGROUND_SYNC_DELAY_MS = 3000;
if (document.getElementById('map')?.dataset.backgroundSync === 'on') {
  if (document.readyState === 'complete') {
    setTimeout(bindBackgroundSync, BACKGROUND_SYNC_DELAY_MS);
  } else {
    window.addEventListener('load', () => setTimeout(bindBackgroundSync, BACKGROUND_SYNC_DELAY_MS), {
      once: true,
    });
  }
}

/**
 * SNOW-932: the record one area id names, whichever half it lives in.
 *
 * Region records and custom-area records are two arrays under two keys,
 * joined only by the bucket id both mint. `refreshAreaContent` is the
 * first thing that has to reach either from an id alone — every other
 * writer already knows which kind it is holding — so the resolution is
 * one function rather than a branch inside it.
 *
 * @param {string} areaId The pinned bucket id.
 * @returns {Promise<{record: Object, regionId: string} | null>} `regionId`
 *   is `''` for a custom area, which is how the caller knows which array
 *   to write the outcome back to without re-deriving the kind. Null when
 *   nothing on this device carries that id — an orphaned bucket, or a row
 *   the account knows about and this device has never held.
 */
async function _areaRecordById(areaId) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !areaId) return null;
  try {
    if (core.isCustomAreaId(areaId)) {
      const areas = await _readCustomAreas();
      const record = areas.find((entry) => entry && entry.id === areaId);
      return record ? { record: record, regionId: '' } : null;
    }
    const row = await window.pwaDb?.get('meta:app', 'basemap.regions');
    const regions = Array.isArray(row && row.value) ? row.value : [];
    const record = regions.find(
      (entry) => entry && core.areaIdForRegion(entry.region_id) === areaId,
    );
    return record ? { record: record, regionId: record.region_id } : null;
  } catch (_e) {
    // Best-effort, like every other read of these two keys here — a
    // refresh that cannot find its record declines rather than throwing.
    return null;
  }
}

/**
 * SNOW-932: write one area's content outcome back onto its record.
 *
 * The custom-area twin of `map_region_download.js`'s `_stampRegionContent`,
 * widened to serve BOTH halves — this module is the only one that reaches
 * both arrays, and the Manage downloads sheet's Refresh acts on either
 * kind of row from one control.
 *
 * The write rule is the ticket's whole compatibility story and is stated
 * once here for both: success SETS `contentAt` and DELETES
 * `contentIncomplete`; failure sets `contentIncomplete` and leaves
 * `contentAt` alone, because it still records the last time this area's
 * content was fetched in full and a run that fell short did not change
 * that. `contentIncomplete` is never written `false` — absence is the only
 * representation of "nothing wrong", which is what lets every record
 * written before this ticket keep reading as fine.
 *
 * @param {string} areaId
 * @param {string} regionId `''` for a custom area — see `_areaRecordById`.
 * @param {boolean} complete Whether the content half landed in full.
 * @param {Object|null} [expectation] SNOW-1308: the reader's own things
 *   the sync expected, stamped on success.
 * @param {string} [contentAt] SNOW-1416: the `contentAt` to keep, for a
 *   run that refetched none of the area's held content; now by default.
 * @returns {Promise<void>} Best-effort: a failed stamp costs a stale
 *   reading on the sheet, not a download.
 */
async function _stampAreaContent(areaId, regionId, complete, expectation, contentAt) {
  // SNOW-1308: the one stamping rule, shared with the region roundel and
  // `/offline/` — and with it the reader's own things this sync expected
  // (`expectation`, from `assembleAreaContentURLs`), so the `/offline/`
  // panels can name them whichever surface synced the area.
  const core = self.pwaBasemapDownloadCore;
  await _rewriteAreaRecord(areaId, regionId, (entry) =>
    core.stampContentRecord(entry, complete, expectation || null, contentAt),
  );
}

/**
 * SNOW-1415: write what a sync learned about one area's map and content
 * onto its record (`verified`), so the connection panel can answer for
 * the area on a page that cannot read tiles.
 *
 * The stamp's shape and merge rule are `offline_journey_core.js`'s
 * (`verifiedFromSync`, `stampVerifiedRecord`), the same reader that turns
 * it back into stages. Best-effort, like the content stamp beside it.
 *
 * @param {string} areaId
 * @param {{tiles?: string, content?: boolean, steps?: Object[]}} result
 *   `syncArea`'s answer. SNOW-1487: its `steps` are stamped with it.
 * @returns {Promise<void>}
 */
async function _stampAreaVerified(areaId, result) {
  const journey = self.pwaOfflineJourneyCore;
  if (!journey || typeof journey.verifiedFromSync !== 'function') return;
  const principal = document.querySelector('meta[name="pwa-user-id"]')?.getAttribute('content') || '';
  const verified = journey.verifiedFromSync(result, new Date().toISOString(), principal);
  if (!verified) return;
  const found = await _areaRecordById(areaId);
  if (!found) return;
  await _rewriteAreaRecord(areaId, found.regionId, (entry) =>
    journey.stampVerifiedRecord(entry, verified),
  );
}

/**
 * What a completed pinned download learned about its area, as the
 * `verified` stamp its new record carries — the stamp `syncArea` writes
 * after a sync.
 *
 * A download that succeeded has just fetched the whole tile grid and the
 * area's content plan; it is the freshest reading the device can take.
 * Recording none left a new row grey ("Not checked yet") until the user
 * pressed Sync, which then found nothing to fetch and turned it green: a
 * press that changed the reading and no data.
 *
 * The map answer is the tile-grid reading a sync takes (`_areaTilesHeld`)
 * over the record about to be written, so the download claims no more
 * than the bucket holds. The content answer is the run's own content
 * outcome. Every
 * caller writes its record only for a run that succeeded, so this asks
 * nothing about the tiles' run result.
 *
 * @param {string} areaId
 * @param {Object} record The record the caller is about to write.
 * @param {{total?: number, ok?: number, short?: boolean}|null|undefined}
 *   content The runner's content half.
 * @returns {Promise<Object|null>} The stamp, or null when none can be
 *   read (no journey core on this page, or nothing learned).
 */
async function downloadVerified(areaId, record, content) {
  try {
    const journey = self.pwaOfflineJourneyCore;
    const core = self.pwaBasemapDownloadCore;
    if (!journey || typeof journey.verifiedFromSync !== 'function' || !core) return null;
    const tilesHeld = await _areaTilesHeld(areaId, record);
    // A run with no content half took no content reading, so it claims
    // none (no principal); an empty plan that was not short is a complete
    // answer, as `refreshAreaContent` reads one.
    const principal = content
      ? document.querySelector('meta[name="pwa-user-id"]')?.getAttribute('content') || ''
      : '';
    // SNOW-1583: the content half is whole when the plan was and every
    // url it named landed (or it named none).
    const complete = !!content && !content.short && (content.ok || 0) === (content.total || 0);
    // SNOW-1582: the run's `verify` stage — whether the bucket holds every
    // tile the record will claim.
    self.pwaDownloadRunLog?.stage(areaId, 'verify', {
      planned: 1,
      ok: tilesHeld === false ? 0 : 1,
      reason: tilesHeld === false ? 'tiles-missing' : tilesHeld === null ? 'unread' : null,
    });
    return journey.verifiedFromSync(
      { tiles: 'none', tilesHeld: tilesHeld, content: complete },
      new Date().toISOString(),
      principal,
    );
  } catch (_err) {
    return null;
  }
}

/**
 * SNOW-1583: lay one run over an area's stored record (`mergeRun` in
 * basemap_downloaded_areas.js): the parts it fetched take its counts, the
 * rest are kept, and `outcome` and `retryable` are recomputed. A failed
 * replacement (`options.replaced`) keeps the old record whole and sets
 * `lastRun`. Nothing is written for an area with no record.
 *
 * @param {string} areaId
 * @param {string} regionId `''` for a custom area — see `_areaRecordById`.
 * @param {{parts?: Object, retryable?: boolean, gone?: string[], goneReplaces?: boolean}} run
 * @param {{replaced?: boolean}} [options]
 * @returns {Promise<void>} Best-effort, like the other stamps.
 */
async function _stampAreaRun(areaId, regionId, run, options) {
  const areas = window.pwaBasemapAreas;
  if (!areas || typeof areas.mergeRun !== 'function' || !run) return;
  const at = new Date().toISOString();
  await _rewriteAreaRecord(areaId, regionId, (entry) =>
    areas.mergeRun(entry, run, Object.assign({ at: at }, options || {})),
  );
  notifyDownloadsChanged();
}

/**
 * SNOW-1583: a fetch's parts with what its content plan counted itself
 * (`assembleAreaContentURLs`'s `counts`: the overlay feeds, and a failed
 * planning request as one failure for each part it would have fed).
 *
 * @param {Object|null|undefined} parts
 * @param {{counts?: Object}|null|undefined} content
 * @returns {Object<string, {ok: number, failed: number}>}
 */
function _withPlanCounts(parts, content) {
  const out = {};
  const add = (source) => {
    Object.keys(source || {}).forEach((part) => {
      const entry = out[part] || { ok: 0, failed: 0 };
      entry.ok += Number(source[part] && source[part].ok) || 0;
      entry.failed += Number(source[part] && source[part].failed) || 0;
      out[part] = entry;
    });
  };
  add(parts);
  add(content && content.counts);
  return out;
}

/**
 * SNOW-1583 review: a content plan with the region, major-region and
 * sub-region feeds a download fetched as `boundaries` added at its end,
 * so a sync fetches them where the device lacks them (`_contentDeltaFor`)
 * before it may clear that part. The plan itself is not changed.
 *
 * @param {{urls: string[], entries?: Array<{url: string, part: string}>}} content
 * @returns {Object} The plan, with the feeds.
 */
function _withBoundaryFeeds(content) {
  let feeds = [];
  try {
    feeds = assembleBasemapDownloadFeedURLs([]).filter((entry) => entry.part === 'boundaries');
  } catch (_e) {
    return content;
  }
  const have = new Set(content.urls);
  const added = feeds.filter((entry) => !have.has(entry.url));
  if (added.length === 0) return content;
  return Object.assign({}, content, {
    urls: [...content.urls, ...added.map((entry) => entry.url)],
    entries: [...(content.entries || []), ...added],
  });
}

/**
 * SNOW-1583 review: two sets of part counts added together.
 *
 * @param {Object} a
 * @param {Object} b
 * @returns {Object<string, {ok: number, failed: number}>}
 */
function _sumParts(a, b) {
  return _withPlanCounts(a, { counts: b });
}

/**
 * SNOW-1583: whether a retry can mend what a content plan counted failed.
 *
 * @param {{kinds?: string[]}|null|undefined} content
 * @returns {boolean}
 */
function _planRetryable(content) {
  const core = self.pwaBasemapDownloadCore;
  const kinds = (content && content.kinds) || [];
  return !!core && typeof core.retryableFrom === 'function' && core.retryableFrom(kinds);
}

/**
 * Rewrite one area's record in its array, on one transaction.
 *
 * @param {string} areaId
 * @param {string} regionId `''` for a custom area — see `_areaRecordById`.
 * @param {function(Object): Object} stamp Synchronous: it runs inside a
 *   `readModifyWrite` mutator.
 * @returns {Promise<void>} Best-effort: a failed stamp costs a stale
 *   reading, not a download.
 */
async function _rewriteAreaRecord(areaId, regionId, stamp) {
  try {
    if (!window.pwaDb) return;
    // SNOW-959: one transaction per stamp, not a `get` and a later `put`.
    // Both of these rows are whole ARRAYS rewritten to change one entry,
    // and three functions across two simultaneously-open pages write them
    // — so the gap between a read and its write was a lost update. See
    // `readModifyWrite`'s docstring for the mechanism, and note the
    // constraint it imposes: `stamp` must stay synchronous.
    if (!regionId) {
      const key = window.pwaBasemapAreas.CUSTOM_AREAS_KEY;
      // One read before the transaction, and its RESULT is deliberately
      // thrown away. `_readCustomAreas` owns the lazy migration off the
      // legacy single-row `basemap.customArea` key, and that migration
      // cannot happen inside the transaction below — it writes one key and
      // deletes another. Calling it here keeps a pre-SNOW-635 device's
      // stamp working exactly as it did; the authoritative read is still
      // the one inside the transaction, so this adds no gap to close.
      await _readCustomAreas();
      await window.pwaDb.readModifyWrite('meta:app', key, (row) => {
        const existing = Array.isArray(row && row.value) ? row.value : [];
        if (!existing.some((entry) => entry && entry.id === areaId)) return undefined;
        return {
          key,
          value: existing.map((entry) =>
            entry && entry.id === areaId ? stamp(entry) : entry,
          ),
        };
      });
      return;
    }
    await window.pwaDb.readModifyWrite('meta:app', 'basemap.regions', (row) => {
      const existing = Array.isArray(row && row.value) ? row.value : [];
      if (!existing.some((entry) => entry && entry.region_id === regionId)) {
        return undefined;
      }
      return {
        key: 'basemap.regions',
        value: existing.map((entry) =>
          entry && entry.region_id === regionId ? stamp(entry) : entry,
        ),
      };
    });
  } catch (_e) {
    // Best-effort — see the docstring.
  }
}

/**
 * SNOW-932: refetch one area's CONTENT — the bulletins and weather inside
 * its boundary — and record what came of it.
 *
 * The Manage downloads sheet's Refresh control, and the remedy for the
 * `contentIncomplete` fact the same ticket makes durable. A region has a
 * roundel of its own that already does this (`map_region_download.js`'s
 * `handleRefresh`); a CUSTOM area has nothing — its framing overlay closes
 * and never comes back — so until this existed a custom area whose
 * bulletins fell short had no way out at all. The sheet serves both kinds
 * from one control rather than growing a second roundel, which was the
 * scope decision on the ticket.
 *
 * Goes through `repairPinnedDownload`, never `runPinnedDownload`, and that
 * is the user-visible promise rather than an implementation detail: NO
 * TILES ARE RE-FETCHED. A refresh costs kilobytes of HTML over the same
 * thin connection this whole feature exists for, where a re-download would
 * cost megabytes — and `run`'s eviction confirm can destroy ANOTHER area
 * to make room, which is an absurd price for a day-old bulletin.
 *
 * @param {string} areaId The pinned bucket id, from the sheet's row.
 * @param {function(string, {done: number, total: number}=): void} [onStage]
 * @param {{auto?: boolean}} [options] `auto` for the background sync,
 *   which leaves alone the urls a run found gone for good.
 * @returns {Promise<boolean>} Whether the content half landed in full —
 *   `repair`'s own contract, which the sheet reads to decide between a
 *   silent re-render and a toast. False for an area with no record, and
 *   for one whose plan was SHORT with nothing to fetch: neither refreshed
 *   anything, and claiming otherwise would leave the row amber with a
 *   control that reports success. True for a whole plan that resolves to
 *   no urls at all — see the empty-plan branch below for why that is a
 *   completion rather than a failure.
 */
async function refreshAreaContent(areaId, onStage, options) {
  // SNOW-1583 review: the background sync leaves alone what failed for
  // good (`_goneSkip`); the reader's own Refresh fetches everything.
  const skip = options && options.auto ? _goneSkip((await _areaRecordById(areaId))?.record) : null;
  const answer = await _refreshAreaContent(areaId, onStage, null, skip);
  // SNOW-1583: and the content's parts laid over the record, as a sync's.
  const found = Object.keys(answer.parts).length > 0 ? await _areaRecordById(areaId) : null;
  if (found) {
    await _stampAreaRun(areaId, found.regionId, {
      parts: answer.parts,
      retryable: answer.retryable,
      gone: answer.gone,
      tried: answer.tried,
    });
  }
  return answer.ok;
}

/**
 * SNOW-1583 review: the urls a background sync must not fetch — those an
 * earlier run found gone for good (403, 404, 410), as the record keeps
 * them (`gone`, absolute). Null when there are none.
 *
 * @param {Object|null|undefined} record
 * @returns {Set<string>|null}
 */
function _goneSkip(record) {
  const gone = record && Array.isArray(record.gone) ? record.gone : [];
  return gone.length > 0 ? new Set(gone.map(String)) : null;
}

/**
 * SNOW-1583 review: whether `skip` holds `url`, compared absolute.
 *
 * @param {Set<string>|null} skip
 * @param {string} url
 * @returns {boolean}
 */
function _skipped(skip, url) {
  if (!skip) return false;
  try {
    return skip.has(new URL(url, window.location.origin).href);
  } catch (_e) {
    return skip.has(url);
  }
}

/**
 * SNOW-1487: `refreshAreaContent`'s whole answer — whether the content
 * landed and, where it did not, why: the plan was short (`plan`), the
 * fetch fell short (`network`) or `signal` stopped it (`interrupted`).
 * `syncArea` keeps the reason as its content step. An area with no
 * record has no reason: there was nothing to fetch.
 *
 * @param {string} areaId
 * @param {function(string, {done: number, total: number}=): void} [onStage]
 * @param {AbortSignal|null} [signal]
 * @param {Set<string>|null} [skip] SNOW-1583 review: urls not to fetch,
 *   which count failed to their part, as a retry cannot mend them.
 * SNOW-1583: `parts` is the content counted part by part, the plan's own
 * counts included, and `retryable` whether a retry can mend what failed;
 * `gone` and `tried` what failed for good and what was fetched.
 *
 * @returns {Promise<{ok: boolean, reason: ''|'plan'|'network'|'interrupted',
 *   done: number, total: number, parts: Object, retryable: boolean,
 *   gone: string[], tried: string[]}>}
 */
async function _refreshAreaContent(areaId, onStage, signal, skip) {
  const tell = typeof onStage === 'function' ? onStage : () => {};
  /** @type {string[]} */
  let gone = [];
  /** @type {string[]} */
  let tried = [];
  /**
   * @param {boolean} ok
   * @param {''|'plan'|'network'|'interrupted'} [reason]
   * @param {number} [done]
   * @param {number} [total]
   */
  // SNOW-1583: and the content counted part by part — every part the plan
  // names, so one whose urls were all held already reads whole — with the
  // plan's own counts, for `syncArea` to lay over the record.
  let parts = {};
  let retryable = false;
  const answer = (ok, reason, done, total) => ({
    ok: ok,
    reason: ok ? '' : reason || '',
    done: done || 0,
    total: total || 0,
    parts: parts,
    retryable: retryable,
    gone: gone,
    tried: tried,
  });
  const found = await _areaRecordById(areaId);
  if (!found) return answer(false);
  tell('bulletins', { done: 0, total: 0 });

  // The pair, not a bare list: a plan assembled while a country was
  // unreachable is short however many of its urls land, and a refresh that
  // reported success on one would clear the very flag it was called to
  // clear. See `assembleAreaContentURLs`.
  const content = _withBoundaryFeeds(await assembleAreaContentURLs(found.record, !!found.record.terrain));
  const planParts = {};
  const partByUrl = new Map();
  (content.entries || []).forEach((entry) => {
    planParts[entry.part] = { ok: 0, failed: 0 };
    if (!partByUrl.has(entry.url)) partByUrl.set(entry.url, entry.part);
  });
  parts = _withPlanCounts(planParts, content);
  retryable = _planRetryable(content);
  // SNOW-1487 review: a stop while the plan was read stamps nothing, so
  // the area keeps the content answer it had. A plan read while the page
  // went out of sight may be short only because the request was cut off.
  const stopped = () => !!(signal && signal.aborted);
  if (stopped()) return answer(false, 'interrupted');
  if (content.urls.length === 0) {
    // SNOW-932 review: an empty plan is not automatically a failed one. A
    // plan assembled against the WHOLE country set that resolves to no
    // urls is a complete answer — the boundary contains no bulletin region
    // and no weather location — so an area flagged by an earlier SHORT
    // plan must be cleared by it. Returning false without stamping left
    // `contentIncomplete` set with no way to remove it: every subsequent
    // Refresh re-resolved the same empty list and re-reported the same
    // failure, so the row stayed amber permanently.
    //
    // `short` is what separates the two. A plan whose endpoint never
    // answered says nothing about what the boundary holds, so it reports
    // failure — and SNOW-953 makes it RECORD that failure rather than
    // merely return it. The two used to be the same thing in practice: a
    // plan short of one country still named the others, so the run below
    // reached `_stampAreaContent` and the flag survived the next repaint.
    // With the whole selection behind one endpoint, a short plan is an
    // EMPTY one, which lands here — and returning without stamping would
    // leave the roundel amber only until something repainted it, which is
    // exactly the message-not-a-state SNOW-932 closed.
    if (content.short) {
      await _stampAreaContent(areaId, found.regionId, false);
      return answer(false, 'plan');
    }
    await _stampAreaContent(areaId, found.regionId, true, content.items);
    return answer(true);
  }

  // SNOW-1416: only what changed — see `_contentDeltaFor`.
  const delta = await _contentDeltaFor(found.record, content);
  if (stopped()) return answer(false, 'interrupted');
  // SNOW-1583 review: and never what failed for good, on a background
  // sync. Each skipped url is still missing: it counts failed to its part.
  const skippedUrls = delta.urls.filter((url) => _skipped(skip || null, url));
  /** @type {Object<string, {ok: number, failed: number}>} */
  const skippedParts = {};
  skippedUrls.forEach((url) => {
    const part = partByUrl.get(url) || 'bulletin';
    skippedParts[part] = { ok: 0, failed: ((skippedParts[part] && skippedParts[part].failed) || 0) + 1 };
  });
  if (skippedUrls.length > 0) {
    delta.urls = delta.urls.filter((url) => !_skipped(skip || null, url));
    parts = _withPlanCounts(Object.assign({}, planParts, skippedParts), content);
  }
  if (delta.urls.length === 0 && skippedUrls.length > 0) {
    await _stampAreaContent(areaId, found.regionId, false, content.items, delta.keepsContentAt);
    return answer(false, 'network');
  }
  if (delta.urls.length === 0) {
    const autosync = self.pwaOfflineAutosyncCore;
    // A fresh, whole area: nothing to fetch, and its `contentAt` must not
    // move, or it would never come due again.
    const fresh = !!autosync && !autosync.isStale(found.record, new Date());
    if (fresh && !content.short) return answer(true);
    // A short plan is still recorded as one (SNOW-953), even when what it
    // did resolve was all held — keeping a fresh area's `contentAt`.
    await _stampAreaContent(
      areaId,
      found.regionId,
      !content.short,
      content.items,
      fresh ? delta.keepsContentAt : undefined,
    );
    return answer(!content.short, 'plan');
  }

  // SNOW-1415: the counts name the stage, because the plan lists its urls
  // in stage order (`stageFrom`) and the runner counts them. SNOW-1487:
  // and they are passed on, so the row can say how far it has got.
  const fetched = await _repairInto(
    areaId,
    delta.urls.map((url) => ({ url: url, part: partByUrl.get(url) || 'bulletin' })),
    {
      signal: signal,
      onProgress: (done, total) => tell(contentStageAt(delta.stageFrom, done), { done: done, total: total }),
    },
  );
  parts = _withPlanCounts(_sumParts(Object.assign({}, planParts, fetched.parts), skippedParts), content);
  retryable = retryable || fetched.retryable;
  gone = fetched.gone;
  tried = fetched.tried;
  const ok = fetched.ok && !content.short && skippedUrls.length === 0;
  // A stopped fetch is not a short one: nothing is stamped, so the area
  // keeps the content answer it had, and the next sync fetches the rest.
  if (fetched.cancelled) return answer(false, 'interrupted', fetched.done, fetched.total);
  // SNOW-1416: a fresh area that only gained what it lacked keeps its
  // `contentAt` — its held bulletins were not refetched, so the stamp
  // must not claim they were.
  await _stampAreaContent(areaId, found.regionId, ok, content.items, delta.keepsContentAt);
  return answer(ok, fetched.ok ? 'plan' : 'network', fetched.done, fetched.total);
}

/**
 * SNOW-951: which of one area's render dependencies are NOT on disk.
 *
 * The same question `map_downloads_manager.js`'s `markIncompleteRows` asks
 * of every row, asked here of one RECORD. The sheet asks it to decide what
 * a row says about itself; `syncArea` asks it to decide whether there is a
 * tile half to mend at all, and it has to compute the list fresh rather
 * than read the one the row was rendered with — a sheet left open while an
 * eviction ran elsewhere carries an answer from before it.
 *
 * The rule itself is not restated: `areaRenderDependencyURLs` owns the
 * three-row resolution (recorded list / live style / unknown), and an
 * UNKNOWN answer resolves to `[]`, which `missingRenderDependencies` reads
 * as "no claim" rather than as "complete". An area on a basemap that is
 * not loaded gets its content refetched and its tiles left alone, which is
 * everything this page can truthfully do for it — but SNOW-951 review:
 * that is not the same answer as "nothing was missing", and this returns
 * `null` for it so `syncArea` can say so. Reporting the two alike let a
 * press claim "Synced" for an area whose drawing dependencies had never
 * been looked at.
 *
 * SNOW-1072: the terrain-class tiles are appended for an area whose record
 * carries `terrain` — which is how a sync repairs an opted-in area missing
 * them: they come back in this list and `repairPinnedDownload` fetches
 * them into the area's own bucket. No base layer can reach this function:
 * `_areaRecordById` resolves only `basemap.regions` and
 * `basemap.customAreas`, and a base layer lives in neither.
 *
 * SNOW-1453 review: the elevation tiles are judged against `areaId`'s own
 * bucket (`missingFromAreaBucket`), so the repair fetches into it what it
 * lacks, however many overlapping areas hold them.
 *
 * @param {Object} record A `basemap.regions` or `basemap.customAreas` entry.
 * @param {string} areaId The area's pinned bucket.
 * @returns {Promise<string[]|null>} The URLs to fetch — empty when nothing
 *   is missing. `null` when the question could not be ASKED: no download
 *   core, Cache Storage that will not answer, or a dependency list neither
 *   recorded nor resolvable from the live style. A sync that cannot read
 *   the disk declines the tile half rather than refetching a list it has
 *   no evidence for, and says which of the two it is doing.
 */
async function _missingAreaRenderDependencies(record, areaId) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.missingRenderDependencies !== 'function') return null;
  let cached;
  try {
    cached = await pinnedBasemapCacheURLs();
  } catch (_e) {
    return null;
  }
  // SNOW-1478: over every map the area holds, not only its primary one.
  const recorded = areaAllRenderDependencyURLs(record);
  const terrain = areaTerrainClassTileUrls(record);
  // SNOW-1453: and the elevation tiles, derived on the same terms, which
  // is how a sync brings an area downloaded before them up to date. Judged
  // against the area's OWN bucket, not the union: they earn its stamp, and
  // an overlapping area's copy would vanish with that area.
  const elevation = areaElevationTileUrls(record);
  // The three-row rule's UNKNOWN branch, and the only one that reaches
  // here as an empty list: a record written before SNOW-844 stored its
  // deps, on a basemap that is not the loaded one. The terrain-class tiles
  // are derived from the record rather than the style, so an opted-in area
  // is still judgeable on them — the same distinction the sheet's own
  // `markIncompleteRows` draws.
  if (recorded.length === 0 && terrain.length === 0 && elevation.length === 0) return null;
  const missingElevation = await missingFromAreaBucket(areaId, elevation);
  if (missingElevation === null) return null;
  return [...core.missingRenderDependencies([...recorded, ...terrain], cached), ...missingElevation];
}

/**
 * SNOW-951 review: whether this device actually holds the area's bucket.
 *
 * A `basemap.regions` / `basemap.customAreas` entry is a RECORD, and a
 * record outliving its pinned Cache Storage bucket is a state the estate
 * supports on purpose — the account keeps what you chose, the device
 * keeps what it can (`onDevice` in `basemap_manage_core.js`). Everything
 * that offers a per-row action already reconciles the two: the Manage
 * downloads sheet gates its controls on `onDevice`, and `/offline/`'s row
 * gates on `areaState(...).status === 'ready'`.
 *
 * The network menu's list does not — it is built in `pwa_offline.js`,
 * which runs on every page and deliberately does not load the 140KB
 * download core it would need to name a bucket. So the reconciliation
 * happens HERE instead, at the one place that can see both halves, and it
 * covers every caller rather than one surface's list.
 *
 * It matters because the remedy does not fit the fault: `syncArea` mends
 * render dependencies and content, and neither is the area's tile grid.
 * Running it against a bucket-less record would write a handful of
 * documents into a fresh bucket, satisfy the render check — which never
 * inspected the tiles (see
 * docs/decisions/a-downloaded-area-is-verified-by-what-it-renders.md) —
 * and report an area as current that cannot draw a single tile. The
 * remedy for that record is a re-download, which the sheet already
 * offers.
 *
 * It reads Cache Storage HERE rather than delegating to
 * `window.pwaBasemapAreas.pinnedBucketAreaIds`, which answers the same
 * question from another module with its own availability guard. This walk
 * is the one `pinnedBasemapCacheURLs` above already makes, on the prefix
 * constant this module already holds, so the bucket check and the
 * dependency check two lines later read the same Cache Storage through
 * the same gate and cannot disagree about whether it answered.
 *
 * Refuses only on EVIDENCE. Cache Storage that is absent or will not
 * enumerate answers `true`, leaving the sync to proceed exactly as it did
 * before this check existed: the fault being guarded against is a record
 * whose bucket is demonstrably gone, and inferring it from a read that
 * failed would strand a working area on a transient error.
 *
 * @param {string} areaId The pinned bucket id.
 * @returns {Promise<boolean>}
 */
async function _areaBucketOnDevice(areaId) {
  if (!('caches' in window)) return true;
  try {
    const names = await caches.keys();
    if (!Array.isArray(names)) return true;
    return names.includes(BASEMAP_PINNED_CACHE_PREFIX + areaId);
  } catch (_e) {
    return true;
  }
}

/**
 * SNOW-1415 review: whether every basemap tile an area's ground implies is
 * in its pinned bucket — the reading /offline/'s map stage takes, through
 * the same `offline_journey_core.js` `tileReading`, over this bucket's
 * urls.
 *
 * Null where no reading can be taken: no core, no Cache Storage, a record
 * naming no template or ground, or a read that throws. A null never
 * becomes a No.
 *
 * @param {string} areaId The pinned bucket id.
 * @param {Object} record The area's stored record.
 * @returns {Promise<boolean|null>}
 */
async function _areaTilesHeld(areaId, record) {
  const journey = self.pwaOfflineJourneyCore;
  const core = self.pwaBasemapDownloadCore;
  if (!journey || typeof journey.tileReading !== 'function' || !core) return null;
  if (!('caches' in window) || !record) return null;
  try {
    const cache = await caches.open(BASEMAP_PINNED_CACHE_PREFIX + areaId);
    const keys = await cache.keys();
    return journey.tileReading(
      {
        template: record.template,
        // SNOW-1478: every map the area holds is judged.
        basemaps: record.basemaps,
        z: record.z,
        bbox: record.bbox,
        band: record.band,
        type: record.type,
        entries: keys.map((request) => request.url),
      },
      core,
    );
  } catch (_e) {
    return null;
  }
}

/**
 * SNOW-1478: the ground one stored area covers, as `downloadBasemapKeys`
 * takes it. A region names its country (its feature's `country`, else its
 * id's prefix: `CH-4115`); a framed area or drop zone its box.
 *
 * @param {{record: Object, regionId: (string|null)}} found
 * @returns {{country?: string, bbox?: number[]}}
 */
function _areaGround(found) {
  if (found.regionId) return regionGround(found.regionId);
  return { bbox: Array.isArray(found.record.bbox) ? found.record.bbox : null };
}

/**
 * SNOW-1478: the ground of one region, for `downloadBasemapKeys`.
 *
 * @param {string} regionId
 * @returns {{country: string|null}}
 */
function regionGround(regionId) {
  const features = typeof FEATURE_BY_REGION_ID === 'object' && FEATURE_BY_REGION_ID ? FEATURE_BY_REGION_ID : {};
  const feature = features[regionId];
  const country = feature && feature.properties && feature.properties.country;
  if (typeof country === 'string' && country) return { country: country };
  const prefix = /^([A-Za-z]{2})-/.exec(String(regionId || ''));
  return { country: prefix ? prefix[1] : null };
}

/**
 * SNOW-1478: the tile blob one stored area was downloaded over — a
 * region's own `z`, or a framed area's box and band rebuilt, as
 * `offline_journey_core.js`'s `areaBlob` rebuilds it.
 *
 * @param {Object} record
 * @returns {Object|null}
 */
function _recordBlob(record) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || !record) return null;
  if (record.z) return { z: record.z };
  const band = Array.isArray(record.band) ? record.band : null;
  if (!Array.isArray(record.bbox) || !band) return null;
  if (record.type === 'dropzone' && typeof core.circleBlobForBBox === 'function') {
    return core.circleBlobForBBox(record.bbox, band[0], band[1]);
  }
  return core.buildBlob(record.bbox, band[0], band[1]);
}

/**
 * SNOW-1487: one addition's answer — `_addMissingBasemaps` and
 * `_addMissingTerrain` both return it, and `syncArea` turns a failed one
 * into a step on the `verified` stamp.
 *
 * @typedef {Object} AdditionResult
 * @property {'ok'|'none'|'failed'|'unknown'} status `'none'` when there
 *   was nothing to add; `'unknown'` when the bucket could not be read.
 * @property {''|'network'|'interrupted'|'budget'|'quota'|'plan'} reason
 *   Why a failed addition failed, '' otherwise: the connection dropped
 *   (`network`), the run was stopped or the page hidden (`interrupted`),
 *   it would take the downloads over the reader's limit (`budget`), the
 *   phone has no room (`quota`), or the map's own documents could not be
 *   read (`plan`).
 * @property {number} done Files that landed.
 * @property {number} total Files the addition needed.
 * @property {number} neededMb What the addition would cost.
 * @property {number|null} freeMb What room there was, where it was read.
 */

/**
 * SNOW-1487: an addition's answer, with every field present.
 *
 * @param {'ok'|'none'|'failed'|'unknown'} status
 * @param {string} [reason]
 * @param {Object} [extra] Any of `done`, `total`, `neededMb`, `freeMb`.
 * @returns {AdditionResult}
 */
function _additionResult(status, reason, extra) {
  return /** @type {AdditionResult} */ (Object.assign(
    { status: status, reason: reason || '', done: 0, total: 0, neededMb: 0, freeMb: null },
    extra || {},
  ));
}

/**
 * SNOW-1487: whether an addition of `deltaMb` fits, before anything is
 * fetched. A sync never evicts another area to make room, so a delta that
 * would need an eviction is a failed addition (`budget`), as is one the
 * phone's storage cannot take (`quota`).
 *
 * @param {string} areaId
 * @param {Object} record The area's stored record.
 * @param {number} deltaMb
 * @param {number} total How many files the addition needs.
 * @returns {Promise<AdditionResult|null>} Null when it fits.
 */
async function _additionRefusal(areaId, record, deltaMb, total) {
  const mb = 1024 * 1024;
  const currentBytes = Number(record && record.bytes) || 0;
  const budget = await planBasemapDownloadBudget(areaId, currentBytes / mb + deltaMb);
  if (budget && (budget.impossible || budget.evict.length > 0)) {
    let standing = 0;
    for (const [id, area] of budget.areasById || new Map()) {
      if (id !== areaId) standing += Number(area && area.bytes) || 0;
    }
    const budgetBytes = await basemapDownloadBudgetBytes();
    const freeMb = Math.max(0, Math.floor((budgetBytes - standing - currentBytes) / mb));
    return _additionResult('failed', 'budget', { total: total, neededMb: deltaMb, freeMb: freeMb });
  }
  if (!(await basemapDownloadFitsQuota(deltaMb))) {
    return _additionResult('failed', 'quota', {
      total: total,
      neededMb: deltaMb,
      freeMb: await _storageFreeMb(),
    });
  }
  return null;
}

/**
 * SNOW-1487: how much room the phone's storage has left, in MB, or null
 * where the browser will not say.
 *
 * @returns {Promise<number|null>}
 */
async function _storageFreeMb() {
  try {
    if (!('storage' in navigator) || typeof navigator.storage.estimate !== 'function') return null;
    const estimate = await navigator.storage.estimate();
    const quota = Number(estimate && estimate.quota);
    const usage = Number(estimate && estimate.usage);
    if (!Number.isFinite(quota) || !Number.isFinite(usage)) return null;
    return Math.max(0, Math.floor((quota - usage) / (1024 * 1024)));
  } catch (_e) {
    return null;
  }
}

/**
 * SNOW-1487: fetch `urls` into an area's own bucket through the repair
 * path, telling `onProgress` the counts as they land, and stopping when
 * `signal` aborts.
 *
 * Every fetch a sync makes goes through here: the Swisstopo map, the
 * terrain tiles, the render-dependency repair and the content. A stop is
 * the worker's own cancel (`pwaWarmCacheCancel`, `cancelWarmCache` in
 * sw_register.js), whose run settles with `cancelled: true`, so what
 * landed before the stop stays in the bucket and a later sync fetches
 * only the rest (`missingFromAreaBucket`). A signal already aborted
 * fetches nothing.
 *
 * SNOW-1583: `urls` may be `{url, part}` pairs, and `options.part` names
 * the part bare urls count to; the answer carries the fetch's `parts` and
 * whether a retry could mend what failed (`retryable`).
 *
 * SNOW-1473: `options.fallbacks` and `options.storeEmpty` go to the worker
 * as a run passes them, and the answer's `fellBack` lists the urls it
 * answered from their second source.
 *
 * @param {string} areaId
 * @param {Array<string|{url: string, part: string}>} urls
 * @param {{signal?: AbortSignal|null, onProgress?: function(number, number): void,
 *   part?: string, fallbacks?: Object<string, string>, storeEmpty?: string[]}} [options]
 * @returns {Promise<{ok: boolean, cancelled: boolean, done: number, total: number, bytes: number,
 *   parts: Object, retryable: boolean, gone: string[], tried: string[], fellBack: string[]}>}
 */
function _repairInto(areaId, urls, options) {
  const opts = options || {};
  const signal = opts.signal || null;
  const report = typeof opts.onProgress === 'function' ? opts.onProgress : () => {};
  const total = urls.length;
  if (signal && signal.aborted) {
    return Promise.resolve({
      ok: false,
      cancelled: true,
      done: 0,
      total: total,
      bytes: 0,
      parts: {},
      retryable: true,
      gone: [],
      tried: [],
      fellBack: [],
    });
  }
  return new Promise((resolve) => {
    let done = 0;
    // The worker runs one warm at a time, queued (`_warmCacheChain` in
    // sw_register.js), and its cancel stops whichever run holds the slot.
    // Counts reach `paint` only from this run's own replies, so until one
    // has, the slot may be another run's (a download, the offline report's
    // shell warm): a stop then waits for this run's first reply.
    let running = false;
    let stopWanted = false;
    const cancel = () => {
      stopWanted = false;
      window.pwaWarmCacheCancel?.();
    };
    const onAbort = () => {
      if (running) cancel();
      else stopWanted = true;
    };
    if (signal) signal.addEventListener('abort', onAbort);
    report(0, total);
    repairPinnedDownload({
      areaId: areaId,
      urls: urls,
      part: opts.part || 'map',
      ...(opts.fallbacks ? { fallbacks: opts.fallbacks } : {}),
      ...(opts.storeEmpty ? { storeEmpty: opts.storeEmpty } : {}),
      // Nothing to paint on a roundel: the caller is told the counts.
      paint: (_state, _pct, _bytes, counts) => {
        if (!counts || !Number.isFinite(counts.done)) return;
        running = true;
        done = counts.done;
        const of = Number.isFinite(counts.total) ? counts.total : total;
        report(counts.done, of);
        if (stopWanted && counts.done < of) cancel();
      },
      finish: async (result, extras) => {
        if (signal) signal.removeEventListener('abort', onAbort);
        const runCore = extras && extras.core;
        const answer = result || {};
        // The run's own answer, not the signal: a stop that lands after
        // the last fetch settled leaves a finished fetch finished, and
        // only keeps the next stage from starting.
        // SNOW-1583: whole when every url landed (`fetchLanded`), and
        // with the run's parts and failures, which a sync counts.
        resolve({
          ok: !!(result && !result.cancelled && runCore && runCore.fetchLanded(extras.parts)),
          parts: (extras && extras.parts) || {},
          retryable: !!(extras && extras.retryable),
          // SNOW-1583 review: what failed for good, and what was tried.
          gone: (extras && Array.isArray(extras.gone) && extras.gone) || [],
          tried: urls.map((entry) => (typeof entry === 'string' ? entry : entry.url)),
          fellBack: (extras && Array.isArray(extras.fellBack) && extras.fellBack) || [],
          cancelled: !!answer.cancelled,
          done: Number.isFinite(answer.ok) ? Number(answer.ok) : done,
          total: total,
          bytes: Number(answer.bytes) || 0,
        });
      },
    });
  });
}

/**
 * SNOW-1487: a failed addition's answer from its fetch, and the bytes
 * that did land counted on the record, since they stay in the bucket.
 *
 * @param {string} areaId
 * @param {string} regionId
 * @param {{cancelled: boolean, done: number, total: number, bytes: number}} outcome
 * @param {number} deltaMb
 * @returns {Promise<AdditionResult>}
 */
async function _failedAddition(areaId, regionId, outcome, deltaMb) {
  if (outcome.bytes > 0) {
    await _rewriteAreaRecord(areaId, regionId, (entry) => ({
      ...entry,
      bytes: (Number(entry.bytes) || 0) + outcome.bytes,
    }));
  }
  return _additionResult('failed', outcome.cancelled ? 'interrupted' : 'network', {
    done: outcome.done,
    total: outcome.total,
    neededMb: deltaMb,
  });
}

/**
 * SNOW-1478: add the Swisstopo map to an area downloaded on another map
 * before Swiss downloads saved it — the half of Sync that makes an old
 * Swiss area draw offline whichever map is on screen.
 *
 * Fetches only what the bucket lacks (`missingFromAreaBucket`): Swisstopo
 * and the map already held share no tiles, but a reader who browsed the
 * area on Swisstopo may hold some. The delta is checked against the
 * budget first, and a sync never evicts another area to make room: a
 * delta that does not fit is a failed addition, mended by freeing space.
 * On success the record gains the entry, first, and its top-level
 * `basemapKey`, `template` and `deps` move to it; the map it already held
 * stays as a second entry. The glyph prefix is kept: it is the handle on
 * entries the original run promoted, and every glyph this one needs is
 * fetched by URL.
 *
 * SNOW-1487: a failed addition leaves the map the area already held as it
 * was, and says why (`AdditionResult`). What landed before a failure
 * stays in the bucket and on the record's bytes, so a retry fetches only
 * the rest.
 *
 * @param {string} areaId
 * @param {{record: Object, regionId: (string|null)}} found
 * @param {{signal?: AbortSignal|null, onProgress?: function(number, number): void}} [options]
 * @returns {Promise<AdditionResult>} `'none'` when the area already holds
 *   every map its ground needs, or needs none it lacks.
 */
async function _addMissingBasemaps(areaId, found, options) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.recordBasemaps !== 'function') return _additionResult('none');
  const toAdd = _basemapsToAdd(found);
  if (toAdd.length === 0) return _additionResult('none');
  const blob = _recordBlob(found.record);
  if (!blob) return _additionResult('unknown');
  const plans = await Promise.all(toAdd.map((key) => resolveDownloadBasemap(key)));
  if (plans.some((plan) => !plan)) return _additionResult('failed', 'plan');
  const urls = [];
  for (const plan of plans) {
    urls.push(...plan.renderDeps, ...core.rangesToTileURLs(plan.tileSources, blob));
  }
  const missing = await missingFromAreaBucket(areaId, urls);
  if (missing === null) return _additionResult('unknown');
  let addedBytes = 0;
  if (missing.length > 0) {
    const perTile = plans.reduce((most, plan) => Math.max(most, core.bytesPerTileForBasemap(plan.key)), 0);
    const deltaMb = Math.ceil((missing.length * perTile) / (1024 * 1024));
    const refused = await _additionRefusal(areaId, found.record, deltaMb, missing.length);
    if (refused) return refused;
    const outcome = await _repairInto(areaId, missing, options);
    if (!outcome.ok) return _failedAddition(areaId, found.regionId || '', outcome, deltaMb);
    addedBytes = outcome.bytes;
  }
  await _rewriteAreaRecord(areaId, found.regionId, (entry) => {
    const kept = core.recordBasemaps(entry).filter((existing) => toAdd.indexOf(existing.key) < 0);
    // SNOW-1473: stamped with the map the area was saved on, so a Swiss
    // map added to an old OpenFreeMap download never reads as missing the
    // part past the border (`beyondMapMissing`).
    const stamp = { flag: true, active: kept.length ? kept[0].key || null : null };
    const added = plans.map((plan) => ({
      key: plan.key,
      template: plan.tileSources,
      deps: plan.renderDeps,
      beyondChecked: stamp,
    }));
    const list = [...added, ...kept];
    return {
      ...entry,
      basemaps: list,
      basemapKey: list[0].key,
      template: list[0].template,
      deps: list[0].deps,
      bytes: (Number(entry.bytes) || 0) + addedBytes,
    };
  });
  notifyDownloadsChanged();
  return _additionResult('ok', '', { done: missing.length, total: missing.length });
}

/**
 * SNOW-1473: bring a Winter area's part past the border up to what a
 * download saves today — the half of Sync that makes an area past the
 * border draw offline as it does online.
 *
 *   - An area saved before the ticket (`beyondMapMissing`) gains the part:
 *     it is resolved as a download resolves it, and its urls the bucket
 *     lacks are fetched.
 *   - An area holding one is mended from what it stored. Where today's OSM
 *     template differs from the stored one (OpenFreeMap's build id
 *     rotates), the OSM tiles are planned under today's, and the stored
 *     template moves to it only once they landed. Every other url the
 *     part implies (`beyondExpectedUrls`) that the bucket lacks is fetched
 *     again, ours first for a relief tile; `fallbackCells` gains the cells
 *     that fell back and loses those ours now answered.
 *
 * On the terms of `_addMissingBasemaps`: the delta is checked against the
 * budget and the quota first and a sync never evicts; on success the
 * Winter entry is rewritten with the part, and a failure says why and
 * keeps the bytes that landed. Counted to the map: below z10 or not, past
 * the border it is the map.
 *
 * @param {string} areaId
 * @param {{record: Object, regionId: (string|null)}} found
 * @param {{signal?: AbortSignal|null, onProgress?: function(number, number): void}} [options]
 * @returns {Promise<AdditionResult>} `'none'` for an area with no Winter
 *   map past the border, or one with nothing missing.
 */
async function _addBeyondPart(areaId, found, options) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.beyondAreaUrls !== 'function') return _additionResult('none');
  const record = found.record;
  const winter = _winterEntry(record);
  if (!winter) return _additionResult('none');
  const legacy = !winter.beyond;
  if (legacy && !beyondMapMissing(record)) return _additionResult('none');
  const blob = _recordBlob(record);
  const extent = _swisstopoExtent();
  if (!blob || !extent) return _additionResult('unknown');
  const today = await resolveBeyondPart();
  // A stored part is mended from what it stored; only a legacy area needs
  // today's documents to have any part at all.
  if (!today && legacy) return _additionResult('failed', 'plan');
  const stored = legacy ? /** @type {Object} */ (today) : winter.beyond;
  const rotated = !legacy && !!today && today.osm.template !== stored.osm.template;
  const candidate = rotated ? { ...stored, osm: /** @type {Object} */ (today).osm } : stored;
  const planned = core.beyondAreaUrls(candidate, blob, extent, core.BEYOND_GATE);
  const fellBefore = new Set(
    stored.relief && Array.isArray(stored.relief.fallbackCells) ? stored.relief.fallbackCells : [],
  );
  // What the bucket should hold: each relief cell under the source that
  // answered it, everything else as planned.
  const reliefHeldAs = new Map(
    planned.relief.map((entry) => [fellBefore.has(entry.cell) ? entry.fallback : entry.url, entry]),
  );
  const wanted = [...planned.deps, ...planned.osm, ...reliefHeldAs.keys(), ...planned.contours];
  const missing = await missingFromAreaBucket(areaId, [...new Set(wanted)]);
  if (missing === null) return _additionResult('unknown');
  /** @type {Object<string, string>} */
  const fallbacks = {};
  const fetchRelief = new Map();
  const urls = [];
  for (const url of missing) {
    const relief = reliefHeldAs.get(url);
    // A relief cell is fetched ours first, whichever source it was held under.
    const fetchUrl = relief ? relief.url : url;
    if (relief) {
      fallbacks[relief.url] = relief.fallback;
      fetchRelief.set(relief.url, relief);
    }
    if (urls.indexOf(fetchUrl) < 0) urls.push(fetchUrl);
  }
  let addedBytes = 0;
  let fellBack = [];
  if (urls.length > 0) {
    // Each url at its own figure: an OSM tile at OpenFreeMap's, every
    // elevation tile (relief and contour) at the elevation tiles'. The two
    // OSM documents fall to the second, which overstates them: on the
    // budget's safe side.
    const osm = new Set(planned.osm);
    const bytes = urls.reduce(
      (sum, url) =>
        sum + (osm.has(url) ? core.BEYOND_OSM_BYTES_PER_TILE : core.ELEVATION_BYTES_PER_TILE),
      0,
    );
    const deltaMb = Math.ceil(bytes / (1024 * 1024));
    const refused = await _additionRefusal(areaId, record, deltaMb, urls.length);
    if (refused) return refused;
    const outcome = await _repairInto(areaId, urls, {
      ...(options || {}),
      fallbacks: fallbacks,
      storeEmpty: planned.contours.filter((url) => urls.indexOf(url) >= 0),
    });
    if (!outcome.ok) return _failedAddition(areaId, found.regionId || '', outcome, deltaMb);
    addedBytes = outcome.bytes;
    fellBack = outcome.fellBack || [];
  }
  // SNOW-1473 review: where today's documents planned the OSM tiles, the
  // bucket keeps the copy that planned them, not the one the repair read.
  if (today && today.osm.template === candidate.osm.template) await _pinBeyondDocuments(areaId, today);
  if (urls.length === 0 && !legacy && !rotated) return _additionResult('none');
  const fell = new Set(fellBefore);
  const fellNow = new Set(fellBack);
  fetchRelief.forEach((entry, url) => {
    if (fellNow.has(url)) fell.add(entry.cell);
    else fell.delete(entry.cell);
  });
  const part = {
    ...candidate,
    relief: { ...candidate.relief, fallbackCells: planned.relief.filter((e) => fell.has(e.cell)).map((e) => e.cell) },
  };
  await _rewriteAreaRecord(areaId, found.regionId, (entry) => {
    const list = core
      .recordBasemaps(entry)
      .map((held) => (held.key === core.ELEVATION_BASEMAP_KEY ? { ...held, beyond: part } : held));
    return { ...entry, basemaps: list, bytes: (Number(entry.bytes) || 0) + addedBytes };
  });
  notifyDownloadsChanged();
  return _additionResult('ok', '', { done: urls.length, total: urls.length });
}

/**
 * SNOW-1478: the maps a sync would add to one stored area — Swisstopo,
 * where its ground is Swiss and it does not hold it. A foreign map the
 * reader has since switched to is not: Sync is not a re-download onto
 * whatever is on screen.
 *
 * SNOW-1487: shared with the Downloads sheet's "Swiss map: Not added yet"
 * line (`swissMapMissing`), so the line and the sync cannot disagree.
 *
 * @param {{record: Object, regionId: (string|null)}} found
 * @returns {string[]}
 */
function _basemapsToAdd(found) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.recordBasemaps !== 'function' || !found || !found.record) return [];
  const held = core.recordBasemaps(found.record).map((entry) => entry.key);
  const ground = _areaGround(found);
  // SNOW-1615: the Winter map is also the fallback over foreign ground the
  // map on screen does not cover, which is a download's choice, not the
  // Swiss map an older area lacks. Only Swiss ground gains it here, so an
  // area saved past the border (OpenFreeMap's included) is left as it is.
  const place = typeof core.groundPlace === 'function' ? core.groundPlace(_groundWithCountries(ground), _swisstopoExtent()) : null;
  if (place === 'outside') return [];
  return downloadBasemapKeys(ground).filter(
    (key) => key === core.ELEVATION_BASEMAP_KEY && held.indexOf(key) < 0,
  );
}

/**
 * SNOW-1483: add the terrain data to an area saved without it — the half
 * of Sync that brings an area downloaded before terrain came with every
 * download (4 Nov 2026) up to what a download saves today.
 *
 * Only for a record without `terrain` that should hold it
 * (`terrainExpected`). Fetches the terrain-class tiles the area's bucket
 * lacks, and nothing else: the elevation tiles ride on the same flag, so
 * once the record carries it the render-dependency repair in `syncArea`
 * derives and fetches them, as it does for any area synced since
 * SNOW-1453. The delta is checked against the budget and the quota first,
 * and a sync never evicts another area to make room, as
 * `_addMissingBasemaps` does not.
 *
 * On success the record gains `terrain: true` and the bytes added, and
 * the account row is re-pushed with the flag, so another device repeats
 * it. On failure the record keeps no flag: it still reads "Terrain not
 * saved", which is true. SNOW-1487: the bytes that landed are counted,
 * and the answer says why it failed.
 *
 * @param {string} areaId
 * @param {{record: Object, regionId: (string|null)}} found
 * @param {{signal?: AbortSignal|null, onProgress?: function(number, number): void}} [options]
 * @returns {Promise<AdditionResult>} `'none'` when the area already has
 *   terrain data or should not hold any.
 */
async function _addMissingTerrain(areaId, found, options) {
  const core = self.pwaBasemapDownloadCore;
  const record = found.record;
  if (!core || !record || record.terrain || !terrainExpected(record)) return _additionResult('none');
  const urls = areaTerrainClassTileUrls({ ...record, terrain: true });
  const missing = await missingFromAreaBucket(areaId, urls);
  if (missing === null) return _additionResult('unknown');
  let addedBytes = 0;
  if (missing.length > 0) {
    const deltaMb = core.terrainClassMb(missing.length);
    const refused = await _additionRefusal(areaId, record, deltaMb, missing.length);
    if (refused) return refused;
    const outcome = await _repairInto(areaId, missing, options);
    if (!outcome.ok) return _failedAddition(areaId, found.regionId || '', outcome, deltaMb);
    addedBytes = outcome.bytes;
  }
  await _rewriteAreaRecord(areaId, found.regionId, (entry) => ({
    ...entry,
    terrain: true,
    bytes: (Number(entry.bytes) || 0) + addedBytes,
  }));
  // The flag travels with the definition, as a download's push carries it
  // (SNOW-1072), and only for the signed-in account's own area (SNOW-1142).
  const sync = window.pwaDownloadsSync;
  await sync?.push({
    areaId: areaId,
    regionId: found.regionId || '',
    bbox: found.regionId ? undefined : record.bbox,
    basemapKey: record.basemapKey,
    name: record.name || '',
    terrain: true,
    type: record.type,
    principal: record.principal,
  });
  notifyDownloadsChanged();
  return _additionResult('ok', '', { done: missing.length, total: missing.length });
}

/**
 * SNOW-1487: one step of a sync that did not finish, as the `verified`
 * stamp keeps it.
 *
 * @typedef {Object} SyncStep
 * @property {'basemap'|'terrain'|'deps'|'content'} step
 * @property {'network'|'interrupted'|'budget'|'quota'|'plan'} reason
 * @property {number} done
 * @property {number} total
 * @property {number} neededMb
 * @property {number|null} freeMb
 */

/**
 * SNOW-1487: a failed addition or fetch as a step.
 *
 * @param {'basemap'|'terrain'|'deps'|'content'} step
 * @param {{reason: string, done?: number, total?: number, neededMb?: number, freeMb?: number|null}} answer
 * @returns {SyncStep}
 */
function _syncStep(step, answer) {
  return /** @type {SyncStep} */ ({
    step: step,
    reason: answer.reason || 'network',
    done: Number(answer.done) || 0,
    total: Number(answer.total) || 0,
    neededMb: Number(answer.neededMb) || 0,
    freeMb: Number.isFinite(answer.freeMb) ? Number(answer.freeMb) : null,
  });
}

/**
 * SNOW-951: make ONE downloaded area wholly current, in a single press.
 *
 * Three controls could already mend a download and none of them made it
 * whole: Repair (tiles, and only for an area the render check has already
 * failed), Refresh (content, and only for an area whose last run recorded
 * a shortfall) and `/offline/`'s Update (content, and only for an area
 * that is not fresh). A user in a car park with a signal they are about to
 * lose had no single action that ends with "this area now holds
 * everything", which is the only question they are actually asking.
 *
 * So this composes the two halves that exist and adds no third fetch path.
 * What it adds is the GUARANTEE, and the guarantee is why it is
 * UNCONDITIONAL: the content half refetches whatever the record says about
 * freshness. A saving measured in kilobytes of HTML is not worth the
 * user's uncertainty about whether the press did anything — and every
 * freshness reading on this device is an inference from a stamp, while the
 * thing they are about to rely on is the data itself. The tile half is
 * conditional, and differently so: tiles are megabytes, they never go
 * stale (SNOW-923's permanent/perishable split), and an area holding all
 * of them has nothing to fetch. An empty missing-list is the healthy case,
 * not a skipped step.
 *
 * TILES FIRST, then content REGARDLESS of how the tiles went. A repair
 * that fails is an area whose map will not draw; refusing to fetch its
 * bulletins on that account would cost the user both halves for the sake
 * of consistency in a report. They are independent remedies and they are
 * reported independently.
 *
 * WHAT IT WILL NOT DO is stand in for a re-download. Both halves write
 * documents into an area's EXISTING bucket; neither fetches a tile grid.
 * So a record whose bucket this device no longer holds is refused outright
 * (`'absent'`) rather than half-mended into something that passes the
 * render check and still draws nothing — SNOW-951 review, and see
 * `_areaBucketOnDevice` for where such a record comes from.
 *
 * SNOW-1487: a failed ADDITION (the Swisstopo map, the terrain data) is
 * not a map fault. The map the area already held still draws, so its
 * `tiles` answer is the one the render check gives, and the failure is a
 * step (`steps`) with its reason, which the Downloads sheet shows under
 * the row (docs/decisions/a-failed-addition-never-hides-a-working-map.md).
 * `onStage(step, {done, total})` hears each stage — `map`, `terrain`,
 * then `bulletins`, `weather` and `things` — with the files landed of
 * the files it needs. `signal` stops the sync: no later stage starts, the
 * fetch in flight is cancelled, its step is recorded as `interrupted`
 * and what the sync learned is stamped.
 *
 * @param {string} areaId The pinned bucket id.
 * @param {function(string, {done: number, total: number}=): void} [onStage]
 * @param {AbortSignal|null} [signal]
 * @param {{auto?: boolean}} [options] SNOW-1583 review: `auto` for the
 *   background sync, which leaves alone the urls a run found gone for good
 *   (403, 404, 410); the reader's own Sync now fetches everything.
 * @returns {Promise<{tiles: 'ok'|'failed'|'none'|'unknown'|'absent'|'incomplete',
 *   tilesHeld?: boolean|null, content: boolean, steps?: SyncStep[],
 *   cancelled?: boolean}>} `tiles` is `'incomplete'`
 *   when the dependencies are here but the tile grid is short
 *   (`_areaTilesHeld`, SNOW-1415 review), which only a re-download mends;
 *   `tilesHeld` is that reading, null where none could be taken.
 *   `tiles` is `'none'` when there was nothing missing
 *   to fetch — the healthy case; `'unknown'` when the dependency list
 *   could not be resolved at all, which is NOT the same claim and must not
 *   be reported as one (see `_missingAreaRenderDependencies`); `'absent'`
 *   when this device holds no bucket for the id, in which case nothing is
 *   fetched and `content` is `false`. `content` is otherwise
 *   `refreshAreaContent`'s own answer, unchanged, including its
 *   short-plan and empty-plan semantics. `'none'`/`false` for an
 *   id nothing on this device carries. `steps` lists what did not finish,
 *   failed steps only; `cancelled` is set when `signal` stopped the sync.
 */
async function syncArea(areaId, onStage, signal, options) {
  // SNOW-1582: one press, one log entry. The repairs a sync makes join it
  // (`repairPinnedDownload`), and its end says what the sync came to.
  // An id nothing on this device records is answered without a log: there
  // was no download to sync.
  const runLog = (await _areaRecordById(areaId)) ? self.pwaDownloadRunLog || null : null;
  const ownsLog = !!runLog && runLog.begin(areaId, 'sync');
  let result = null;
  try {
    result = await _syncArea(areaId, onStage, signal, options);
    return result;
  } finally {
    if (runLog && ownsLog) {
      const outcome = _syncOutcome(result);
      runLog.stage(areaId, 'verify', {
        planned: 1,
        ok: outcome === 'ok' ? 1 : 0,
        reason: outcome === 'ok' ? null : _syncSummary(result),
      });
      runLog.end(areaId, outcome);
    } else if (runLog) {
      runLog.leave(areaId);
    }
  }
}

/**
 * SNOW-1582: a sync's answer as its log's outcome.
 *
 * @param {Object|null} result `syncArea`'s answer; null when it threw.
 * @returns {'ok'|'failed'|'cancelled'}
 */
function _syncOutcome(result) {
  if (!result) return 'failed';
  if (result.cancelled) return 'cancelled';
  const tilesFailed = ['failed', 'incomplete', 'absent'].indexOf(result.tiles) !== -1;
  const steps = Array.isArray(result.steps) ? result.steps : [];
  return tilesFailed || !result.content || steps.length > 0 ? 'failed' : 'ok';
}

/**
 * SNOW-1582: a failed sync's answer in one line, for its log's `verify`
 * stage — the map's answer, the content's and each unfinished step.
 *
 * @param {Object|null} result
 * @returns {string}
 */
function _syncSummary(result) {
  if (!result) return 'error';
  const steps = (Array.isArray(result.steps) ? result.steps : []).map(
    (step) => `${step.step}:${step.reason}`,
  );
  return [`tiles=${result.tiles}`, `content=${result.content ? 'ok' : 'failed'}`, ...steps].join(' ');
}

/**
 * `syncArea`'s body — see its docstring above.
 *
 * @param {string} areaId
 * @param {function(string, {done: number, total: number}=): void} [onStage]
 * @param {AbortSignal|null} [signal]
 * @param {{auto?: boolean}} [options]
 * @returns {Promise<Object>}
 */
async function _syncArea(areaId, onStage, signal, options) {
  const tell = typeof onStage === 'function' ? onStage : () => {};
  const auto = !!(options && options.auto);
  const stopped = () => !!(signal && signal.aborted);
  let found = await _areaRecordById(areaId);
  if (!found) return { tiles: 'none', content: false };
  if (!(await _areaBucketOnDevice(areaId))) {
    const gone = { tiles: 'absent', content: false };
    await _stampAreaVerified(areaId, gone);
    // SNOW-1583 review: a sync cannot mend a bucket that is gone — only
    // a re-download can — so the background sync stops retrying it. The
    // record's outcome, and the row's dot, stay as they were.
    if (found.record.retryable) {
      await _rewriteAreaRecord(areaId, found.regionId, (entry) => ({ ...entry, retryable: false }));
    }
    return gone;
  }
  /** @type {SyncStep[]} */
  const steps = [];
  // The stages this sync reached, by step name. Only these answer for
  // their step: the stamp keeps the last sync's step for a stage this one
  // never started (`stampVerifiedRecord`), so a stop cannot wipe an
  // earlier "could not add" notice.
  /** @type {string[]} */
  const ran = [];
  /**
   * Stamp what the sync learned before a stop, and say so. The step in
   * flight is already in `steps`, as `interrupted`; a stage that never
   * started claims nothing, and no content answer is stamped, because the
   * content was not read.
   *
   * @param {Object} partial The answer so far.
   * @returns {Promise<Object>}
   */
  const stop = async (partial) => {
    const result = Object.assign({ tiles: 'unknown', tilesHeld: null }, partial, {
      content: false,
      steps: steps,
      cancelled: true,
    });
    await _stampAreaVerified(areaId, Object.assign({}, result, { content: undefined, ran: ran }));
    return result;
  };
  // Stopped before it began: nothing was read, so nothing is stamped.
  if (stopped()) return { tiles: 'unknown', content: false, steps: steps, cancelled: true };

  // SNOW-1583: what this sync fetched, part by part, laid over the
  // record at the end (`_stampAreaRun`): only the parts it reached change.
  /** @type {Object<string, {ok: number, failed: number}>} */
  const runParts = {};
  let runRetryable = false;
  // SNOW-1583 review: what this sync fetched and what failed for good,
  // for the record's `gone`; and on a background sync, what it skips.
  /** @type {string[]} */
  const runTried = [];
  /** @type {string[]} */
  const runGone = [];
  const learn = (/** @type {{tried?: string[], gone?: string[]}} */ fetched) => {
    runTried.push(...(fetched.tried || []));
    runGone.push(...(fetched.gone || []));
  };
  const skip = auto ? _goneSkip(found.record) : null;
  const count = (/** @type {Object} */ parts, /** @type {boolean} */ retryable) => {
    Object.keys(parts || {}).forEach((part) => {
      const entry = runParts[part] || { ok: 0, failed: 0 };
      entry.ok += Number(parts[part].ok) || 0;
      entry.failed += Number(parts[part].failed) || 0;
      runParts[part] = entry;
    });
    runRetryable = runRetryable || !!retryable;
  };
  const stampRun = () =>
    _stampAreaRun(areaId, found.regionId, { parts: runParts, retryable: runRetryable, tried: runTried, gone: runGone });

  tell('map', { done: 0, total: 0 });
  const mapProgress = (done, total) => tell('map', { done: done, total: total });
  // SNOW-1478: an area in Switzerland downloaded on another map gains the
  // Swisstopo map first, and the record is read again, so the halves
  // below judge (and mend) every map it now holds, the Swisstopo
  // elevation tiles among them.
  const added = await _addMissingBasemaps(areaId, found, { signal: signal, onProgress: mapProgress });
  ran.push('basemap');
  if (added.status === 'failed') steps.push(_syncStep('basemap', added));
  if (added.status === 'ok') found = (await _areaRecordById(areaId)) || found;
  count(..._additionParts('swiss', added));
  if (stopped()) return stop({});
  // SNOW-1473: and a Winter area past the border gains, or mends, the
  // map that draws there. It is the map: a failure here is the map's.
  const beyondAdded = await _addBeyondPart(areaId, found, { signal: signal, onProgress: mapProgress });
  if (beyondAdded.status === 'failed') steps.push(_syncStep('basemap', beyondAdded));
  if (beyondAdded.status === 'ok') found = (await _areaRecordById(areaId)) || found;
  count(..._additionParts('map', beyondAdded));
  if (stopped()) return stop({});
  // SNOW-1483: and an area saved without terrain data gains it, the record
  // read again so the halves below judge (and stamp) it with its terrain,
  // its elevation tiles among what they mend.
  const terrainAdded = await _addMissingTerrain(areaId, found, {
    signal: signal,
    onProgress: (done, total) => tell('terrain', { done: done, total: total }),
  });
  ran.push('terrain');
  if (terrainAdded.status === 'failed') steps.push(_syncStep('terrain', terrainAdded));
  if (terrainAdded.status === 'ok') found = (await _areaRecordById(areaId)) || found;
  count(..._additionParts('terrain', terrainAdded));
  if (stopped()) return stop({});
  const missingDeps = await _missingAreaRenderDependencies(found.record, areaId);
  // SNOW-1583: and the area's own tiles a download left behind — the map
  // is every one of them — so a red area is mended by a sync rather than
  // a re-download. Listed only when the grid reads short: a whole grid
  // (the common case) costs no second walk of the bucket.
  const heldBefore = missingDeps === null ? null : await _areaTilesHeld(areaId, found.record);
  const missingTiles = heldBefore === false ? await _missingAreaTiles(found.record, areaId) : [];
  const missing = missingDeps === null ? null : [...missingDeps, ...(missingTiles || [])];
  ran.push('deps');
  let tiles = missing === null ? 'unknown' : 'none';
  if ((added.status === 'ok' || beyondAdded.status === 'ok' || terrainAdded.status === 'ok') && tiles === 'none') {
    tiles = 'ok';
  }
  // SNOW-1583: which part each url the area draws with is counted to —
  // as the download counted it (`partOf`).
  const partOf = _syncPartOf(found.record);
  // SNOW-1583 review: a part is checked, and its old failures cleared,
  // only on evidence. The map and the Swiss map once both the dependency
  // list and the tile grid could be read; the terrain once the list
  // could, which holds its tiles. A repair below adds what it still could
  // not fetch.
  if (missing !== null && heldBefore !== null) {
    count({ map: { ok: 0, failed: 0 } }, false);
    if (partOf.holdsSwiss) count({ swiss: { ok: 0, failed: 0 } }, false);
  }
  if (missing !== null && found.record.terrain) count({ terrain: { ok: 0, failed: 0 } }, false);
  // SNOW-1583 review: a background sync leaves alone what failed for
  // good; each such url is still missing, a failure no retry mends.
  const goneMissing = (missing || []).filter((url) => _skipped(skip, url));
  goneMissing.forEach((url) => count({ [partOf(url)]: { ok: 0, failed: 1 } }, false));
  if (goneMissing.length > 0) tiles = 'failed';
  const toRepair = (missing || []).filter((url) => !_skipped(skip, url));
  if (toRepair.length > 0) {
    // The documents the area draws with, on the map stage's counts, each
    // to its part: terrain tiles to the terrain, the Swiss map's to it.
    const repaired = await _repairInto(
      areaId,
      toRepair.map((url) => ({ url: url, part: partOf(url) })),
      { signal: signal, onProgress: mapProgress },
    );
    count(repaired.parts, repaired.retryable);
    learn(repaired);
    if (!repaired.ok) {
      steps.push(
        _syncStep('deps', {
          reason: repaired.cancelled ? 'interrupted' : 'network',
          done: repaired.done,
          total: repaired.total,
        }),
      );
      // A stopped repair is not a map fault: the stamp keeps what it said.
      if (repaired.cancelled) return stop({});
    }
    if (goneMissing.length === 0) tiles = repaired.ok ? 'ok' : 'failed';
  }
  // SNOW-1453: every elevation tile the area should hold is in its bucket
  // now (nothing was missing, or the repair fetched it all), so the record
  // takes today's template as its stamp, and 3D may be drawn there
  // offline.
  // SNOW-1583: the shared base layer below z10 is the map too; a sync
  // tops up what it lacks, as a download does, in its own part (`base`).
  // A top-up this page cannot plan (another map on screen) leaves the
  // part as the last top-up left it.
  if (tiles === 'ok' || tiles === 'none') {
    const base = await _topUpBaseLayerFor(areaId, found.record);
    if (base) {
      count({ base: base.parts.base || { ok: 0, failed: 0 } }, base.retryable);
      if (!base.ok && tiles === 'none') tiles = 'failed';
    }
  }
  if (tiles === 'ok' || tiles === 'none') await _stampAreaElevation(areaId, found);
  // SNOW-1415 review: the dependencies being here is not the map being
  // here. Only a full tile grid lets the stamp say Yes; a short grid is a
  // No this press cannot mend (the remedy is a re-download).
  let tilesHeld = null;
  if (tiles === 'ok' || tiles === 'none') {
    tilesHeld = await _areaTilesHeld(areaId, found.record);
    if (tilesHeld === false) tiles = 'incomplete';
  }
  // SNOW-1583: a grid still short after the mend is a map still short —
  // or, where only the Swiss map's tiles are, a Swiss map still short.
  if (tilesHeld === false) {
    const short = await _missingAreaTiles(found.record, areaId);
    const shortParts = new Set(short && short.length > 0 ? short.map(partOf) : ['map']);
    // A grid short only of what failed for good is not one a retry mends.
    const mendable = !short || short.length === 0 || short.some((url) => !_skipped(skip, url));
    shortParts.forEach((part) => {
      if (!(runParts[part] && runParts[part].failed > 0)) count({ [part]: { ok: 0, failed: 1 } }, mendable);
    });
  }
  // SNOW-1583 review: with no tile reading at all, a repair that landed
  // whole is not evidence the map is: its counts stay as they were.
  if (heldBefore === null && tilesHeld === null) {
    ['map', 'swiss'].forEach((part) => {
      if (runParts[part] && runParts[part].failed === 0) delete runParts[part];
    });
  }
  // SNOW-1583 review: a grid read whole is a map on the device, though
  // nothing of it was fetched by any run the record counts.
  const priorMap = found.record.parts && found.record.parts.map;
  if (tilesHeld === true && runParts.map && runParts.map.failed === 0 && runParts.map.ok === 0) {
    if (!(Number(priorMap && priorMap.ok) > 0)) runParts.map.ok = 1;
  }
  if (stopped()) {
    await stampRun();
    return stop({ tiles: tiles, tilesHeld: tilesHeld });
  }

  const content = await _refreshAreaContent(areaId, tell, signal, skip);
  learn(content);
  ran.push('content');
  if (!content.ok && content.reason) {
    steps.push(_syncStep('content', { reason: content.reason, done: content.done, total: content.total }));
  }
  if (content.reason !== 'interrupted') count(content.parts, content.retryable);
  await stampRun();
  // SNOW-1583: what the area holds now, for every caller's answer.
  const now = await _areaRecordById(areaId);
  const outcome = now && now.record ? now.record.outcome || null : null;
  const result = { tiles: tiles, tilesHeld: tilesHeld, content: content.ok, steps: steps, outcome: outcome };
  if (content.reason === 'interrupted') return stop({ tiles: tiles, tilesHeld: tilesHeld, outcome: outcome });
  await _stampAreaVerified(areaId, Object.assign({}, result, { ran: ran }));
  return result;
}

/**
 * SNOW-1583: an addition's answer as the part it fetched — `swiss` or
 * `terrain` — and whether a retry can mend it. Nothing to add, or an
 * addition that could not be judged, claims nothing.
 *
 * @param {string} part
 * @param {AdditionResult} added
 * @returns {[Object, boolean]}
 */
function _additionParts(part, added) {
  // SNOW-1583 review: nothing to add is not the part checked — the Swiss
  // map or the terrain the area holds is judged by the tile checks.
  if (added.status === 'none') return [{}, false];
  if (added.status === 'ok') return [{ [part]: { ok: added.done, failed: 0 } }, false];
  if (added.status !== 'failed') return [{}, false];
  const failed = Math.max(1, (Number(added.total) || 0) - (Number(added.done) || 0));
  // The budget and a full phone are not mended by trying again.
  const retryable = added.reason !== 'budget' && added.reason !== 'quota';
  return [{ [part]: { ok: Number(added.done) || 0, failed: failed } }, retryable];
}

/**
 * SNOW-1583: the area's own map tiles its bucket lacks — every tile of
 * every map it holds, over its own ground. Null when the bucket or the
 * ground cannot be read: no claim.
 *
 * @param {Object} record
 * @param {string} areaId
 * @returns {Promise<string[]|null>}
 */
async function _missingAreaTiles(record, areaId) {
  const core = self.pwaBasemapDownloadCore;
  if (!core || typeof core.recordBasemaps !== 'function') return null;
  const blob = _recordBlob(record);
  if (!blob) return null;
  const urls = [];
  for (const entry of core.recordBasemaps(record)) {
    if (entry && entry.template) urls.push(...core.rangesToTileURLs(entry.template, blob));
  }
  if (urls.length === 0) return null;
  return missingFromAreaBucket(areaId, [...new Set(urls)]);
}

/**
 * SNOW-1583 review: the part a sync counts one of an area's urls to, as
 * its download counted it (`basemap_download_runner.js`): the terrain
 * tiles to `terrain`, the Swisstopo map's documents and tiles to `swiss`
 * where another map draws the area too, everything else to `map`.
 * `holdsSwiss` says whether the record holds such a Swiss map.
 *
 * @param {Object} record
 * @returns {((url: string) => string) & {holdsSwiss: boolean}}
 */
function _syncPartOf(record) {
  const core = self.pwaBasemapDownloadCore;
  const terrain = new Set([...areaTerrainClassTileUrls(record), ...areaElevationTileUrls(record)]);
  const swiss = new Set();
  const maps = core && typeof core.recordBasemaps === 'function' ? core.recordBasemaps(record) : [];
  const swissKey = (core && core.ELEVATION_BASEMAP_KEY) || 'swisstopo_winter';
  const blob = _recordBlob(record);
  if (maps.length > 1) {
    for (const entry of maps) {
      if (!entry || entry.key !== swissKey) continue;
      entry.deps.forEach((url) => swiss.add(url));
      if (entry.template && blob) core.rangesToTileURLs(entry.template, blob).forEach((url) => swiss.add(url));
    }
  }
  const partOf = (/** @type {string} */ url) => {
    if (terrain.has(url)) return 'terrain';
    return swiss.has(url) ? 'swiss' : 'map';
  };
  return Object.assign(partOf, { holdsSwiss: swiss.size > 0 });
}

/**
 * SNOW-1583: top up the shared base layer an area draws below z10, as a
 * download's run does — for an area on the map on screen, the only one
 * whose base layer this page can plan. Warmed straight into the layer's
 * own bucket, with its stage on the area's sync log, as the download's
 * top-up writes it, counted to `base`. A plan with nothing missing is a
 * whole base layer. Null when it was not checked: another map on screen,
 * no plan, or a read that threw.
 *
 * @param {string} areaId The area whose sync this is, for its log.
 * @param {Object} record
 * @returns {Promise<{ok: boolean, parts: Object, retryable: boolean}|null>}
 */
async function _topUpBaseLayerFor(areaId, record) {
  // SNOW-1473: one `base-layer` stage on the log for both overviews, their
  // counts summed: the log names a stage by its kind.
  const stage = { ran: false, planned: 0, ok: 0, failed: 0, reason: null, failures: [] };
  const shown = await _topUpOneBaseLayerFor(
    areaId,
    () => (record && record.basemapKey && record.basemapKey === activeBasemapKey() ? resolveBaseLayerPlan() : null),
    stage,
  );
  // SNOW-1473: and the overview past the border, from the record's own
  // part, whichever map is on screen (Codex, scope review).
  const winter = _winterEntry(record);
  const past =
    winter && winter.beyond
      ? await _topUpOneBaseLayerFor(areaId, () => resolveBeyondBaseLayerPlan(winter.beyond), stage)
      : null;
  if (stage.ran) {
    self.pwaDownloadRunLog?.stage(areaId, 'base-layer', {
      planned: stage.planned,
      ok: stage.ok,
      failed: stage.failed,
      reason: stage.reason,
      failures: stage.failures,
    });
  }
  if (!past) return shown;
  if (!shown) return past;
  const a = shown.parts.base || { ok: 0, failed: 0 };
  const b = past.parts.base || { ok: 0, failed: 0 };
  return {
    ok: shown.ok && past.ok,
    parts: { base: { ok: a.ok + b.ok, failed: a.failed + b.failed } },
    retryable: shown.retryable || past.retryable,
  };
}

/**
 * One base layer's top-up for `_topUpBaseLayerFor`: warmed straight into
 * its own bucket, counted to `base`, its counts summed into `stage` for the
 * area's sync log.
 *
 * @param {string} areaId The area whose sync this is, for its log.
 * @param {function(): (Promise<Object|null>|null)} resolve The plan.
 * @param {{ran: boolean, planned: number, ok: number, failed: number,
 *   reason: (string|null), failures: Object[]}} stage
 * @returns {Promise<{ok: boolean, parts: Object, retryable: boolean}|null>}
 *   Null when it was not checked.
 */
async function _topUpOneBaseLayerFor(areaId, resolve, stage) {
  try {
    const plan = await resolve();
    if (!plan || !Array.isArray(plan.urls)) return null;
    // SNOW-1583 review: a plan with nothing missing is a base layer
    // checked whole.
    if (plan.urls.length === 0) {
      // SNOW-1473: and its record says so.
      await recordBaseLayer(null, plan);
      return { ok: true, parts: { base: { ok: 0, failed: 0 } }, retryable: false };
    }
    const warming = PINNED_DOWNLOAD_DEPS.warmCache(plan.urls, {
      pinned: true,
      areaId: plan.areaId,
      // SNOW-1473: the overview past the border's relief tiles, and none
      // of the map on screen's glyphs, which may be another map's.
      ...(plan.fallbacks ? { fallbacks: plan.fallbacks } : { glyphPrefix: activeBasemapGlyphPrefix(MAP) }),
    });
    const result = warming ? await warming : null;
    const failures = result && Array.isArray(result.failures) ? result.failures : [];
    stage.ran = true;
    stage.planned += plan.urls.length;
    stage.ok += result ? Number(result.ok) || 0 : 0;
    stage.failed += result ? Number(result.failed) || 0 : plan.urls.length;
    stage.reason = stage.reason || (result ? result.reason || null : 'no-worker');
    stage.failures.push(...failures);
    await recordBaseLayer(result, plan);
    const ok = result ? Number(result.ok) || 0 : 0;
    const failed = Math.max(0, plan.urls.length - ok);
    const logCore = self.pwaDownloadRunLogCore;
    const core = self.pwaBasemapDownloadCore;
    const kinds = failures.map((f) => (logCore ? logCore.failureKind(f) : 'connection'));
    if (failed > failures.length) kinds.push('stopped');
    return {
      ok: failed === 0,
      parts: { base: { ok: ok, failed: failed } },
      retryable: !!core && core.retryableFrom(kinds),
    };
  } catch (_e) {
    return null;
  }
}

/**
 * SNOW-1453: stamp an area's record `elevation: <template>` once its bucket
 * holds every elevation tile today's template implies — the stamp a
 * download writes with its record, written here by a sync. Nothing is
 * written for an area without terrain data, on a page that pins no
 * elevation tiles, or when the stamp is already today's.
 *
 * A stamp naming an older template (a seasonal `<version>` bump) has its
 * tiles pruned from the bucket first, sparing today's: once the stamp is
 * rewritten, nothing could derive those URLs again, so
 * `_pruneSupersededTerrain` would never find them and they would sit in
 * the bucket uncounted.
 *
 * @param {string} areaId
 * @param {{record: Object, regionId: string}} found `_areaRecordById`'s answer.
 * @returns {Promise<void>} Best-effort, like the other stamps.
 */
async function _stampAreaElevation(areaId, found) {
  const template = elevationTileTemplate();
  if (!template || found.record.elevation === template) return;
  const current = areaElevationTileUrls(found.record);
  if (current.length === 0) return;
  const previous = found.record.elevation;
  if (typeof previous === 'string' && previous) {
    const keep = new Set(current);
    const stale = areaElevationTileUrls(found.record, previous).filter((url) => !keep.has(url));
    if (stale.length) {
      forgetPinnedBucketMeasurement(areaId);
      await prunePinnedBasemapURLs(areaId, stale, null);
    }
  }
  await _rewriteAreaRecord(areaId, found.regionId, (entry) => ({ ...entry, elevation: template }));
  notifyDownloadsChanged();
}

/**
 * SNOW-844: refetch one area's MISSING render dependencies — see
 * `basemap_download_runner.js`'s `repair` for why this is a separate,
 * much shorter path than `runPinnedDownload` above (no quota pre-flight,
 * no budget plan, and above all no eviction confirm).
 *
 * The same thin-delegator shape, and the same treatment of a missing
 * runner module: fail the repair rather than silently do nothing.
 *
 * @param {Object} options `areaId`, `urls`, `paint`, `finish` — the
 *   runner's own argument contract.
 * @returns {Promise<void>}
 */
async function repairPinnedDownload(options) {
  // The bucket's size changes, so a cached orphan measurement of it is
  // stale from here on — same reason `runPinnedDownload` forgets it.
  // SNOW-1487 review: and so is one taken while the repair writes, so the
  // write is ended (and the measurement forgotten again) when it settles.
  const endWrite = _beginBucketWrite(options.areaId);
  // SNOW-1582: a repair outside a Sync is a run of its own — a Retry
  // ('complete') or a region's content refresh ('sync'); inside one it
  // joins the Sync's log.
  const runLog = self.pwaDownloadRunLog || null;
  const ownsLog = !!runLog && runLog.begin(options.areaId, options.runKind || 'sync');
  const finish = options.finish;
  const tracked = {
    ...options,
    finish: async (/** @type {any[]} */ ...args) => {
      try {
        return await finish(...args);
      } finally {
        endWrite();
        if (runLog && ownsLog) {
          runLog.end(options.areaId, _runOutcome(args[0], args[1] && args[1].parts, true));
        }
        else if (runLog) runLog.leave(options.areaId);
      }
    },
  };
  const runner = self.pwaBasemapDownloadRunner;
  if (!runner || typeof runner.repair !== 'function') {
    runLog?.exit(options.areaId, 'plan', 'no-runner');
    options.paint('error');
    revealBasemapDownloadError(null, undefined, null, options.areaId);
    // Settled even here, so a caller awaiting the outcome (the Manage
    // downloads sheet's Repair control) is never left hanging on a
    // promise an older cached shell can never resolve.
    await tracked.finish(null, { core: self.pwaBasemapDownloadCore });
    return;
  }
  try {
    return await runner.repair(
      {
        ...PINNED_DOWNLOAD_DEPS,
        // SNOW-1582: the toast's View log link names this area.
        revealError: (/** @type {string|null} */ reason) =>
          revealBasemapDownloadError(reason, undefined, null, options.areaId),
      },
      tracked,
    );
  } catch (err) {
    endWrite();
    throw err;
  }
}

/**
 * Wrap an async, idempotent render so overlapping calls coalesce
 * (SNOW-613).
 *
 * Both download controls' `renderControl` probes Cache Storage, and its
 * triggers arrive in bursts — a basemap swap, a connectivity flip and a
 * region selection can all land in the same tick. Each probe now walks
 * every pinned bucket, so a burst issued that walk several times over for
 * one answer.
 *
 * Trailing, not leading: a call arriving mid-probe carries NEWER state
 * than the one running (a different focused region, a connection that has
 * since dropped), so dropping it would settle the roundel against state
 * the user has already moved on from. One extra pass runs after the
 * current one, however many calls arrive during it.
 *
 * SNOW-1134: a call that joins a running pass gets that pass's promise,
 * which settles only once the trailing pass it queued has run. It used to
 * resolve at once, so a caller awaiting a render to read the settled state
 * (`startRegionDownload`) read the interim 'idle' the running pass had
 * painted for a region it had not probed yet — and downloaded a region
 * already on the device a second time.
 *
 * @param {function(): Promise<void>} render
 * @returns {function(): Promise<void>}
 */
function coalesceRenders(render) {
  let running = false;
  let again = false;
  /** @type {Promise<void>} */
  let current = Promise.resolve();
  const loop = async () => {
    try {
      do {
        again = false;
        await render();
      } while (again);
    } finally {
      running = false;
    }
  };
  return function coalesced() {
    if (running) {
      again = true;
      return current;
    }
    // Claimed before `loop` runs, so a render that re-enters synchronously
    // queues a trailing pass rather than starting a second loop.
    running = true;
    current = loop();
    return current;
  };
}

/**
 * Build a "re-run `render` once MapLibre next goes idle" callback
 * (SNOW-611). Both download controls had a byte-identical copy of this,
 * each with its own coalescing flag.
 *
 * Needed because `activeBasemapTileSources` is gated on
 * `map.isStyleLoaded()`, which is false for the whole of the boot sequence
 * that first paints these icons: the region/overlay sources are added
 * inside the boot handler itself, leaving the style dirty when
 * MAP_READY_PROMISE resolves. The first done-probe therefore couldn't see
 * the pinned cache at all, and a reload of an already-downloaded area
 * always painted 'idle' until the user reselected it.
 *
 * @param {function(): void} render The control's own `renderControl`.
 * @returns {function(): void} Idempotent while a retry is already queued —
 *   repeated unresolved probes coalesce into one pending listener.
 */
function makeStyleSettleRetry(render) {
  let pending = false;
  return function retryWhenStyleSettles() {
    if (pending) return;
    if (!MAP || typeof MAP.once !== 'function') return;
    pending = true;
    MAP.once('idle', () => {
      pending = false;
      render();
    });
  };
}
